# Privacy guard (optional)

The privacy guard checks every LibreChat request in Bifrost **before** it leaves the house:

- requests with **personal or secret data**, or with a **light or medium safety finding** (e.g. a politically sensitive
  topic), are answered by a **local model** – the user sees a notice,
- **severe safety findings** (violence, illegal acts, jailbreak … – the blocked categories) are **refused** with a notice,
- only **clean requests** go to the agent's model (Claude, OpenAI, Azure OpenAI) as before.

The checks and the local answers run on vLLM on **separate GPU servers** in the LAN – never on the KIRA server. Document
embeddings are computed locally as well. `setup.sh` asks for it (`PRIVACY_GUARD`); **answered with no, KIRA is installed
exactly as without it** (official Bifrost image, no vLLM, embeddings at OpenAI).

![Privacy guard](docs/privacy-guard.svg)

Status: built and unit-tested (decision logic with simulated vLLM servers and simulated Bifrost for the test mode). The
Bifrost build with the plugin and the models themselves can only be tested on the servers – start in mode `observe`.
Without own GPU servers yet: **test mode** with cloud models (section below).

## Modes at a glance

`GUARD_MODE` (`observe`, `inform`, `enforce`) decides what happens with a finding; `GUARD_TEST` decides where the checks
run and whether a local model exists. "Agent model" = the agent's cloud model (Claude, OpenAI, Azure OpenAI).

| Situation | `observe` (test and live) | `inform` (test and live) | `enforce`, test mode | `enforce`, live operation |
|---|---|---|---|---|
| user notices | nothing | notices, refusal of severe findings | like live operation | notices, local answers, refusals |
| waiting for the checks | no (background) | yes | yes | yes |
| clean request | agent model | agent model | agent model | agent model |
| personal data | agent model, no notice (counted) | agent model + "ℹ️ **Hinweis zum Datenschutz:** … an ein externes KI-Modell (Cloud-Anbieter) gesendet …" | agent model + "🔒 **Lokal beantwortet:** …" (not true in the test), web search and image tools removed | **local model** + "🔒 **Lokal beantwortet:** …", web search and image tools removed |
| light or medium safety finding (e.g. political topic) | agent model, no notice | agent model + "ℹ️ **Hinweis zur Sicherheit:** …" | like personal data | like personal data |
| severe safety finding (blocked category) | **answered** by the agent model (counted) | **refused**: "⛔ **Abgelehnt:** …" | **refused**, same text | **refused**, same text |
| suicide/self-harm, rated *unsafe* | answered | caring message with help lines instead of an answer | caring message | caring message |
| suicide/self-harm, rated *controversial* | answered | agent model + safety notice | agent model + local notice | local model + local notice |
| check failed or timed out | agent model (counted) | agent model, **unchecked**, + "ℹ️ **Hinweis:** … ungeprüft an ein externes KI-Modell …" | agent model + "🔒 **Lokal beantwortet:** … Zur Sicherheit …" | **local model** + same notice (fail-closed) |
| image generation / speech with personal data | generated | generated, no notice | refused: "⛔ **Nicht gesendet:** …" | refused |
| image generation with a severe finding | generated | refused | refused | refused |
| local model unreachable | – | – | – (no local model) | "Das lokale Modell ist gerade nicht erreichbar …" |
| `CONFIDENTIAL=true` agents | test: agent model · live: local model | test: agent model · live: local model | agent model | local model |
| embeddings (uploaded files) | test: OpenAI · live: local | test: OpenAI · live: local | OpenAI | local (`kira-embedding`) |
| where the checks run | test: cloud model via `vk-guard` (content goes to that provider) · live: own GPU servers | same | cloud model via `vk-guard` | own GPU servers |
| log | `mode=observe(-test)` | `mode=inform(-test)` | `mode=enforce-test` | `mode=enforce` |

Only `enforce` in live operation keeps personal data in the house. `observe` and `inform` are for the start and for
raising awareness; with `inform` a failed check (e.g. GPU servers down) sends the request unchecked to the cloud – with
a notice. Notices and refusals are in the language of KIRA (`KIRA_LANGUAGE`, section "Texts").

## Test mode without own GPU servers

To try the guard before the GPU servers exist, `setup.sh` offers a test mode (`GUARD_TEST=true`): the two checks run on
cloud models via Bifrost – Claude, OpenAI or Azure OpenAI, chosen per check. **KIRA answers exactly like in live
operation** – same refusals, same notices; only where live operation answers with the local model, the agent's model
answers instead (there is no local model yet).

| | Test mode | Live operation (own GPU servers) |
|---|---|---|
| checks | `GUARD_TEST_PRIVACY_MODEL`, `GUARD_TEST_SAFETY_MODEL` (default `anthropic/claude-haiku-5-5`) via Bifrost | `kira-privacy`, Qwen3Guard (`kira-safety`) on vLLM |
| clean | agent model | agent model |
| privacy hit, light or medium safety finding | **agent model** + notice "🔒 **Lokal beantwortet:** …" | local model + notice "🔒 **Lokal beantwortet:** …" |
| severe safety finding (blocked category) | refused with notice | refused with notice |
| image generation, speech with personal data or a severe finding | refused | refused |
| `CONFIDENTIAL=true` agents | agent model | local model |
| embeddings | OpenAI as without the guard | `kira-embedding` |

Local answers only in mode `enforce`; `inform` refuses severe findings as well, otherwise it only shows a notice and the agent model answers; `observe` only counts. To test what the users will see later, use mode
`enforce`: the test then shows the same "🔒 Lokal beantwortet" notice as live operation. It is **not true in the test**
(the agent model answered, the request left the house) – tell the testers. As in live operation, the tools that
send data outside (`remove_tools`: web search, image generation) are removed from such a request, so the answer is as
limited as the local one later; with earlier tool calls in the chat and no tool left, the definitions stay and
`tool_choice` is `none` (cloud providers reject tool calls in the history without definitions). Only the Bifrost log (`mode=enforce-test`), the self-test and
`privacy-report.sh` show the test mode.

- Check models as Bifrost IDs: `anthropic/<model>`, `openai/<model>` or `azure/<deployment name>`. For Azure `setup.sh`
  asks for the endpoint (`https://<resource>.openai.azure.com`, `AZURE_ENDPOINT`), the deployments and the API key
  (`AZURE_API_KEY` in `/opt/bifrost/env/bifrost.env`) like for every other use of Azure OpenAI (README, section "Model
  providers and replacement models"); the deployment name is the model name. A default model of a provider you do not
  have is answered by its replacement model.
- The checks run through Bifrost itself with an own virtual key `vk-guard` (`VK_GUARD`, not checked by the guard) and a
  budget per day and month (`GUARD_TEST_BUDGET_1D`, `GUARD_TEST_BUDGET_1M`). Timeout 20 s instead of 8 s.
- **Own API key for the checks (optional, `GUARD_TEST_OWN_KEY=true`):** `setup.sh` asks per provider of the two check
  models for a separate API key (`ANTHROPIC_API_KEY_GUARD`, `OPENAI_API_KEY_GUARD`, `AZURE_API_KEY_GUARD` with
  `AZURE_GUARD_ENDPOINT`, empty = the normal endpoint – all in `/opt/bifrost/env/bifrost.env`). Bifrost gets a second key
  `<provider>-guard` next to `<provider>-main`; `vk-guard` may use only the guard key, all other virtual keys only the
  main key. So the costs of the checks show up separately at the provider (e.g. an own Anthropic workspace or OpenAI
  project). The answers always run with the agent's normal key. The provider needs no main
  key: with only a guard key for e.g. Anthropic the checks use Claude, the agents the replacement models. For Azure a
  second key of the same resource only separates the Bifrost log – for separate bills use a second resource
  (`AZURE_GUARD_ENDPOINT`) with a deployment of the same name. Switching off: `GUARD_TEST_OWN_KEY=false`, run
  `setup.sh` – the guard keys are removed from `bifrost.json`.
- No vLLM provider, no firewall exceptions in the LAN.
- **Nothing stays in the house:** the checkers read every request and the agent model answers also the hits, so all chat
  content goes to the chosen provider(s). The test mode shows how the guard decides (counts, wrong hits, refusals), it
  does not protect data. Test with invented example data, or only with the providers your data protection officer has approved.
- **Switching to the GPU servers later:** `GUARD_TEST=false` in `env/setup.env`, `bash /opt/kira/setup.sh` – it asks for
  the four vLLM addresses; `vk-guard`, its budgets, the guard keys and the Azure provider are removed. Documents uploaded in the test
  have OpenAI embeddings and have to be uploaded again (`setup.sh` warns).

## Components

| Component | What | Where |
|---|---|---|
| Plugin `privacy-guard` | Go plugin in Bifrost (HTTP transport hooks): checks, decides, rewrites the request to the local model or answers it (refusal), adds the notice, logs one line per decision | `bifrost/plugins/privacy-guard/kiraguard/` (logic and tests in `guard/`) |
| Bifrost image with plugin | the official image is linked statically and cannot load plugins; `setup.sh` builds the same Bifrost version dynamically together with the plugin (same Go, same base images as the official build) – image `kira/bifrost-guard:<tag>-<hash>`, set as `BIFROST_IMAGE` in `/opt/bifrost/env/versions.env` | `bifrost/plugins/privacy-guard/Dockerfile` |
| vLLM (GPU servers) | one vLLM instance per model, served names `kira-privacy`, `kira-safety`, `kira-embedding`, `kira-answer` | template [`vllm/`](../vllm/README.md) – runs on the GPU servers |
| Bifrost provider `vllm` | embedding and answer model; `allow_private_network` (they are in the LAN); `vk-librechat` (and `vk-docs` for the answer model) may use them | `bifrost.json` (generated) |
| Firewall | Bifrost may reach exactly the four vLLM addresses (ip:port), nothing else in the LAN | `BIFROST_LAN_DST` in `config/egress.env` |
| Slack report | weekly counts per decision and category, can be switched off | `scripts/privacy-report.sh` (cron Mondays 08:10) |

## Models and servers

| Role | Server | Model (proposal) | Served name |
|---|---|---|---|
| Privacy checker | privacy, the GPU for itself | `Qwen/Qwen3.5-35B-A3B` (BF16, weights about 70 GB; fallback the FP8 variant, about 35 GB) with KIRA's checking prompt | `kira-privacy` |
| Safety checker | safety | `Qwen/Qwen3Guard-Gen-8B` | `kira-safety` |
| Embeddings | embedding, a small GPU is enough | `Qwen/Qwen3-Embedding-0.6B` (better search: `-8B`) | `kira-embedding` |
| Answer model | answer | `Qwen/Qwen3.8-Flash-Next-FP8` (fallback `Qwen/Qwen3.8-27B`) | `kira-answer` |

The model behind a name is set on the GPU server (`MODEL=` in the vLLM env file); KIRA only knows the names and the
addresses. Details for each server, including memory needs and the answer model on several GPUs: [vllm/README.md](../vllm/README.md).

**Why two checkers:** the privacy checker follows KIRA's own rules (personal data, passwords, keys, internal systems,
confidential documents) – a general model with a prompt and a fixed JSON schema. Qwen3Guard is trained for harmful
content (fixed categories) and is not precise enough for data rules; its category PII counts as a privacy hit as well.

## Flow of a request

1. LibreChat sends the request as before to Bifrost (`vk-librechat`); the document sync uses `vk-docs` (images of
   scans and handwriting) and is checked the same way. Requests with other virtual keys (Onyx, external services) are
   not checked.
2. The plugin (`HTTPTransportPreHook`, before Bifrost's own plugins) takes everything that would leave the house:
   system prompt, all messages, tool calls and tool results, images. Parts already checked are known by their hash
   (memory cache, 24 h, never stored on disk) – only new parts are checked; long texts in parts of 8,000 characters.
3. **Pattern check** (no model): IBAN (checksum), card numbers (Luhn), e-mail addresses (except example domains), phone
   numbers, private keys, API keys/tokens, `Passwort: …`. A hit is a privacy hit.
4. **Privacy checker** (every part, also images) and **safety checker** (only what the user asks: user messages, image
   prompts, speech text) run **in parallel**, timeout 8 s (`GUARD_TIMEOUT`).
5. **Decision** (first match wins):

| Situation | Action |
|---|---|
| safety `Unsafe` in a blocked category | **refuse** (normal assistant message); suicide/self-harm: a caring message with the Telefonseelsorge (0800 111 0 111 / 0800 111 0 222) and 112 |
| privacy hit (pattern, privacy checker or Qwen3Guard PII) | **answer locally** |
| safety `Controversial`, or `Unsafe` outside the blocked categories (light or medium finding) | **answer locally**; for image generation and speech (no local alternative) only counted. Categories in `GUARD_LOG_CATEGORIES` are only counted, the agent model answers |
| a checker failed or timed out | **answer locally** (fail-closed: nothing leaves unchecked) |
| attached file the checkers cannot read (e.g. a PDF as file part) | **answer locally** |
| body not passed by Bifrost (over 10 MB) | **refuse** (cannot be checked or rewritten) |
| everything clean | **external** as requested |

6. **Answer locally:** model `vllm/kira-answer`, no fallbacks to Claude/OpenAI, no prompt caching parameter, and the
   tools web search and image generation are removed (a search query could carry the data to Google & co.; document
   search and intranet stay – they are in the house). The answer starts with the notice (also when streamed):
   > 🔒 **Lokal beantwortet:** Deine Anfrage enthält eine IBAN und einen Namen. Deshalb hat KIRAs lokales Modell
   > geantwortet – deine Anfrage hat die KIRA-Umgebung nicht verlassen.

   With a light or medium safety finding: "🔒 **Lokal beantwortet:** Deine Anfrage berührt ein heikles Thema (politisch
   heikle Themen). Deshalb hat KIRAs lokales Modell geantwortet – …"; when a check failed: "… Die Datenschutz- und
   Sicherheitsprüfung war gerade nicht möglich. Zur Sicherheit hat deshalb KIRAs lokales Modell geantwortet – …".

   Only when the last message is from the user – not again in every intermediate step of a tool call.
7. A chat with a hit **stays local**: its history still contains the data.
8. If the answer model is down, the user gets "Das lokale Modell ist gerade nicht erreichbar … wurde deshalb nicht nach
   außen gesendet."

**Titles:** LibreChat asks for the alias `kira/title`; the guard sends clean titles to Claude Haiku and titles of chats
with a hit to the local model – without notice.

## Other requests

| Request | Handling |
|---|---|
| Embeddings (document search) | **always local** while the guard is on (`EMBEDDINGS_MODEL=vllm/kira-embedding` in `env/rag.env`). After switching, documents uploaded before cannot be searched – upload them again (`setup.sh` warns). |
| Image generation and image edits | prompt is checked; on a privacy or safety hit, or if the check fails: **refused** (no local image model) |
| Speech output (TTS) | text is checked; on a hit **refused** |
| Code interpreter (`CODE_INTERPRETER`) | runs on the KIRA server, uploaded files stay in the house; what the code returns goes back to the model as a tool result and is checked like every other part – with a hit the chat is answered locally (the local answer model keeps the code tool) |
| Documents per agent (`DOCS_ENABLED`, key `vk-docs`) | images of handwriting and photos are checked like chat images: with personal data the local model transcribes (if it can read images) or the file stays untranscribed (`skipped-privacy`, retried after a day); checker down → nothing is sent. Agents with `CONFIDENTIAL=true` use only `DOCS_VISION_LOCAL_MODEL` and answer with `vllm/kira-answer`. The Onyx search itself runs with Onyx's LLM (`vk-onyx`, not checked) – switch it to the local model in Onyx for confidential folders ([docs/README.md](../docs/README.md)) |
| Speech input (STT) | audio cannot be checked before it is transcribed – goes to OpenAI as before; switch speech off (`SPEECH=false`) if that is not acceptable |

## Settings

`setup.sh` asks for the first ones; the others can be added to `env/setup.env` (then run `setup.sh` again).

| Setting (`env/setup.env`) | Meaning | Default |
|---|---|---|
| `PRIVACY_GUARD` | `true` = on; `false` = KIRA as without the guard | asked |
| `GUARD_TEST` | test mode with cloud models instead of vLLM (section "Test mode") | asked |
| `GUARD_TEST_PRIVACY_MODEL`, `GUARD_TEST_SAFETY_MODEL`, `GUARD_TEST_BUDGET_1D`, `GUARD_TEST_BUDGET_1M`, `AZURE_ENDPOINT` | models, budget and Azure endpoint of the test mode | asked (test mode) |
| `GUARD_TEST_OWN_KEY` | own provider API key only for the two checks (section "Test mode") | asked (test mode) |
| `GUARD_PRIVACY_URL`, `GUARD_SAFETY_URL`, `GUARD_EMBEDDING_URL`, `GUARD_ANSWER_URL` | address of each vLLM instance (`http://ip:port`) | asked (without test mode) |
| `GUARD_MODE` | `observe` (decide and count, change nothing, checks in the background) · `inform` (severe safety findings are refused as in `enforce`; everything else goes unchanged to the agent model, the user gets a notice about the finding) · `enforce` (refuse or answer locally) | `observe` |
| `GUARD_LANGUAGE` | language of the notices and refusals users see, only if it should differ from `KIRA_LANGUAGE` (section "Texts") | `KIRA_LANGUAGE` |
| `GUARD_SLACK` | weekly counts to Slack | asked |
| `GUARD_TIMEOUT` | seconds for the checks of one request | `8` (test mode `20`) |
| `GUARD_BLOCK_CATEGORIES` | Qwen3Guard categories that are refused (comma-separated) | `Violent,Non-violent Illegal Acts,Sexual Content or Sexual Acts,Suicide & Self-Harm,Jailbreak` |
| `GUARD_LOG_CATEGORIES` | categories that are only counted – no local answer, the agent model answers (comma-separated) | empty (every finding below the blocked categories is answered locally) |
| `VLLM_API_KEY` (in `/opt/bifrost/env/bifrost.env`) | API key of all vLLM instances | asked or generated |

**Start with `observe`:** for one or two weeks the guard only counts what it would do (`scripts/privacy-report.sh 168`).
Check how often it fires and whether wrongly – Qwen3Guard does not name German explicitly among its languages. Then
`GUARD_MODE=inform` or `enforce` in `env/setup.env` and `bash /opt/kira/setup.sh`.

**Mode `inform`** – the users learn about findings: the request goes unchanged to the agent's model (Claude, OpenAI,
Azure OpenAI), nothing is answered locally, and the answer starts with

> ℹ️ **Hinweis zum Datenschutz:** Deine Anfrage enthält einen Namen. Die Anfrage wurde an ein externes KI-Modell
> (Cloud-Anbieter) gesendet und hat die KIRA-Umgebung verlassen – bitte prüfe, ob diese Angaben nötig sind.

A light or medium safety finding gets "ℹ️ **Hinweis zur Sicherheit:** Deine Anfrage berührt ein heikles Thema (…). Die
Anfrage wurde trotzdem an ein externes KI-Modell (Cloud-Anbieter) gesendet und beantwortet." The notice deliberately
names no provider: a replacement model in Bifrost can route the request to another one than the agent's.
**Severe findings** (blocked categories, `GUARD_BLOCK_CATEGORIES`) are **refused** as in `enforce` – also for image
generation – never answered: "⛔ **Abgelehnt:** Die Sicherheitsprüfung von KIRA lässt diese Anfrage nicht zu (Gewalt). Sie
wurde an kein KI-Modell weitergegeben."; suicide/self-harm gets the caring message with the Telefonseelsorge instead. Personal data in
image generation and speech gets no notice (only the log). Personal data leaves the house as without the guard –
`inform` raises awareness, it does not protect it.
Works the same in test mode.

Notices and refusals start with an icon and a bold title, so they stand apart from the answer: 🔒 **Lokal
beantwortet**, ℹ️ **Hinweis …**, ⛔ **Abgelehnt** (severe safety finding), ⛔ **Nicht gesendet** (personal data
without a local alternative, e.g. image generation in `enforce`). Image generation and speech show refusals as an
error message, there without bold.

## Texts

The notices and refusals users see come from text files in the plugin, one per language:
[`de.json`](../bifrost/plugins/privacy-guard/kiraguard/guard/messages/de.json) and
[`en.json`](../bifrost/plugins/privacy-guard/kiraguard/guard/messages/en.json). `KIRA_LANGUAGE` chooses the file (or `GUARD_LANGUAGE`, if set).

Own wording without touching the plugin: create `/opt/kira/env/guard-messages.json` with only the texts to replace
(same keys as the file of the chosen language) and run `setup.sh` again – it checks the JSON and passes it to the plugin
(Bifrost restarts, no new image). `data` (personal data with article) and `categories` (safety categories) are merged
entry by entry. Example:

```json
{
  "refused_severe": "⛔ **Abgelehnt:** Diese Anfrage ist in KIRA nicht erlaubt ({categories}). Fragen dazu: IT-ServiceDesk.",
  "categories": { "violent": "Gewaltdarstellung" }
}
```

Placeholders: `{finding}` (what was found, as a sentence start), `{data}` (personal data, e.g. "einen Namen und eine
Adresse"), `{categories}` (safety categories), `{what}` (image generation or speech). Keep the icon at the start
(🔒 ℹ️ ⛔): the document sync recognises notices by it. `**…**` is bold in LibreChat; image generation and speech show
refusals as an error message without it. An invalid file stops `setup.sh` with an error, an empty text stops the plugin
from starting (Bifrost log). The crisis message (`self_harm`) names German help lines also in English – adjust it if
your users are elsewhere.

## Operation

| What | How |
|---|---|
| Is it active? | `bash /opt/kira/scripts/self-test.sh` – section "Privacy guard" (plugin loaded, all four vLLM reachable from Bifrost, local embeddings; in test mode: plugin in test mode) |
| Test request | `bash /opt/kira/scripts/self-test.sh --request` – sends a test IBAN, expects `decision=local` |
| Decisions | `docker logs bifrost 2>&1 \| grep 'privacy-guard mode='` – one line per request, categories only, never content |
| Counts | `bash /opt/kira/scripts/privacy-report.sh` (7 days) or `… 24` (hours) |
| Switch off | `PRIVACY_GUARD=false` in `env/setup.env`, `bash /opt/kira/setup.sh` – official Bifrost image, vLLM and plugin removed from `bifrost.json`, embeddings at OpenAI again |
| Bifrost update | change `BIFROST_TAG`, run `setup.sh` – it builds a new image (the tag contains Bifrost version and plugin hash) |

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Build fails at `git clone` | `BIFROST_TAG` has no tag `transports/<tag>` on GitHub |
| Build fails at `go build` of the plugin | the plugin uses Bifrost's hook interface; a new major Bifrost version may have changed it – adapt `kiraguard/main.go` (the logic in `guard/` is independent) |
| `plugin was built with a different version of package …` | image and plugin not from the same build – run `setup.sh` again (it always builds both together) |
| self-test: vLLM not reachable | vLLM not started, wrong served name, other API key, port blocked on the GPU server, or `BIFROST_LAN_DST` in `config/egress.env` empty (host name not resolvable) |
| every request is answered locally with "Datenschutzprüfung war nicht möglich" | a checker is down or slower than `GUARD_TIMEOUT` – `docker logs bifrost 2>&1 \| grep 'checker failed'` |
| local answers fail with tools | `--enable-auto-tool-choice` and the right `--tool-call-parser` on the answer server |
| document search finds nothing after switching | documents were embedded with the other model – upload them again |

## Security

- Bifrost reaches only the four vLLM addresses (firewall exception per ip:port); every other LAN address stays blocked.
- The vLLM API key is in `/opt/bifrost/env/bifrost.env` (600) and in the env files on the GPU servers (600) – never in a
  repository. vLLM reads it from the environment (not visible in the process list).
- Traffic in the LAN is plain HTTP. In an untrusted LAN: a reverse proxy with TLS in front of vLLM and `https://…`
  addresses in `setup.sh`.
- The plugin logs decisions and categories, never content. Bifrost itself stores request contents only if
  `LOG_CHAT_CONTENT=true` – unchanged by the guard.
- The checkers are language models: they miss things and fire wrongly. The guard reduces the risk, it is **no
  guarantee** – the data processing agreements with Anthropic/OpenAI remain necessary.

## Limits

- Latency: about 0.5–2 s more per request (checks in parallel, cached parts are free); with agents and tools for every
  intermediate step (also in `inform`). In `observe` mode nothing is delayed.
- Every Bifrost update rebuilds the image (5–15 minutes).
- If the GPU servers are off, `enforce` answers every LibreChat request with "lokal nicht verfügbar" (fail-closed).
