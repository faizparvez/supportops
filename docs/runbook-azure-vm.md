# Runbook: the Azure VM

How to build, deploy to, repair and measure the production host. The decision and its reasons are in [ADR-0025](adr/0025-azure-vm-host.md); the design is in `docs/specs/05-azure-vm-deploy/`.

**What runs where.** One Azure VM (Ubuntu 24.04, `amd64`, 2 vCPU, 3.8 GB RAM) runs Docker Compose with two containers: `app` (the CI-built image, addressed by commit SHA) and `caddy` (HTTPS for the domain). The database is Neon's `prod` branch. The image is built only in CI and never on the VM or the laptop.

**Conventions.**

- Every command is bash. Laptop commands run in Git Bash from the repo root.
- Every VM block names its user:
  - **as azureuser:** the Azure admin user, which has `sudo`. Package installs, swap, `sshd`, updates and reboots.
  - **as deploy:** the non-root user that owns `/opt/supportops` and `/etc/supportops/app.env`. Compose reads `env_file` on the client side, so every `docker compose` command, deploy and rollback runs as `deploy`. From an `azureuser` login that is `sudo -u deploy …`.
- `<host>` is the VM's static public IP or DNS name, `<domain>` the site domain, `<owner>` the GitHub owner in lower case.
- `~/.ssh/<admin key>` is the private key Azure gave you for `azureuser`. It doesn't have a default name (`id_ed25519`, `id_rsa`), so ssh doesn't try it by itself: every laptop `ssh` or `scp` as `azureuser` passes it with `-i`. Log in with `ssh -i ~/.ssh/<admin key> azureuser@<host>`.

The short form used below for "run Compose as deploy in the deploy directory":

```bash
# as azureuser
dc() { sudo -u deploy docker compose --project-directory /opt/supportops "$@"; }
```

---

## Part 1: building the VM

### 1. Network: security group, static IP, DNS

In the Azure portal (or with `az`), the VM's **network security group** allows inbound **TCP 22, 80 and 443 only**. Delete any other inbound allow rule. GitHub-hosted runners have no fixed IP, so 22 stays open to the internet and relies on key-only login (step 4).

```bash
# laptop, with the Azure CLI logged in; <rg> and <nsg> from the portal
az network nsg rule list -g <rg> --nsg-name <nsg> -o table
az network nsg rule create -g <rg> --nsg-name <nsg> -n allow-http  --priority 310 --access Allow --protocol Tcp --direction Inbound --destination-port-ranges 80
az network nsg rule create -g <rg> --nsg-name <nsg> -n allow-https --priority 320 --access Allow --protocol Tcp --direction Inbound --destination-port-ranges 443
```

**Docker bypasses `ufw`.** Ports that Docker publishes are opened in iptables ahead of `ufw`'s rules ([Docker: packet filtering and firewalls](https://docs.docker.com/engine/network/packet-filtering-firewalls/)). The exposure is therefore set by what `compose.yaml` publishes (only Caddy's 80 and 443) and by the security group, not by `ufw`.

Make the public IP **static** (a dynamic one changes when the VM is deallocated, which breaks DNS):

```bash
# laptop
az network public-ip update -g <rg> -n <public-ip-name> --allocation-method Static
```

Create a DNS **`A` record** for `<domain>` pointing at that IP, and check it **before Caddy first starts** (the first deploy). Caddy asks Let's Encrypt for a certificate at once, and repeated failures from a wrong DNS record count against Let's Encrypt's rate limits.

```bash
# laptop: must print the VM's IP
nslookup <domain>
```

### 2. Docker Engine and the Compose plugin

From Docker's own apt repository ([Docker: install on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)), not Ubuntu's `docker.io` package:

```bash
# as azureuser
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
docker --version && docker compose version
```

### 3. The deploy user

```bash
# as azureuser
sudo adduser --disabled-password --gecos "" deploy
sudo usermod -aG docker deploy
```

`deploy` has no password and no `sudo`. **The `docker` group is root-equivalent:** anyone who can talk to the Docker socket can start a container that mounts `/` and edit any file on the host. That is why the CI key for this user is locked to one script (step 7) and why nothing else logs in as `deploy`.

### 4. Host hardening: swap, updates, SSH

**Swap (host only).** A 2 GB swap file is a safety margin for the OS, Docker and Caddy. The `app` container gets no swap (`memswap_limit` equals `mem_limit` in `compose.yaml`).

```bash
# as azureuser
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
swapon --show            # lists /swapfile, 2G
```

**Security updates.** `unattended-upgrades` is installed and enabled by default on Ubuntu Server. It does **not** reboot by itself (`Automatic-Reboot` defaults to `false`; [Ubuntu: automatic updates](https://ubuntu.com/server/docs/how-to/software/automatic-updates/)).

```bash
# as azureuser
systemctl is-enabled unattended-upgrades       # prints: enabled
# Now and then (or after a kernel update): is a reboot needed?
[ -f /var/run/reboot-required ] && cat /var/run/reboot-required /var/run/reboot-required.pkgs
sudo reboot                                     # only if it is; both containers restart by themselves
```

After a reboot, both services come back on their own (`restart: unless-stopped`). Check the public `/health` from the laptop (Part 2, "Manual checks", AC11).

**Password SSH login off.** First confirm that your own key login works. Run this in an SSH session you **keep open**: if the change locks you out, that session is your way back. sshd uses the first value it reads, and the files in `sshd_config.d/` are read in name order, so a `00-` file wins over the cloud image's settings:

```bash
# as azureuser
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' \
  | sudo tee /etc/ssh/sshd_config.d/00-supportops.conf > /dev/null
sudo sshd -t && sudo systemctl reload ssh
sudo sshd -T | grep -i passwordauthentication   # prints: passwordauthentication no
```

Before you close that session, open a **second** terminal on the laptop and log in again with `ssh -i ~/.ssh/<admin key> azureuser@<host>`. Only when the new login works, close the first session. If it fails, fix or remove `/etc/ssh/sshd_config.d/00-supportops.conf` from the open session and reload again.

### 5. Directories and the two env files

```bash
# as azureuser
sudo install -d -o deploy -g deploy -m 755 /opt/supportops
sudo install -d -o deploy -g deploy -m 700 /etc/supportops
```

Two files, never mixed:

| File | Holds | Mode |
| --- | --- | --- |
| `/etc/supportops/app.env` | **secrets**, read only by the `app` container (`env_file:`) | `600`, owner `deploy`, in a `700` directory |
| `/opt/supportops/.env` | **non-secret** Compose values: `SITE_DOMAIN`, `IMAGE_REPO`, `APP_SHA` | `644`, owner `deploy` |

Copy the two examples from the laptop, then install them with the right owner and mode:

```bash
# laptop
scp -i ~/.ssh/<admin key> deploy/app.env.example deploy/compose.env.example azureuser@<host>:~/
```

```bash
# as azureuser
sudo install -o deploy -g deploy -m 600 ~/app.env.example /etc/supportops/app.env
sudo install -o deploy -g deploy -m 644 ~/compose.env.example /opt/supportops/.env
rm ~/app.env.example ~/compose.env.example
sudo -u deploy nano /etc/supportops/app.env      # replace every REPLACE_ME
sudo -u deploy nano /opt/supportops/.env         # SITE_DOMAIN=<domain>, IMAGE_REPO=ghcr.io/<owner>/supportops
sudo stat -c '%a %U' /etc/supportops/app.env      # prints: 600 deploy
```

Rules for `app.env`:

- **Every value single-quoted** (`KEY='value'`). Compose expands `$` in unquoted and double-quoted values, which would silently change a secret ([Compose `env_file` format](https://docs.docker.com/reference/compose-file/services/#env_file-format)).
- `APP_DATABASE_URL` is the `supportops_app` role on Neon `prod`, as `postgresql+psycopg://…` on the direct host (Part 2, "The URL format"). **Never** `DATABASE_URL` (the owner), any `TEST_*DATABASE_URL` or `SEED_ADMIN_PASSWORD`: `deploy.sh` refuses the file, and deploys nothing, if it holds one of them, misses a required key, or still contains `REPLACE_ME`.
- `JWT_SECRET` and `IP_HASH_SECRET`: new values used nowhere else, at least 32 bytes each: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.
- Leave `APP_SHA=` empty in `.env`; `deploy.sh` writes it.

### 6. Copying the deploy files

`compose.yaml`, `Caddyfile` and `deploy.sh` are **copied by hand** from a checkout of the repo, never by CI: the deploy job sends only a SHA. `azureuser` can't write into `/opt/supportops` (owned by `deploy`), so the copy has two steps:

```bash
# laptop, from the repo root, on the branch whose files you want live
scp -i ~/.ssh/<admin key> deploy/compose.yaml deploy/Caddyfile deploy/deploy.sh azureuser@<host>:~/
```

```bash
# as azureuser
sudo install -o deploy -g deploy -m 644 ~/compose.yaml ~/Caddyfile ~/deploy.sh /opt/supportops/
rm ~/compose.yaml ~/Caddyfile ~/deploy.sh
```

**Rule: when a change to any of these three files is merged, copy the new versions to the VM by hand.** Copy them **before** the merge when the new image needs the change to work (for example a new Compose setting), because the merge deploys at once.

**Check that the VM's copies match the repo.** The two lists of hashes must be identical:

```bash
# laptop
sha256sum deploy/compose.yaml deploy/Caddyfile deploy/deploy.sh
```

```bash
# as azureuser
cd /opt/supportops && sha256sum compose.yaml Caddyfile deploy.sh
```

**A new Caddyfile needs a restart.** It is a bind mount, and `docker compose up -d caddy` does not recreate an unchanged container, so Caddy would keep the old config:

```bash
# as azureuser
dc restart caddy
```

Then check the public `/health` from the laptop (Part 2, AC11).

### 7. The CI deploy key (one action only)

Generate a key used for nothing else, on the laptop:

```bash
# laptop
ssh-keygen -t ed25519 -N '' -C supportops-ci -f ~/.ssh/supportops_ci
scp -i ~/.ssh/<admin key> ~/.ssh/supportops_ci.pub azureuser@<host>:~/
```

Install it for `deploy` with `restrict` (no PTY, no forwarding, no `~/.ssh/rc`) and a **forced command** ([sshd(8): AUTHORIZED_KEYS FILE FORMAT](https://man.openbsd.org/sshd#AUTHORIZED_KEYS_FILE_FORMAT)). Whatever command the client sends, sshd runs `deploy.sh`, which reads the client's command from `SSH_ORIGINAL_COMMAND` and accepts only a 40-character lowercase hex SHA:

```bash
# as azureuser
sudo install -d -o deploy -g deploy -m 700 /home/deploy/.ssh
printf 'restrict,command="/usr/bin/bash /opt/supportops/deploy.sh" %s\n' "$(cat ~/supportops_ci.pub)" \
  | sudo -u deploy tee /home/deploy/.ssh/authorized_keys > /dev/null
sudo chmod 600 /home/deploy/.ssh/authorized_keys
rm ~/supportops_ci.pub
```

`PermitUserEnvironment` stays at its default `no`, so a client can't set `DEPLOY_DIR` or `APP_ENV_FILE` for the forced command.

Check that the key can't do anything else (both must fail, exit 2, and change nothing):

```bash
# laptop
ssh -i ~/.ssh/supportops_ci -o IdentitiesOnly=yes deploy@<host> 'id'; echo "exit=$?"
ssh -i ~/.ssh/supportops_ci -o IdentitiesOnly=yes deploy@<host>; echo "exit=$?"
```

### 8. Pinning the host key

CI connects with `StrictHostKeyChecking=yes` against one pinned line, never `ssh-keyscan` at deploy time. Take the line once from the laptop, **using the same name or IP that `DEPLOY_HOST` will hold**, and don't trust it until its fingerprint matches the one the VM reports about itself. It goes in `~/.ssh/known_hosts.supportops`, outside the repo (so it can't be committed by mistake), and stays there: step 12 uses it to run the deploy the way CI does. It is a public host key, not a secret.

```bash
# laptop
ssh-keyscan -t ed25519 <host> > ~/.ssh/known_hosts.supportops
ssh-keygen -lf ~/.ssh/known_hosts.supportops
```

```bash
# as azureuser (over your existing, already trusted SSH session)
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

The two `SHA256:…` fingerprints must be equal. If they differ, stop: something sits between you and the VM.

### 9. GitHub Actions settings

Five settings; the deploy job warns with their names and skips when any is missing. The three secrets belong to the `production` environment, which only `main` may use: the job's `if:` lives in the workflow file, which any branch can change, but a branch can't change the environment rule. The two variables are not secret and stay at repo level.

| Name | Kind | Value |
| --- | --- | --- |
| `DEPLOY_SSH_KEY` | `production` secret | the private key `~/.ssh/supportops_ci` |
| `DEPLOY_KNOWN_HOSTS` | `production` secret | the line in `~/.ssh/known_hosts.supportops` |
| `DEPLOY_HOST` | `production` secret | `<host>` (a secret, so Actions masks it in every log line) |
| `DEPLOY_USER` | repo variable | `deploy` |
| `PUBLIC_BASE_URL` | repo variable | `https://<domain>` |

```bash
# laptop, with the GitHub CLI logged in, from the repo
# 1. The environment, usable from main only. gh fills in {owner}/{repo} from this repo.
gh api -X PUT "repos/{owner}/{repo}/environments/production" \
  -F "deployment_branch_policy[protected_branches]=false" \
  -F "deployment_branch_policy[custom_branch_policies]=true"
gh api -X POST "repos/{owner}/{repo}/environments/production/deployment-branch-policies" \
  -f name=main

# 2. The secrets, on the environment.
gh secret set DEPLOY_SSH_KEY --env production < ~/.ssh/supportops_ci
gh secret set DEPLOY_KNOWN_HOSTS --env production < ~/.ssh/known_hosts.supportops
gh secret set DEPLOY_HOST --env production      # prompts; paste <host>

# 3. The variables, at repo level.
gh variable set DEPLOY_USER --body deploy
gh variable set PUBLIC_BASE_URL --body "https://<domain>"

# Check: only `main` is listed, and the three secrets are on the environment.
gh api "repos/{owner}/{repo}/environments/production/deployment-branch-policies" --jq '.branch_policies[].name'
gh secret list --env production
```

If the three secrets were ever set at repo level, delete those copies so no branch workflow can read them: `gh secret delete DEPLOY_SSH_KEY`, and the same for `DEPLOY_KNOWN_HOSTS` and `DEPLOY_HOST`. `gh secret list` (no `--env`) must then show none of them.

Keep `~/.ssh/known_hosts.supportops`: step 12 needs it.

### 10. Make the GHCR package public (once)

The VM pulls with **no registry credential**, so the `supportops` package must be public. GHCR packages start private. After the first push from `main`: GitHub → your profile → Packages → `supportops` → Package settings → Change visibility → Public. Check from the VM, logged in to no registry:

```bash
# as azureuser
sudo -u deploy docker pull ghcr.io/<owner>/supportops:12acc36e7fbd5b4cba91d98cc074ff46927b2f00
```

Until the package is public, every deploy stops at the pull (exit 4) and changes nothing.

### 11. First deploy: the pre-merge rehearsal (R31)

Before the branch that added this runbook merges, prove the host end to end with an image that already exists: `main`'s M3 image. It has no SPA, so `/app/*` returns 404 here; the SPA checks wait for the first deploy after the merge.

1. Steps 1-10 above, and the `prod` database (Part 2, "Production database setup", up to the API checks).
2. The deploy files from this branch (step 6), with the `sha256sum` check.
3. DNS resolves to the VM (step 1).
4. Deploy by hand:

   ```bash
   # as azureuser
   sudo -u deploy bash /opt/supportops/deploy.sh 12acc36e7fbd5b4cba91d98cc074ff46927b2f00; echo "exit=$?"
   ```

   It prints each health probe's JSON and ends with `deployed 12acc36…` and `exit=0`. It also starts Caddy, which gets the certificate.

5. Then run the checks in Part 2 ("Manual checks"), AC12 last.

The first CI deploy then has a previous SHA to roll back to.

### 12. Test the forced command the way CI runs it (before merge)

With the five settings from step 9 in place, run the deploy from the laptop exactly as the CI job does: the CI key, the pinned host key, strict checking, and only the SHA as the command. This proves the forced command and `DEPLOY_KNOWN_HOSTS` before the first real CI deploy.

```bash
# laptop
ssh -T -i ~/.ssh/supportops_ci -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$HOME/.ssh/known_hosts.supportops" \
  deploy@<host> 12acc36e7fbd5b4cba91d98cc074ff46927b2f00; echo "exit=$?"
```

It must print `exit=0`. A redeploy of the current SHA is safe. Then check the recorded SHA:

```bash
# as azureuser
sudo -u deploy cat /opt/supportops/state/current   # 12acc36e7fbd5b4cba91d98cc074ff46927b2f00
```

`Host key verification failed` means the line in `~/.ssh/known_hosts.supportops` was taken under another name or IP than `<host>`: redo step 8 with the value `DEPLOY_HOST` holds.

### Never `docker compose down -v`

`-v` deletes the named volumes, and `caddy_data` holds the TLS certificate and the ACME account. A new certificate on every such mistake quickly runs into Let's Encrypt's rate limits. To stop the stack, use `dc down` (no `-v`) or `dc stop`.

### If SSH drops in the middle of a deploy

`deploy.sh` may have stopped at any step. Find out what is running, then rerun:

```bash
# as azureuser
dc ps --format '{{.Image}}'                       # the image the app runs now
sudo -u deploy cat /opt/supportops/state/current  # the last SHA recorded healthy
pgrep -af deploy.sh                               # is a deploy still running?
# Only when pgrep shows no deploy.sh: remove a stale lock.
sudo -u deploy rmdir /opt/supportops/deploy.lock 2>/dev/null || true
```

Then rerun the CI deploy job (Actions → the run → "Re-run jobs"), or deploy the SHA by hand with `deploy.sh <sha>`. The script is safe to rerun for the same SHA.

### Exit codes of `deploy.sh`

| Code | Meaning |
| --- | --- |
| 0 | deployed and healthy |
| 2 | bad or missing SHA |
| 3 | `.env` or `app.env` refused (key names are printed, never values) |
| 4 | pull failed; nothing changed |
| 5 | new SHA unhealthy or wrong image; rolled back to the previous SHA, which is healthy |
| 6 | unhealthy with no previous SHA (or a redeploy of the same SHA), or the rollback failed too; app left in place for `dc logs app` |
| 7 | another deploy holds `deploy.lock` |
| 8 | app healthy and recorded, but Caddy did not start |

---

## Part 2: database, rollback, migrations, checks

### Production database setup

Done once, on Neon's `prod` branch. The owner URL stays on the laptop, in one shell, and never reaches the VM or CI.

**The URL format.** Neon's connection string starts with `postgresql://`. The app and Alembic use SQLAlchemy with psycopg 3, so both URLs (the owner URL typed below and `APP_DATABASE_URL` on the VM) must start with `postgresql+psycopg://` instead. Also:

- Use the **direct** host, the one without `-pooler` in its name. Neon's pooled endpoint runs PgBouncer in transaction mode, which doesn't keep session state such as prepared statements; the app and Alembic expect a direct session.
- Keep Neon's **real database name** (the path after the host, for example `neondb`) and `?sslmode=require`.
- The role's password goes into the URL as is, so make it **URL-safe** (letters and digits only). A password with `@`, `:`, `/`, `?` or `#` breaks the URL.

```text
postgresql+psycopg://supportops_app:<url-safe password>@ep-<name>.<region>.aws.neon.tech/<neon database name>?sslmode=require
```

1. **Create the app role** on the `prod` branch, in Neon's SQL editor, with its own URL-safe password: `python3 -c "import secrets; print(secrets.token_hex(32))"` prints 64 hex characters. The role must exist before the migration, which checks that it can't bypass RLS.
   ```sql
   CREATE ROLE supportops_app LOGIN PASSWORD '<long random password>'
     NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
   ```
2. **Migrate and seed** from the laptop. Real environment variables override `.env`, so this shell, and only this one, points at `prod`. `read -rs` keeps the values off the screen and out of the shell history.
   ```bash
   # laptop, Git Bash, repo root
   export APP_ENV=production CORS_ORIGINS='[]'
   # postgresql+psycopg://, direct host, real database name, sslmode=require (see "The URL format")
   read -rs -p "Owner URL of prod: " DATABASE_URL && export DATABASE_URL
   read -rs -p "Upload admin password (20+ characters): " SEED_ADMIN_PASSWORD && export SEED_ADMIN_PASSWORD

   venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
   venv/Scripts/python -m supportops.seed
   exit   # close this shell: it holds the owner URL
   ```
   Both commands load the same settings as the API. With `APP_ENV=production` they therefore also need `JWT_SECRET` and `IP_HASH_SECRET` (at least 32 bytes each), from `.env` or the environment, although they don't use them. The seeded documents are only queued here: the worker inside the API indexes them once it starts.
3. **Configure the VM:** `APP_DATABASE_URL` in `/etc/supportops/app.env` is the `supportops_app` URL of `prod` in the format above, single-quoted (Part 1, step 5). Never the owner URL: `deploy.sh` refuses it.
4. **Check** after a deploy:
   - `https://<domain>/health` says `"db":"ok"` (AC11's `curl` below, or `curl -sS https://<domain>/health`).
   - On the VM, the secrets file has no owner URL. This prints key names only, never the URL or its password; the only line must be `APP_DATABASE_URL=`:
     ```bash
     # as azureuser
     sudo grep -o '^[A-Z_]*DATABASE_URL=' /etc/supportops/app.env
     ```
   - Once the image serves the SPA (any deploy after spec 05 merged): "Try as customer" at `https://<domain>/app/` shows the sample orders, and the admin document list shows every seeded document as `indexed`. The in-process worker polls once as soon as the API starts and goes straight on while jobs remain, so queued seed documents are indexed within minutes of the first start; after that it sleeps `WORKER_POLL_SECONDS` (600 s) unless an upload wakes it.

### Manual rollback (R25)

One command, on the VM, through the same validation, health check and image check as a CI deploy. To go back to the previous SHA:

```bash
# as azureuser
sudo -u deploy bash /opt/supportops/deploy.sh "$(sudo -u deploy cat /opt/supportops/state/previous)"; echo "exit=$?"
```

Any earlier SHA works too, as long as its image is still on the VM or in GHCR: `sudo -u deploy bash /opt/supportops/deploy.sh <40-hex-sha>`. To roll forward again, run it with the newer SHA. The state files move with each successful deploy, so after a rollback `state/previous` names the SHA you left.

A rollback can't undo a migration (below), which is why migrations must keep the old code working.

### Migrations before merge

Migrations run against `prod` **before** the feature that needs them is merged, from the laptop on the feature branch. Nothing runs them on the VM, in CI or at container start.

**Rule: a migration must keep the old code working.** When it runs, `prod` still serves the old image, and a rollback may bring an old image back later. So add first (a new nullable column, a new table), and remove or rename only in a later feature, once no deployed image uses the old shape.

```bash
# laptop, Git Bash, repo root, on the feature branch
read -rs -p "Owner URL of prod: " DATABASE_URL && export DATABASE_URL
venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
exit   # close this shell: it holds the owner URL
```

**Spec 06 migrations.** Phase B adds `0005` (the `tickets` and `tool_calls` tables, and wider `llm_calls.role` and `rate_counters.scope` checks). It only adds tables and widens CHECKs, so the old image keeps working while `prod` is ahead of it. Phase C adds `0006` (`refunds`, `approvals`), the same way.

**Head check before merging.** In a new shell, the same way, `prod`'s current revision must equal the branch's head:

```bash
# laptop, Git Bash, repo root, on the feature branch
read -rs -p "Owner URL of prod: " DATABASE_URL && export DATABASE_URL
venv/Scripts/python -m alembic -c backend/alembic.ini heads     # the branch's head
venv/Scripts/python -m alembic -c backend/alembic.ini current   # prod: must print the same id, "(head)"
exit
```

**Checkpoint tables (spec 06, ADR-0026).** LangGraph's tables are not Alembic's, so a second owner-role step follows the migration, in the same shell and also before the merge. It is safe to rerun, and it must be rerun after any upgrade of `langgraph-checkpoint-postgres`:

```bash
# laptop, Git Bash, repo root, on the feature branch (same owner-URL shell as above)
venv/Scripts/python -m supportops.graph.setup
```

The release also needs `CHECKPOINT_DATABASE_URL` in the VM's `app.env`: the `supportops_app` role on `prod`'s **direct** (non-pooled) host, same format as `APP_DATABASE_URL`. `deploy/deploy.sh` refuses a secrets file without it, so the new script must be on the VM before the merge. Copy it as in section 6, "Copying the deploy files", then compare hashes:

```bash
# laptop, repo root
sha256sum deploy/deploy.sh
# VM, as azureuser: the two hashes must be identical
cd /opt/supportops && sha256sum deploy.sh
```

Order, all before the merge: migrations, `graph.setup`, `CHECKPOINT_DATABASE_URL` in `app.env`, `deploy.sh` copied and checked. Then merge.

### Manual checks

Run these after the rehearsal and after any change to the host. `BASE=https://<domain>`.

**AC10: memory limit and open ports.**

```bash
# as azureuser
sudo docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$(dc ps -q app)"
#   prints: 2147483648 2147483648   (2 GiB, and no swap on top)
sudo docker inspect -f '{{.Config.Image}}' "$(dc ps -q app)"   # ends with the deployed SHA
sudo ss -tlnp
#   public listeners: only 22 (sshd) and 80/443 (docker-proxy, for Caddy)
```

**AC11: HTTPS and streaming.** No `-k`, so the certificate must be valid. Not `curl -I`: that sends `HEAD`, and `/health` is `GET`-only (405).

```bash
# laptop
BASE=https://<domain>
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # prints: 200
curl -sS "$BASE/health"; echo                                 # {"status":"ok","db":"ok"}
```

The chat stream, through Caddy, with a timestamp on every line. For a cited answer, the first `event: token` must come at least 0.5 s before `event: done`, and each event must arrive as its own group of lines (not all at once at the end):

```bash
# laptop. Uses one of the demo logins counted in AC12.
BASE=https://<domain>
jar="$(mktemp)"
csrf() { curl -sS -b "$jar" -c "$jar" "$BASE/auth/csrf" | sed -E 's/.*"csrf_token":"([^"]+)".*/\1/'; }
curl -sS -b "$jar" -c "$jar" -o /dev/null -w 'demo login %{http_code}\n' -X POST \
  -H "X-CSRF-Token: $(csrf)" "$BASE/demo/customer"
conv="$(curl -sS -b "$jar" -c "$jar" -X POST -H "X-CSRF-Token: $(csrf)" "$BASE/conversations" \
  | sed -E 's/.*"id":"([^"]+)".*/\1/')"
curl -sS -N -b "$jar" -c "$jar" -X POST -H "X-CSRF-Token: $(csrf)" -H 'Content-Type: application/json' \
  -d '{"content":"How long do I have to return an item?"}' "$BASE/chat/$conv/messages" \
  | while IFS= read -r line; do printf '%s %s\n' "$(date +%T.%N | cut -c1-12)" "$line"; done
rm -f "$jar"
```

**AC12: a forged `X-Forwarded-For` can't pick the counted IP.** Run this **last**: it uses up this IP's demo logins for an hour. Caddy writes `X-Forwarded-For` from the connection and the app trusts one hop, so every request counts as your one IP, whatever header you send. `DEMO_CUSTOMERS_PER_HOUR` is 5 unless `app.env` sets it, so 6 logins (fewer if you logged in during the last hour) end with `429`:

```bash
# laptop
BASE=https://<domain>
for i in 1 2 3 4 5 6; do
  jar="$(mktemp)"
  token="$(curl -sS -c "$jar" "$BASE/auth/csrf" | sed -E 's/.*"csrf_token":"([^"]+)".*/\1/')"
  curl -sS -b "$jar" -o /dev/null -w "login $i (X-Forwarded-For 203.0.113.$i): %{http_code}\n" -X POST \
    -H "X-CSRF-Token: $token" -H "X-Forwarded-For: 203.0.113.$i" "$BASE/demo/customer"
  rm -f "$jar"
done
# the last line must end with 429
```

**A demo login after idle time.** After 10+ minutes with no traffic (Neon's `prod` compute may have slept), one "Try as customer" through the domain must not return 500. If it does, save the traceback before anything else: `dc logs app --since 15m`.

### Measurements (R30)

After the first successful deploy of a SPA image: run at least **10 real chat turns** through `https://<domain>/app/` with the reranker on, including at least one cited answer and one abstention (a question the documents don't cover), and let the seeded documents reach `indexed`. Then record, in ADR-0025's measurements table:

```bash
# as azureuser
dc exec -T app cat /sys/fs/cgroup/memory.peak /sys/fs/cgroup/memory.current
#   bytes; divide by 1048576 for MiB. % of 2 GiB = peak / 2147483648 * 100
free -m                                               # host used and swap used
sudo docker inspect -f 'OOMKilled={{.State.OOMKilled}} RestartCount={{.RestartCount}}' "$(dc ps -q app)"
#   must print: OOMKilled=false RestartCount=0
sudo docker inspect -f '{{.Config.Image}}' "$(dc ps -q app)"   # the SHA for the table
```

`memory.peak` is the cgroup v2 high-water mark since the container started, so read it before any restart. The spike stays off (`SPIKE_ENABLED='false'`); these numbers come from real traffic.
