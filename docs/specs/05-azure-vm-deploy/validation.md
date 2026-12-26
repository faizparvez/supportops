Result: PASS
Date: 2026-12-25

Commit validated: `a046251` (branch `feat/05-azure-vm-deploy`). As instructed, the full test suite was not run locally: the backend suite result comes from CI run 51748722959 on `a046251`. VM evidence comes from the author's notes in `tasks.md` (T22, T23, T23b). The [after merge] criteria were pending at validation time. They passed on 2026-12-26 with the evidence below (main CI run 51781720163 on `363c5c6`, the VM, the ADR-0025 measurements table).

Build tasks: T1–T23b are all ticked. T24–T27 are the finish stages (validate, test, review, learn), not build tasks.

## Checks
| Check | Command | Result |
|---|---|---|
| Lint | `venv/Scripts/python -m ruff check .` (local) | pass: "All checks passed!" |
| Format | `venv/Scripts/python -m ruff format --check .` (local) | pass: "237 files already formatted" |
| Type check | `venv/Scripts/python -m mypy` (local) | pass: "no issues found in 88 source files" |
| Full backend suite (unit + integration) | CI run 51748722959, job "Backend (ruff, mypy, pytest)", on `a046251` | pass: `1360 passed, 3 skipped in 61.02s` |
| Cross-tenant leak gate | CI run 51748722959, step "Cross-tenant leak count (must be 0)" | pass: "Cross-tenant leaks: 0 in 164 probes (PASS)" |
| Feature test files | `venv/Scripts/python -m pytest backend/tests/unit/test_spa.py backend/tests/unit/test_deploy_script.py backend/tests/unit/test_azure_deploy_repo_acceptance.py backend/tests/unit/test_m0b_repo_acceptance.py backend/tests/unit/test_m1_repo_acceptance.py backend/tests/unit/test_m0b_scripts_acceptance.py` (local) | pass: `301 passed, 2 skipped`. The ADR-0023 diff test, which CI skips, passes here |
| Frontend lint | `cd frontend && npm run lint` (local) | pass |
| Frontend typecheck | `npm run typecheck` (local) | pass |
| Frontend tests | `npm test` (local) | pass: 10 files, 83 tests |
| Frontend build | `npm run build` (local) | pass |
| SPA base | `bash scripts/check_spa_base.sh frontend/dist` (local and in CI's frontend job) | pass: "every src and href in frontend/dist/index.html starts with /app/" |
| Image job | CI run 51748722959, job "Image (build, checks, 2g + 512m smokes, GHCR on main)" | pass: all steps green, including the 2g gating smoke ("smoke passed (RERANKER_ENABLED=true, memory=2g)") |
| Deploy job | CI run 51748722959 (`workflow_dispatch` on the branch) | skipped, as expected off `main` |

## Acceptance criteria
| AC | Evidence | Result |
|---|---|---|
| AC1 [before merge] | CI image step "Check only the built SPA reached the image": `ok: /opt/spa/index.html present; no node or node_modules`. The build log shows `COPY --from=spa /spa/dist /opt/spa` | pass |
| AC2 [before merge] | `.dockerignore:24-26` re-excludes `frontend/node_modules`, `frontend/dist` and `**/.env*`. `test_dockerignore_keeps_path_out_of_build_context` and `test_dockerignore_keeps_build_inputs_in_context` (m0b) pass. CI step "Check secrets and dev files are not in the image" is green | pass |
| AC3 [before merge] | `scripts/check_spa_base.sh` passes locally and in CI's frontend job | pass |
| AC4 [before merge] | `test_spa.py`: `test_deep_links_return_the_index`, `test_hashed_asset_is_served`, `test_missing_asset_is_a_json_404_not_the_index`, `test_head_on_a_deep_link_is_200`, `test_traversal_never_reaches_another_file` all pass | pass |
| AC5 [before merge] | `test_paths_outside_app_keep_the_json_404`, `test_post_to_a_deep_link_is_405_not_the_index` and `test_every_api_route_answers_the_same_with_and_without_the_spa` (parametrised over routes) all pass | pass |
| AC6 [before merge] | `test_root_and_bare_app_redirect_to_app_slash` passes | pass |
| AC7 [before merge] | `test_index_and_top_level_files_are_not_cached` and `test_hashed_assets_are_immutable` pass | pass |
| AC8 [before merge] | `test_without_a_built_spa_the_api_still_works`, `test_blank_spa_dir_means_not_configured` and `test_spa_is_built_only_with_an_index` pass. The every-setting-is-in-`.env.example` test passes in CI | pass |
| AC9 [before merge] | CI step "Check the VM compose file" logs all 14 assertions as `ok` (two services; 2 GiB mem and memswap; unless-stopped; no ports or healthcheck on app; image is `IMAGE_REPO:APP_SHA`; env_file on app only; caddy environment is exactly `SITE_DOMAIN`; caddy publishes only 80/443; named volumes; json-file 10m×3; `JWT_SECRET='ab$cd'` reaches the container unchanged), then "every assertion passed" | pass |
| AC10 [before merge] | T23 evidence: `docker inspect` memory `2147483648 2147483648`; only 22/80/443 listen publicly | pass |
| AC11 [before merge] | T23 evidence: public `/health` 200 with `"db":"ok"`, using the runbook command without `-k` (`test_runbook_public_checks_validate_the_certificate`). SSE: 10 chunks, the first token 0.74 s before the last (≥ 0.5 s) | pass |
| AC12 [before merge] | T23 evidence: 429 once the 5 logins per hour were used, despite forged `X-Forwarded-For` values | pass |
| AC13 [before merge] | `git ls-files` lists only `.env.example`, `deploy/app.env.example` and `backend/migrations/env.py` (code), so no real env file is tracked. `grep -cE 'neon\.tech\|gsk_\|AIza' deploy/app.env.example` prints `0`. `test_no_real_env_file_is_tracked`, `test_app_env_example_has_no_real_credentials` and `test_app_env_example_values_are_all_single_quoted` pass. T22: `app.env` is `600 deploy` | pass |
| AC14 [before merge] | `test_deploy_script.py`: `test_forbidden_key_is_refused` and `test_forbidden_key_in_other_spellings_is_refused` (unquoted, single- and double-quoted, lower-case, `export`), `test_missing_or_wrong_required_key_is_refused` and `test_valid_single_quoted_file_with_commented_owner_url_passes` pass, with stub `docker`/`curl` on `PATH` | pass |
| AC15 [before merge] | `test_deploy_job_runs_after_every_job_on_main_push`, `test_deploy_job_has_its_own_non_cancelling_concurrency_group`, `test_workflow_concurrency_does_not_cancel_main`, `test_render_yaml_is_gone`, `test_github_dir_never_mentions_render` and `test_ci_creates_no_latest_tag` pass | pass |
| AC16 [before merge] | The deploy job is skipped in CI run 51748722959 (not a `main` push). `test_deploy_settings_step_warns_and_exits_0`, `test_deploy_ssh_pins_the_host_key_and_sends_only_the_sha` and `test_ci_never_scans_or_skips_the_host_key` pass | pass |
| AC17 [before merge] | `test_bad_sha_over_ssh_exits_2_before_any_docker_call` and `test_bad_sha_as_argument_exits_2_before_any_docker_call` (`abc`, 39 characters, upper-case, `<sha>; rm -rf /`, `id`, empty) pass. T22/T23b evidence: with the CI key, both `'id'` and no command exit 2 without a shell (PTY denied) | pass |
| AC18 [before merge] | `test_failed_pull_exits_4_and_changes_nothing`, `test_unhealthy_new_sha_rolls_back_to_the_previous_one`, `test_wrong_running_image_rolls_back`, `test_healthy_deploy_records_the_new_sha_and_exits_0`, `test_health_is_probed_inside_the_container_never_the_public_url` and `test_unhealthy_first_deploy_exits_6_and_leaves_the_app` pass | pass |
| AC19 [after merge] | `test_deploy_job_checks_the_public_health_url` passes. Live evidence: `main` CI run 51781720163 on `363c5c6`, deploy job green, `deploy.sh` exit 0, public `/health` 200 with `"db":"ok"` | pass |
| AC20 [after merge] | `test_prune_removes_every_tag_except_current_and_previous` passes. Live evidence: the VM holds only the `363c5c6` and `12acc36` image tags | pass |
| AC21 [after merge] | `test_deploy_key_file_is_removed_in_an_always_step`, `test_deploy_key_is_written_private_and_never_echoed` and `test_secrets_and_vars_are_read_only_through_env` pass. Live evidence: the deploy log of run 51781720163 shows no IP, key or database URL | pass |
| AC22 [before merge] | T22 evidence: the 2G swap survives a reboot; `unattended-upgrades` is enabled; `passwordauthentication no`. T23: public `/health` returns 200 after a VM reboot | pass |
| AC23 [before merge part] | T23 evidence: public `/health` reports `"db":"ok"`; `app.env` holds only `APP_DATABASE_URL` among the `*DATABASE_URL` keys | pass |
| AC23 [after merge part] | On https://supportops.me/app/ the sample orders and the 5 documents (all Indexed) show | pass |
| AC24 [after merge] | `test_runbook_rollback_goes_through_deploy_sh` passes. On the VM: manual rollback to `12acc36` and roll forward to `363c5c6`, both exit 0 | pass |
| AC25 [before merge] | `test_runbook_migrations_before_merge_has_the_procedure`, `test_runbook_has_the_migration_head_check` and `test_readme_links_to_the_runbook_database_sections` pass | pass |
| AC26 [before merge] | `test_adr0025_supersedes_the_0023_host_decision`, `test_adr0023_has_a_status_line_naming_0025`, `test_adr_index_lists_0025` and `test_adr0022_no_longer_adds_arm64_with_an_oracle_switch` pass. `test_adr0023_diff_only_adds_lines` passes locally against `main` (CI skips it: shallow checkout) | pass |
| AC27 [before merge] | `test_readme_names_render_only_as_history`, `test_readme_deploy_section_describes_the_vm_pipeline`, `test_roadmap_oracle_entry_is_replaced_by_this_feature`, `test_roadmap_m9_deploy_task_names_the_vm` and `test_resume_map_deploy_row_names_the_vm_files` pass | pass |
| AC28 [after merge] | `test_adr0025_has_the_measurements_table` passes. The ADR table holds the R30 measurements for `363c5c6`: `memory.peak` 542 MiB (26.5% of 2 GiB), `memory.current` 538 MiB, `OOMKilled=false`, `RestartCount=0`, host 1189 of 3856 MiB used, 0 swap | pass |
| AC29 [before merge] | `test_runbook_copies_deploy_files_by_hand_and_checks_hashes` passes. T22 evidence: the VM's `sha256sum` of `compose.yaml`, `Caddyfile` and `deploy.sh` matches this branch | pass |
| AC30 [before merge] | T23 evidence: the rehearsal deployed `12acc36…` with exit 0; public `/health` 200 with `"db":"ok"` and a valid certificate. T23b: `state/current` holds `12acc36e7fbd5b4cba91d98cc074ff46927b2f00` | pass |

## Problems
None of these block the feature. Each is a gap to note:

1. `backend/tests/unit/test_m0b_repo_acceptance.py:466` and `:497` skip forever ("T25 pending: Render memory … recorded in ADR-0023 after merge"). This feature removed Render (R22), so those Render measurements will never be taken, and the skips now hide a dead gap instead of a pending one. Likely cause: M0b's T25 was never closed when ADR-0025 superseded the host. Retire or rewrite the two tests and close M0b's T25 as superseded. Update 2026-12-26: the two Render tests stay skipped until the January cleanup.
2. `backend/tests/unit/test_azure_deploy_repo_acceptance.py:467` (`test_adr0023_diff_only_adds_lines`) always skips in CI because the checkout is shallow (no `main` ref). Here it was proven locally only. Likely cause: `actions/checkout` runs with its default `fetch-depth: 1`. A `git fetch --depth=… origin main` in the backend job would let CI enforce AC26.
3. T23 evidence: one laptop demo login hung after the VM sat idle (likely a dead pooled Neon connection). Commit `a046251` ("allow slow Neon wake-ups and drop dead connections") targets this, but the rehearsal image `12acc36` predates it, so the fix was unproven on the VM. Update 2026-12-26: after the `main` deploy and a day idle, the idle-login check worked.
4. Cosmetic: the 2g gating smoke's summary row shows the verdict `FAIL` (112.7% / 113.2%) because the percentages are still computed against the old Render 512 MiB budget (`scripts/smoke_container.sh:155`). The step passes and the comment documents this, but a reader of the CI summary may misread it now that 2g is the real limit.
