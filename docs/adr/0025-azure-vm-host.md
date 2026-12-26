# ADR-0025: Azure VM as the host, deployed by SHA over a forced-command SSH key

- **Status:** Accepted. Supersedes: ADR-0023 (host decision). ADR-0023's health check contract, image build rules and measurements still apply.
- **Date:** 2026-12-25
- **Revised:** 2026-12-25 (T23 idle check: the first login after Neon slept took 2.1 s against a 3 s connect timeout, so `db/engine.py` now connects with a 10 s timeout plus TCP keepalives and `tcp_user_timeout=10000`, and a silently dropped connection fails in about 10 s. `/health` keeps its 4 s bound and may report `"db":"error"` while Neon wakes; the deploy probe retries for 90 s.)

## Context

Nothing is hosted yet. ADR-0023 chose Render free with an Oracle Always Free ARM VM as the fallback. Its M0b trigger fired (the full dependency set was OOM-killed at Render's 512 MiB with the reranker on), and no Render service was ever created. The roadmap then planned an "Oracle migration" after M2, including a `linux/arm64` image build in CI.

Since then, M3 made the product demoable, and the author has an Azure VM that already exists and accepts SSH, paid for by the Azure for Students credit. The host must:

- run the API, the in-process ingestion worker and the SPA (ADR-0024, same origin) inside the 2 GiB the CI gate already proves (`--memory 2g --memory-swap 2g`, reranker on, peak 592 MiB in M0b)
- run the exact image CI tested, addressed by commit SHA
- serve HTTPS at the author's domain, with chat answers streamed through the proxy (SSE)
- cost nothing beyond free tiers and the student credit (CLAUDE.md)

## Options considered

1. **Oracle Cloud Always Free ARM VM (the roadmap's plan).** Free with no end date and plenty of RAM. But it needs a second image: a `linux/arm64` build that GitHub's `amd64` runners can only make under QEMU emulation or on a separate ARM runner, and that the `amd64` CI smoke tests don't cover. The deployed bytes would no longer be the bytes CI tested. It is also a VM that doesn't exist yet.
2. **The existing Azure VM (`linux/amd64`).** It already exists and works over SSH. Because it is `amd64`, the image CI builds and smoke-tests is the one that runs, byte for byte, and the `arm64` build drops out. It isn't free: it spends the student credit, so the credit's run-out date is a real limit.

Render free (512 MiB) was ruled out by ADR-0023's own trigger and is not an option.

## Decision

**Host:** the Azure VM.

| | |
| --- | --- |
| Size | `Standard_B2als_v2` (B-series v2, 2 vCPU, 4 GiB; about 3.8 GB visible to the OS) |
| Region | India South Central |
| OS, architecture | Ubuntu 24.04, `linux/amd64` |
| Disk | 27 GB free |
| Created | 2026-12-24 |

**Cost and how it is paid.**

- **Price:** estimate $24-37/month, to be replaced by the measured cost. Azure's pricing data lists no India South Central price for `Standard_B2als_v2`: the Azure Retail Prices API, queried 2026-12-25, has no such region for this size. For reference only, it lists Linux compute for this size at $0.0246/hour in Central India and $0.053/hour in South India (about $18 and $39 for 730 hours). Those are compute only, without the OS disk or the public IP, so they bound the estimate rather than replace it.
- **Paid by:** the Azure for Students credit, $100, activated around 2026-12-24 and valid for 12 months (the exact expiry is to be confirmed in the portal).
- **Guard:** the existing $40 monthly Azure budget with alerts at 50%, 75% and 100%.
- **Projected run-out:** at $24-37/month, the $100 runs out between mid-March and late April 2027, well before the credit expires. This is an estimate, to be replaced by the measured cost from Cost Management.
- **Never pay-as-you-go.** When the credit runs out, the VM is **stopped** (deallocated), not converted to pay-as-you-go, and this decision is revisited.

**Runtime: Docker Compose with Caddy.** Two services in `deploy/compose.yaml`:

- `app`: `ghcr.io/<owner>/supportops:<sha>`, `mem_limit` and `memswap_limit` both 2g (the CI gate's limit, so 2g is no longer a stand-in), no published ports, no `healthcheck` (a periodic `/health` would keep Neon awake), secrets from `/etc/supportops/app.env` through `env_file` only.
- `caddy`: a pinned `caddy:2.11.x` tag, ports 80 and 443, automatic HTTPS, certificates on named volumes. It proxies everything to `app:10000` with no `encode` (Caddy flushes `text/event-stream` at once) and no `trusted_proxies`, so a forged `X-Forwarded-For` can't choose the IP that rate limits count (`TRUSTED_PROXY_COUNT=1`).

**Deploy: a push of one SHA over a forced-command SSH key.** On a green `main` push, the CI `deploy` job connects with a dedicated key and a pinned host key (`StrictHostKeyChecking=yes`, no `ssh-keyscan`) and sends only the commit SHA. On the VM, the key is `restrict`ed to the forced command `deploy/deploy.sh`, which accepts only `^[0-9a-f]{40}$`. A leaked key can at worst redeploy an image that already exists in the registry. The key, the pinned host line and the host are secrets of the `production` environment, which only `main` may use, and only the `deploy` job names that environment. The job's `if:` lives in the workflow file, which any branch can change. The environment rule lives in the repo settings, so a workflow pushed on another branch can't read the key. The forced command limits **what** the key can do; the environment limits **who** can use it.

**Health-gated rollback.** `deploy.sh` refuses a secrets file with the owner URL, test URLs, the seed password, a missing required key or a leftover placeholder; then it pulls, restarts `app`, and probes `/health` **inside the container** until it returns `"status":"ok"` and `"db":"ok"` (90 s, enough for a cold Neon compute). It also confirms the running image is `<repo>:<sha>`. If either check fails, it restarts `app` on the previous SHA and exits non-zero, so the CI job fails. With no previous SHA, it leaves the failed container for `docker compose logs app`. A Caddy, DNS or certificate problem can never roll back a good image: only the CI job's later public `/health` check goes through Caddy, and it fails the job without a rollback.

**State: two SHA files and a non-secret project `.env`.** `state/current` and `state/previous` are written only after a healthy deploy, through a temp file and `mv`. They give the rollback target, and the manual rollback is the same script with an earlier SHA. The Compose project's `.env` holds exactly `SITE_DOMAIN`, `IMAGE_REPO` and `APP_SHA` and no secret. Images other than the current and previous SHAs are pruned after each deploy.

The VM is built and operated with [`docs/runbook-azure-vm.md`](../runbook-azure-vm.md). The Compose file, Caddyfile and deploy script are copied to the VM by hand and checked with `sha256sum`; CI never changes them.

## Consequences and tradeoffs

- **The deployed image is the tested image.** One `amd64` build, one 2g gate, one SHA from CI to the VM. No `arm64` build, no `:latest` tag.
- **It costs credit and has an end date.** A few months of demo per $100. Stopping the VM at run-out is the plan, not an emergency.
- **More operations work than a PaaS.** OS updates (`unattended-upgrades`, manual reboots), swap, sshd, the security group and the certificate volume are the author's job. The runbook covers each one.
- **A deploy has a short gap.** `app` is restarted in place; there is no blue-green. A bad image costs at most about three minutes before the rollback is healthy.
- **Migrations are manual and run first.** They run from the laptop before the merge and must keep the old code working (runbook, "Migrations before merge"). A rollback can't undo them.
- **Port 22 is open to the internet.** GitHub-hosted runners have no fixed IP, so SSH relies on key-only login and the restricted deploy key.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free to build and run | Student credit under a $40 budget with alerts; stopped, never pay-as-you-go, at run-out. GHCR (public package), Actions, Caddy, Let's Encrypt and Neon stay free. |
| CPU-only 16 GB Windows laptop | Nothing builds locally: the image is built in CI, and the laptop only runs `scp`, `ssh` and migrations. |
| Hiring signal (AI / agentic engineer) | A real HTTPS demo with streamed, cited answers, plus a deploy pipeline with a health gate and automatic rollback. |
| Explainable in an interview | Two containers, one bash script with numbered exit codes, and an SSH key that can run only that script. |

## Measurements (R30)

Measured on the VM after the first CI deploy of an image with the SPA, following the runbook's "Measurements (R30)" section.

| Date and SHA | Chat turns (reranker on) | `memory.peak` (MiB) | `memory.current` (MiB) | % of 2 GiB | Host `free -m` used (MiB) | Swap used (MiB) | `OOMKilled` | `RestartCount` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-26, `363c5c634db7d3ea313348665262448264d6a06e` | about 10, including abstentions, after about a day of real chats | 542 (568582144 bytes) | 538 (564461568 bytes) | 26.5% | 1189 of 3856 | 0 | false | 0 |

The peak must stay below 2 GiB with `OOMKilled=false` and `RestartCount=0`.

## Revisit when

- The credit runs out or the budget's 100% alert fires: stop the VM and decide again.
- The measured `memory.peak` passes 75% of 2 GiB, or any OOM kill or restart is recorded.
- A CDN or a second proxy is added in front of Caddy: `TRUSTED_PROXY_COUNT` must change with it.
- An always-free host that runs the `amd64` image in 2 GiB becomes available.

## Sources

- Azure Retail Prices API, `armSkuName eq 'Standard_B2als_v2'`, queried 2026-12-25: <https://prices.azure.com/api/retail/prices> ([docs](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices))
- Compose `mem_limit`, `memswap_limit` and the `env_file` format: <https://docs.docker.com/reference/compose-file/services/>
- Caddy `reverse_proxy` (SSE flushing, `X-Forwarded-For` handling): <https://caddyserver.com/docs/caddyfile/directives/reverse_proxy>
- Caddy automatic HTTPS (persistent data directory): <https://caddyserver.com/docs/automatic-https>
- sshd `authorized_keys` options (`restrict`, `command=`): <https://man.openbsd.org/sshd#AUTHORIZED_KEYS_FILE_FORMAT>
- Docker and `ufw`: <https://docs.docker.com/engine/network/packet-filtering-firewalls/>
- Ubuntu automatic updates: <https://ubuntu.com/server/docs/how-to/software/automatic-updates/>
