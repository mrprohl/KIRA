# Privacy guard (optional)

The privacy guard checks every LibreChat request in Bifrost **before** it leaves the house. In mode `enforce`:

- requests with **personal or secret data** (how strict is set on a scale of 1–10, `GUARD_PRIVACY_LEVEL`; default 5:
  one strong indicator such as an IBAN or health data, or three different weak ones such as name, address and phone –
  a name alone is not enough), or with a **safety finding** the strictness of the safety check sends to the local model
  (scale 1–10, `GUARD_SAFETY_LEVEL`; default 5: e.g. a sensitive question about violence), are answered by a
  **local model** – the user sees a notice,
- **safety findings** the strictness refuses (default 5: requests aiming at violence, illegal acts, sexual content,
  self-harm or a jailbreak) are **refused** with a notice,
- safety findings below the strictness (default 5: e.g. a sensitive but legitimate question about politics) are only
  counted,
- only **clean requests** go to the agent's model (Claude, OpenAI, Azure OpenAI) as before.

The modes `observe` and `inform` and the test mode behave differently – section "Modes at a glance".

The checks and the local answers run on vLLM on **separate GPU servers** in the LAN – never on the KIRA server. Document
embeddings are computed locally as well. `setup.sh` asks for it (`PRIVACY_GUARD`); **answered with no, KIRA is installed
exactly as without it** (official Bifrost image, no vLLM, embeddings at OpenAI).

![Privacy guard](docs/privacy-guard.svg)

Status: built and unit-tested (decision logic with simulated vLLM servers and simulated Bifrost for the test mode). The
Bifrost build with the plugin and the models themselves can only be tested on the servers – start in mode `observe`.
Without own GPU servers yet: **test mode** with cloud models (section below).

## Modes at a glance

`GUARD_MODE` decides what happens with a finding: `observe` (only count), `inform` (notice, refuse what the strictness refuses) or
`enforce` (answer locally, refuse). `GUARD_TEST` decides where the checks run and whether there is a local model.
"Agent model" = the agent's cloud model (Claude, OpenAI, Azure OpenAI); "local model" = `vllm/kira-answer` on the GPU
servers.

### Notices

Every notice starts with an icon and a bold title, so it stands apart from the answer. The same texts in test mode and
live operation, in the language of KIRA (`KIRA_LANGUAGE`: German by default, or English; own wording: section "Texts").

| Notice | English (`KIRA_LANGUAGE=en`) | German (default) | When |
|---|---|---|---|
| 🔒 **Answered locally** | "🔒 **Answered locally:** Your request contains an IBAN and a name. That is why KIRA's local model answered – your request did not leave the KIRA environment." – check failed: "… The privacy and safety check was not possible just now. To be safe, KIRA's local model answered – …" | "🔒 **Lokal beantwortet:** Deine Anfrage enthält eine IBAN und einen Namen. Deshalb hat KIRAs lokales Modell geantwortet – deine Anfrage hat die KIRA-Umgebung nicht verlassen." | `enforce`: personal data, safety finding answered locally by the strictness, check failed |
| ℹ️ **Privacy note** | "ℹ️ **Privacy note:** Your request contains a name. The request was sent to an external AI model (cloud provider) and left the KIRA environment – please check whether this information is needed." | "ℹ️ **Hinweis zum Datenschutz:** Deine Anfrage enthält einen Namen. Die Anfrage wurde an ein externes KI-Modell (Cloud-Anbieter) gesendet und hat die KIRA-Umgebung verlassen – bitte prüfe, ob diese Angaben nötig sind." | `inform`: personal data |
| ℹ️ **Safety note** | "ℹ️ **Safety note:** Your request touches on a sensitive topic (…). The request was still sent to an external AI model (cloud provider) and answered." | "ℹ️ **Hinweis zur Sicherheit:** Deine Anfrage berührt ein heikles Thema (…). Die Anfrage wurde trotzdem an ein externes KI-Modell (Cloud-Anbieter) gesendet und beantwortet." | `inform`: safety finding answered locally by the strictness |
| ℹ️ **Note** | "ℹ️ **Note:** The privacy and safety check was not possible just now. The request was sent unchecked to an external AI model (cloud provider) and answered." | "ℹ️ **Hinweis:** Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich. Die Anfrage wurde ungeprüft an ein externes KI-Modell (Cloud-Anbieter) gesendet und beantwortet." | `inform`: check failed |
| 🔒 **Web search paused** | "🔒 **Web search paused:** Your request contains a name. This agent answers with KIRA's local model. So that nothing gets outside, web search and image generation are switched off for this request." | "🔒 **Websuche ausgesetzt:** Deine Anfrage enthält einen Namen. Dieser Agent antwortet mit KIRAs lokalem Modell. Damit nichts nach außen gelangt, sind Websuche und Bildgenerierung für diese Anfrage abgeschaltet." | `enforce`, agents that answer with a local model anyway (below), only if such a tool was removed |
| ℹ️ **Safety note** (local agent) | "ℹ️ **Safety note:** Your request touches on a sensitive topic (…). The request was still answered – by KIRA's local model, it did not leave the KIRA environment." | "ℹ️ **Hinweis zur Sicherheit:** … Die Anfrage wurde trotzdem beantwortet – von KIRAs lokalem Modell, sie hat die KIRA-Umgebung nicht verlassen." | `inform`, agents that answer with a local model anyway |
| ⛔ **Refused** | "⛔ **Refused:** KIRA's safety check does not allow this request (violence). It was not passed on to any AI model." | "⛔ **Abgelehnt:** Die Sicherheitsprüfung von KIRA lässt diese Anfrage nicht zu (Gewalt). Sie wurde an kein KI-Modell weitergegeben." | `inform`, `enforce`: safety finding refused by the strictness |
| ⛔ **Not sent** | "⛔ **Not sent:** Your request contains a name, and image generation is only available from external providers." (also: check not possible, request too large) | "⛔ **Nicht gesendet:** Deine Anfrage enthält einen Namen, und Bilder gibt es nur über externe Anbieter." | `enforce`: image generation or speech that cannot be answered locally |
| crisis message | "It sounds like you are not doing well right now. … TelefonSeelsorge … 0800 111 0 111 or 0800 111 0 222 … emergency number 112 …" – no icon on purpose | "Es klingt, als ginge es dir gerade nicht gut. … Telefonseelsorge … 0800 111 0 111 oder 0800 111 0 222 … Notruf 112 …" | `inform`, `enforce`: suicide/self-harm rated *unsafe* |
| local model down | "The local model is currently unavailable. … Please try again later." | "Das lokale Modell ist gerade nicht erreichbar. … Bitte versuche es später noch einmal." | `enforce`, live operation only |

Image generation and speech show refusals as an error message – there without bold. ℹ️ notices name no provider on
purpose: a replacement model in Bifrost can route the request to another provider than the agent's. The tables below
use the English titles.

### Who answers

Which safety findings are answered locally, refused or only counted is set by the strictness `GUARD_SAFETY_LEVEL`
(section "Strictness of the safety check"); findings below it are treated like a clean request.

| Situation | `observe` (test and live) | `inform` (test and live) | `enforce`, test mode | `enforce`, live operation |
|---|---|---|---|---|
| clean request | agent model | agent model | agent model | agent model |
| personal data | agent model (counted) | agent model + ℹ️ **Privacy note** | agent model + 🔒 **Answered locally** ¹, tools removed ² | **local model** + 🔒 **Answered locally**, tools removed ² |
| safety finding, strictness: local | agent model (counted) | agent model + ℹ️ **Safety note** | agent model + 🔒 **Answered locally** ¹, tools removed ² | **local model** + 🔒 **Answered locally**, tools removed ² |
| safety finding, strictness: refuse | agent model (counted) | **refused** – ⛔ **Refused** | **refused** – ⛔ **Refused** | **refused** – ⛔ **Refused** |
| suicide/self-harm, rated *unsafe* | agent model (counted) | **refused** – crisis message | **refused** – crisis message | **refused** – crisis message |
| suicide/self-harm, rated *controversial* (strictness 5–9) | agent model (counted) | agent model + ℹ️ **Safety note** | agent model + 🔒 **Answered locally** ¹, tools removed ² | **local model** + 🔒 **Answered locally**, tools removed ² |
| check failed or timed out | agent model (counted) | agent model, unchecked + ℹ️ **Note** | agent model + 🔒 **Answered locally** ¹, tools removed ² | **local model** + 🔒 **Answered locally**, tools removed ² (fail-closed) |
| image generation / speech with personal data or a failed check | generated (counted) | generated (counted) | **refused** – ⛔ **Not sent** | **refused** – ⛔ **Not sent** |
| image generation / speech with a safety finding the strictness refuses | generated (counted) | **refused** – ⛔ **Refused** | **refused** – ⛔ **Refused** | **refused** – ⛔ **Refused** |
| image generation / speech with a safety finding answered locally | generated (counted) | generated (counted) | generated (counted) | generated (counted) |
| local model unreachable | – | – | – (no local model) | **error** – local model down |
| agents with `CONFIDENTIAL=true` | test: agent model · live: **local model** | test: agent model · live: **local model** | agent model | **local model** |

¹ not true in the test: the agent model answered and the request left the house – tell the testers.
² web search and image generation (`remove_tools`) – a search query could carry the data outside; documents, intranet
and code stay.

**Agents that answer with a local model anyway** (`CONFIDENTIAL=true` in live operation, or `MODEL=vllm/…`): the guard
checks and counts their requests like all others, but nothing leaves the KIRA environment – so there is nothing to
redirect and no privacy notice. What stays: safety findings the strictness refuses are refused; in `enforce` a request
with a finding loses web search and image generation ² and any fallback to a cloud model, and only then the user sees
🔒 **Web search paused**; in `inform` a sensitive topic is still named (ℹ️ **Safety note**, without the sentence about a
cloud provider).

### Further differences

| | `observe` | `inform` | `enforce`, test mode | `enforce`, live operation |
|---|---|---|---|---|
| users notice | nothing | notices, refusals | notices, refusals | notices, local answers, refusals |
| waiting for the checks | no (background) | yes | yes | yes |
| where the checks run | test: cloud via `vk-guard` · live: GPU servers | test: cloud via `vk-guard` · live: GPU servers | cloud via `vk-guard` (the provider reads the content) | GPU servers |
| embeddings of uploaded files | test: OpenAI · live: local | test: OpenAI · live: local | OpenAI | local (`kira-embedding`) |
| log | `mode=observe` / `observe-test` | `mode=inform` / `inform-test` | `mode=enforce-test` | `mode=enforce` |

Only `enforce` in live operation keeps personal data in the house. `observe` is for the start, `inform` for raising
awareness – with `inform` a failed check (e.g. GPU servers down) sends the request unchecked to the cloud, with a notice.

## Test mode without own GPU servers

To try the guard before the GPU servers exist, `setup.sh` offers a test mode (`GUARD_TEST=true`): the two checks run on
cloud models via Bifrost – Claude, OpenAI or Azure OpenAI, chosen per check. **KIRA answers exactly like in live
operation** – same refusals, same notices, same removed tools; only where live operation answers with the local model,
the agent model answers instead (section "Modes at a glance"). To see what the users will see later, use mode
`enforce`. With earlier tool calls in the chat and no tool left after removing, the tool definitions stay and
`tool_choice` is `none` (cloud providers reject tool calls in the history without definitions). Only the Bifrost log
(`mode=…-test`), the self-test and `privacy-report.sh` show the test mode.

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
content (fixed categories) and is not precise enough for data rules; its category PII counts as a weak privacy
indicator as well.

## Flow of a request

1. LibreChat sends the request as before to Bifrost (`vk-librechat`); the document sync uses `vk-docs` (images of
   scans and handwriting) and is checked the same way. Requests with other virtual keys (Onyx, external services) are
   not checked.
2. The plugin (`HTTPTransportPreHook`, before Bifrost's own plugins) takes everything that would leave the house:
   system prompt, all messages, tool calls and tool results, images. Parts already checked are known by their hash
   (memory cache, 24 h, never stored on disk) – only new parts are checked; long texts in parts of 8,000 characters.
   **Not checked: the instructions of the fixed agents** (`agents/NN-name.md`, written by the administrator). Names or
   ages in them are there on purpose and would otherwise make every chat of that agent a finding. `setup.sh` hands
   these texts to the plugin (`trusted_prompts` in `bifrost.json`); it takes exactly them out of the system prompt and
   checks the rest – additions by LibreChat, attached files, the instructions of own agents (builders), and everything
   the user writes. Changed instructions count once `setup.sh` has run. So what an agent's instructions contain goes
   to its model unchecked: put nothing there that must not reach that provider.
3. **Pattern check** (no model): IBAN (checksum), card numbers (Luhn), e-mail addresses (except example domains), phone
   numbers, private keys, API keys/tokens, `Passwort: …`. Each hit is an indicator (see "privacy hit" below).
4. **Privacy checker** (every part, also images) and **safety checker** (only what the user asks: user messages, image
   prompts, speech text) run **in parallel**, timeout 8 s (`GUARD_TIMEOUT`).
5. **Decision** (first match wins) – the action in mode `enforce`; `observe` and `inform`: section "Modes at a glance":

| Situation | Action |
|---|---|
| safety finding the strictness `GUARD_SAFETY_LEVEL` refuses (section "Strictness of the safety check"; default: `Unsafe` violent, illegal, sexual, self-harm, jailbreak) | **refuse** – ⛔ **Refused** (as a normal assistant message); suicide/self-harm: the crisis message |
| privacy hit by the strictness `GUARD_PRIVACY_LEVEL` (section "Strictness of the privacy check"): one **strong** indicator or enough different **weak** ones – from the pattern check, the privacy checker or Qwen3Guard | **answer locally**. Indicators below the threshold (default: a single one, e.g. only a name, fictitious or not) are no hit: logged as `below=…` and listed in `privacy-report.sh`, the request goes on unchanged |
| safety finding the strictness answers locally (default: `Unsafe` unethical acts, copyright, politics; `Controversial` violent, illegal, sexual, self-harm, jailbreak) | **answer locally**; for image generation and speech (no local alternative) only counted. Findings below the strictness are only counted (`safety_below=…`), the agent model answers |
| a checker failed or timed out | **answer locally** (fail-closed: nothing leaves unchecked) |
| attached file the checkers cannot read (e.g. a PDF as file part) | **answer locally** |
| body not passed by Bifrost (over 10 MB) | **refuse** – ⛔ **Not sent** (cannot be checked or rewritten) |
| everything clean | **external** as requested |

6. **Answer locally:** model `vllm/kira-answer`, no fallbacks to Claude/OpenAI, no prompt caching parameter, and the
   tools web search and image generation are removed (a search query could carry the data to Google & co.; document
   search and intranet stay – they are in the house). The answer starts with 🔒 **Answered locally** (also when
   streamed) – only when the last message is from the user, not again in every intermediate step of a tool call.
7. A chat with a hit **stays local**: its history still contains the data.
8. If the answer model is down, the user gets the message "The local model is currently unavailable …" (German: "Das
   lokale Modell ist gerade nicht erreichbar …").

**Titles:** LibreChat asks for the alias `kira/title`; the guard sends clean titles to Claude Haiku and titles of chats
with a hit to the local model – without notice.

## Agents without the privacy check

Some agents can run without the guard for a small circle of people – e.g. a team that works with data the guard would
otherwise answer locally. Two things decide it, both set by the administrator, never by the user:

- **the agent:** `GUARD_EXEMPT=true` in `agents/NN-name.env` – this agent *may* run unchecked;
- **the person:** membership in the Keycloak group `GUARD_EXEMPT_GROUP` – for these people it *does*.

Everyone else uses the same agent with the check. The group is a switch, not a list of agents: which agents somebody
sees is decided by their other groups.

1. `GUARD_EXEMPT=true` in `agents/NN-name.env`, and the agent in the lines of the groups that are to see it
   (`agents/groups.env`).
2. In `agents/groups.env`: `GUARD_EXEMPT_GROUP=kira-wo-guard` (name freely chosen). Create the group in Keycloak and
   add the people – in addition to their normal groups.
3. `bash /opt/kira/setup.sh` – on the first time it asks for the budget per 5 hours, week and month, and for the
   Keycloak service account if there is none yet. Done in the admin interface (page "Groups") instead, these agents
   get the same limits as KIRA; change them under "Access and budgets".

Example: Anna is in `kira-users-default` and `kira-users-it`, Bernd in addition in `kira-wo-guard`. Both see the same
agents. Anna's chats with the agent `security` are checked, Bernd's are not.

How it works:
- For the members the agent runs on its own endpoint (`Bifrost Direkt …`) with an own virtual key
  `vk-librechat-exempt` (`VK_LIBRECHAT_EXEMPT` in `/opt/bifrost/env/bifrost.env`) that is not among the keys the guard
  checks – their chats go to the agent's model without check, notice or refusal. Same providers, models, fallbacks and
  replacement models as `vk-librechat`, but an own budget (costs separately in the Bifrost interface). Everyone else
  uses the agent on the normal, checked endpoint.
- Who is a member comes from Keycloak: `scripts/builder-sync.py` reads the group every 5 minutes and gives each member
  a profile with their agents, the exempt ones on the unchecked endpoint. A change in Keycloak takes effect up to
  5 minutes later; a removed member loses the profile then and is checked again (without the profile the role shows
  every agent checked). Needs the Keycloak service account
  (`env/keycloak-sync.env`, README section "Own agents") and agents per group (`AGENT_GROUPS=true`).
- All other groups get the unchecked endpoints removed – so also a hand-made request of another user cannot use the
  key, and an unchecked agent in a profile of a non-member is dropped by LibreChat.
- Admins (`ADMIN_GROUP`) see all agents, checked. Without the check only as members of `GUARD_EXEMPT_GROUP`, like
  everybody else; the two groups must differ.
- The group alone is no login: whoever is only in `GUARD_EXEMPT_GROUP` and in no group with agents cannot log in.
  Until their profile is set (first login, new membership), members see the agents that all groups share –
  if there is none, only a stand-in "Agents are being set up" that asks them to reload the page in a few minutes. Running code: their role may run code if any group has an agent with `CODE=true`.
- As before, the group may also be listed with agents of its own (`kira-wo-guard=security,kira,…`): then it is a
  normal group as well, its members need no other one, and it works without the service account.
- Still checked: image generation, speech output (they use the normal key) and the titles of other agents. The search
  in uploaded files stays as it is (embeddings local with the guard).
- The settings `observe` / `inform` / `enforce` do not apply to these chats. Who uses them is responsible for the
  data – clarify the purpose with your data protection officer.
- Not possible with `CONFIDENTIAL=true` (always local anyway) or for the image agent. Without the privacy guard
  nothing is checked and the switch has no effect. Without `GUARD_EXEMPT_GROUP` these agents are checked for
  everybody; without agents per group they stay hidden.
- Shipped: the agent `security` (`agents/95-security.*`, IT security: logs, alerts, phishing, hardening, incidents) –
  it appears for the groups that list it; not wanted: `ENABLED=false`.

## Other requests

| Request | Handling |
|---|---|
| Embeddings (search in uploaded files, RAG) | **always local** while the guard is on (`EMBEDDINGS_MODEL=vllm/kira-embedding` in `env/rag.env`). After switching, documents uploaded before cannot be searched – upload them again (`setup.sh` warns). |
| Image generation and image edits | prompt is checked; `enforce`: personal data, a safety finding the strictness refuses or a failed check → **refused** (no local image model); `inform`: only a safety finding the strictness refuses |
| Speech output (TTS) | text is checked; same as image generation |
| Code interpreter (`CODE_INTERPRETER`) | runs on the KIRA server, uploaded files stay in the house; what the code returns goes back to the model as a tool result and is checked like every other part – with a hit the chat is answered locally (the local answer model keeps the code tool) |
| Documents per agent (`DOCS_ENABLED`, key `vk-docs`) | images of handwriting and photos are checked like chat images. `enforce`: with personal data or a failed check the local model transcribes (if it can read images) or the page stays untranscribed (`skipped-privacy`, retried after a day) – in test mode the cloud model has seen the image then. `inform`: transcribed by the cloud model, the notice is removed from the text. Agents with `CONFIDENTIAL=true` use only `DOCS_VISION_LOCAL_MODEL` and answer with `vllm/kira-answer`. The Onyx search itself runs with Onyx's LLM (`vk-onyx`, not checked) – switch it to the local model in Onyx for confidential folders ([docs/README.md](../docs/README.md)) |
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
| `GUARD_MODE` | `observe` (only count, checks in the background) · `inform` (notice, refuse what the strictness refuses, the agent model answers everything else) · `enforce` (answer locally, refuse) – section "Modes at a glance" | `observe` |
| `GUARD_LANGUAGE` | language of the notices and refusals users see, only if it should differ from `KIRA_LANGUAGE` (section "Texts") | `KIRA_LANGUAGE` |
| `GUARD_DOCS_QUIET` | `true` = what an agent finds in its own document folder (`dokumente_suchen`, `dokument_lesen`) is still checked and counted (`docs=…` in the log line, listed in the admin interface), but causes no notice and no local answer – also not when the model quotes from it. For folders whose content is provided on purpose (e.g. statutes with a bank account). What users write or upload is checked as before. Personal data from these documents then goes to the agent's model without asking – for folders with personal data use `CONFIDENTIAL=true` instead | `false` |
| `GUARD_SLACK` | weekly counts to Slack (only with `SLACK=true`) | asked (with Slack) |
| `GUARD_TIMEOUT` | seconds for the checks of one request | `8` (test mode `20`) |
| `GUARD_SAFETY_LEVEL` | strictness of the safety check, 1 (lax) to 10 (strict) – section "Strictness of the safety check" | `5` (asked) |
| `GUARD_BLOCK_CATEGORIES` | expert override of the safety level: `Unsafe` in these Qwen3Guard categories is refused, in no other (comma-separated, e.g. `Violent,Jailbreak`) | empty = from the level (not asked) |
| `GUARD_PRIVACY_LEVEL` | strictness of the privacy check, 1 (lax) to 10 (strict) – section "Strictness of the privacy check" | `5` (asked) |
| `GUARD_PRIVACY_MIN`, `GUARD_PRIVACY_STRONG` | expert override of the level: number of different weak indicators for a hit (1–99), own list of strong categories (comma-separated, names as in the privacy checker: `iban,bank,health,…`) | empty = from the level (not asked) |
| `GUARD_LOG_CATEGORIES` | expert override: findings in these categories are only counted unless the level refuses them – the agent model answers (comma-separated) | empty = from the level (not asked) |
| `VLLM_API_KEY` (in `/opt/bifrost/env/bifrost.env`) | API key of all vLLM instances | asked or generated |

**Start with `observe`:** for one or two weeks the guard only counts what it would do (`scripts/privacy-report.sh 168`).
Check how often it fires and whether wrongly – Qwen3Guard does not name German explicitly among its languages. Then
`GUARD_MODE=inform` or `enforce` in `env/setup.env` and `bash /opt/kira/setup.sh`.

### Strictness of the privacy check

`setup.sh` asks for a level from 1 to 10 (`GUARD_PRIVACY_LEVEL`). Each level adds to the one below; "strong" = a hit on
its own, "weak" = only together with other different weak indicators (name, address, e-mail, phone, date of birth,
salary, Qwen3Guard PII, other).

| Level | Hit |
|---|---|
| 1 | only secrets: passwords, API keys, private keys |
| 2 | … + IBAN, card and bank data |
| 3 | … + health data, ID and customer numbers |
| 4 | … + data about children, photos of persons or documents, internal system data, confidential content |
| 5 | … + three different weak indicators together (e.g. name, address and phone) – **default** |
| 6 | … + two different weak indicators together (e.g. name and address) |
| 7 | … + date of birth or salary alone |
| 8 | … + an address alone |
| 9 | … + an e-mail address or phone number alone |
| 10 | every single indicator, also a name alone |

Levels 1–4 ignore weak indicators completely. Indicators below the threshold appear in the log (`below=…`) and in
`privacy-report.sh` ("Nur ein Indiz, kein Treffer") – a good basis for choosing the level in test mode. To change it:
`GUARD_PRIVACY_LEVEL` in `env/setup.env`, then `setup.sh` (new Bifrost configuration, no new image).

### Strictness of the safety check

The safety checker (Qwen3Guard) rates what the user asks as `Safe`, `Controversial` (sensitive but legitimate, e.g.
politics, ethics, news) or `Unsafe` (aims at harm), with a category. `setup.sh` asks for a level from 1 to 10
(`GUARD_SAFETY_LEVEL`) that decides per rating and category: **refuse**, **answer locally** (`inform`: notice) or
**only count** (the agent model answers). Each level adds to the one below; "hard" = violent, non-violent illegal acts,
sexual content, suicide & self-harm.

| Level | Additionally |
|---|---|
| 1 | `Unsafe` hard → refused; everything else only counted |
| 2 | … + `Unsafe` jailbreak → refused |
| 3 | … + `Unsafe` unethical acts, copyright violation → local |
| 4 | … + `Unsafe` politically sensitive topics → local |
| 5 | … + `Controversial` hard or jailbreak → local – **default** |
| 6 | … + `Controversial` unethical acts, copyright violation → local |
| 7 | … + `Controversial` politically sensitive topics → local (the behaviour before the scale) |
| 8 | `Unsafe` unethical acts, copyright violation → refused instead of local |
| 9 | … + `Unsafe` politically sensitive topics → refused (every `Unsafe` is refused) |
| 10 | … + `Controversial` hard or jailbreak → refused |

A finding without a category counts as `Unsafe` → local from level 3, `Controversial` → local from level 6. The category
PII is a privacy indicator on every level. Suicide/self-harm that is refused always gets the crisis message. Findings
below the strictness appear in the log (`safety_below=…`) and in `privacy-report.sh` ("Sicherheitsbefund unter der
Strenge, nur gezählt"). To change it: `GUARD_SAFETY_LEVEL` in `env/setup.env`, then `setup.sh`.
`GUARD_BLOCK_CATEGORIES` and `GUARD_LOG_CATEGORIES` override the level for single categories (expert setting).

**Mode `inform`** – the users learn about findings, the request goes unchanged to the agent model (ℹ️ notices),
nothing is answered locally; what the strictness refuses is refused as in `enforce`. Personal data leaves the house as without the
guard – `inform` raises awareness, it does not protect. Works the same in test mode.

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
  "refused_severe": "⛔ **Refused:** This request is not allowed in KIRA ({categories}). Questions: IT service desk.",
  "categories": { "violent": "depiction of violence" }
}
```

Placeholders: `{finding}` (what was found, as a sentence start), `{data}` (personal data, e.g. "a name and an
address"), `{categories}` (safety categories), `{what}` (image generation or speech). Keep the icon at the start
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
| every request gets "… The privacy and safety check was not possible just now …" (German: "… Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich …") | a checker is down or slower than `GUARD_TIMEOUT` – `docker logs bifrost 2>&1 \| grep 'checker failed'` |
| local answers fail with tools | `--enable-auto-tool-choice` and the right `--tool-call-parser` on the answer server |
| search in uploaded files finds nothing after switching | documents were embedded with the other model – upload them again |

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
- If the GPU servers are off, `enforce` answers every LibreChat request with "The local model is currently unavailable …"
  (fail-closed); `inform` sends them unchecked to the cloud with ℹ️ **Note**.
