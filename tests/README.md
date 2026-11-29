# Tests

Tests of the setup and the own code of KIRA. They run in the CI on every push (`.github/workflows/ci.yml`) and can be
run by hand. All values in the tests are invented (`example.com`, `192.168.50.x`, the documentation addresses
`203.0.113.x`, test keys such as `sk-ant-api03-TESTTESTTEST`) – never put real keys, addresses or names here.

| Test | What it checks | Needs |
|---|---|---|
| `run-checks.sh secrets` | nothing in the repository looks like a real secret ([`secret-scan.py`](secret-scan.py)) | Python |
| `run-checks.sh shell` | every `*.sh`: `bash -n` and shellcheck (severity warning) | shellcheck |
| `run-checks.sh python` | every `*.py` compiles | Python |
| `run-checks.sh js` | `kira/scripts/agent-groups.js` (roles and agents per group, code execution per group) and `builder-sync.js` with a mocked LibreChat database | Node.js |
| `run-checks.sh docs` | the document services (`docs/app`): sync, search, download, templates, retiring an agent – with mocks for NAS, Onyx and Bifrost | packages of `docs/app/requirements.txt`, poppler-utils |
| `run-checks.sh admin` | the admin interface (`admin/app`): audit log chain, unlock rules, every page without names until unlocked, roles, the LibreChat queries (mongomock) and the Bifrost queries against a real PostgreSQL; agents, groups and models as change requests; the host side (`kira/scripts/admin-apply.py`): what it refuses, that a refused change puts the files back, revert; `kira/scripts/external-service.py`: add, list and remove an external service; `kira/scripts/agent-icon.py` with a stand-in for the model: a hostile answer leaves only plain shapes, no usable answer changes nothing | optional `mongomock`; `ADMIN_TEST_PG_DSN` = a throw-away PostgreSQL database |
| `run-checks.sh site` | the product page (`site/src`, built by `kira/scripts/site-build.py`): static, no script or form, German and English alike, links checked and escaped; `kira/scripts/login-check.py` against stand-ins for product page, KIRA, Keycloak and admin interface – a correct setup passes, a careless one is caught check by check | Python |
| `run-checks.sh guard` | the privacy guard (`bifrost/plugins/privacy-guard`): patterns, levels, decisions, answers | Go 1.24+ |
| `run-checks.sh compose` | the vLLM compose file (GPU servers) with every env template | Docker Compose |
| `setup/run-profiles.sh` | `setup.sh` from start to end with 13 answer profiles (full, small, privacy guard in test mode, English, without Slack, without OpenAI, without Anthropic, Azure image model …); afterwards every generated `librechat.yaml` against LibreChat's schema, agents per group with users in several groups and `GUARD_EXEMPT_GROUP` as a switch (`setup/groups_check.py`: the plan of `librechat-config.py`, the per-user profiles of `builder-sync.py` for given memberships, merged with LibreChat's own code – `tests/librechat/merge.js`), `docker compose config` of every stack switched on the collector of the admin interface with a stand-in for `docker`, `setup.sh --apply` (never waits for an answer) and the installation in the browser from the one-time code to the finished configuration (`setup/wizard_test.py`) | root, Docker, pexpect, a throw-away machine |
| `docs-de/build-pdf.py` (CI) | the German documentation renders as PDF with a stable table of contents | Playwright/Chromium, fonts |

```bash
tests/run-checks.sh                       # all checks without root/Docker; single ones: tests/run-checks.sh js docs
cd tests/librechat && npm ci && cd -      # once, for the schema check of librechat.yaml
sudo KIRA_TEST_OVERWRITE_OPT=yes tests/setup/run-profiles.sh          # all profiles
sudo KIRA_TEST_OVERWRITE_OPT=yes tests/setup/run-profiles.sh klein +wieder   # "+": on the result of the previous one
```

`run-profiles.sh` **deletes and replaces** `/opt/caddy`, `/opt/bifrost`, `/opt/kira`, `/opt/websearch`,
`/opt/onyx`, `/opt/codeinterpreter` and `/opt/docs`, removes the KIRA Docker networks and writes `/etc/cron.d/kira` –
never on the server. It starts no container: the answer "start the stacks now" is always "no", and the images
setup.sh would build (privacy guard, document services) are replaced by empty images. Logs, the generated Caddyfile
and bifrost.json of every profile: `tests/out/` (not in git).

## A new setup question

`setup.sh` asks a new question → every profile that reaches it stops with "UNEXPECTED QUESTION". Add the answer to
the profiles in [`setup/run_setup.py`](setup/run_setup.py) (`answers_voll`, `answers_klein`; most other profiles are
derived from these two) – a part of the question text is enough, a list tests wrong input first.

## Version of the LibreChat schema

[`librechat/package.json`](librechat/package.json) pins `librechat-data-provider` to the version that matches
`LIBRECHAT_TAG` in `kira/versions.env.example`. Update both together ([UPDATING.md](../kira/UPDATING.md)).
