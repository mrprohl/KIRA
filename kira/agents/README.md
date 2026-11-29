# Agents

Two files with the same name per agent: `NN-name.env` (settings) and `NN-name.md` (instruction/system prompt).
The number at the beginning sets the order in the selection. New agent: copy a pair, adapt it, then run
`bash /opt/kira/setup.sh` – it regenerates `config/librechat.yaml` and offers to restart LibreChat.

| Field | Meaning |
|---|---|
| `NAME` | technical name, only `a-z`, `0-9`, `-` (unique) |
| `TITLE` | display name in KIRA |
| `DESCRIPTION` | subtitle in the selection |
| `TITLE_EN`, `DESCRIPTION_EN` | optional, used instead with `KIRA_LANGUAGE=en` (the instruction then comes from `NN-name.en.md`, if present) |
| `MODEL` | Bifrost model ID with provider, e.g. `anthropic/claude-sonnet-5-5`, `openai/gpt-6.1-sol` – must be allowed for the key `vk-librechat` in `/opt/bifrost/config/bifrost.json` (`setup.sh` checks it). Claude models run with prompt caching on the endpoint "Bifrost", other providers on "Bifrost OpenAI" etc. without it |
| `ICON` | optional, image file in `agents/` (`.webp`, `.png`, `.jpg`, `.svg`, max. 256 KB) shown as the agent's icon – the supplied icons are white symbols on a rounded square with a colour gradient, in the style of the KIRA logo (`<nn-name>.svg`); `40-images.png` is the same icon as avatar for the image agent In the admin interface an icon can also be uploaded or drawn from the title by a model (`scripts/agent-icon.py`, model: `ICON_MODEL`) |
| `TEMPERATURE` | optional, 0 to 1 for Claude, 0 to 2 for OpenAI (low = factual, high = creative); Opus ignores it |
| `DEFAULT` | `true` = preselected (only one agent) |
| `WEB_SEARCH` | `true` = may search the internet (SearXNG + Firecrawl) |
| `FILE_SEARCH` | `true` = may search uploaded documents (RAG) |
| `INTRANET` | `true` = searches the intranet via Onyx (only if Onyx is active; with the document search `DOCS_ENABLED` replaced by `DOCS`) |
| `DOCS` | `true` = searches its own folder `<NAME>` on the NAS, sources as links to the original ([docs/README.md](../../docs/README.md), only with `DOCS_ENABLED=true`) |
| `DOCS_READ` | `true` = besides searching, the agent may read a document it found in one piece (tool `dokument_lesen`, about 40,000 characters per call) – for summaries and long sections. Much more text goes to the model: higher costs, with a cloud model more content at the provider. Needs `DOCS=true`; default `false` |
| `DOCS_UNCHECKED` | `true` (default) = the privacy guard does not check what the agent finds in its own folder (`dokumente_suchen`, `dokument_lesen`): no notice, no local answer, also not when the model quotes from it – the documents were put there on purpose. What users write or upload is checked as always. `false` = the hits are checked like every other tool result (the agent then has the tools `dokumente_suchen_geprueft` / `dokument_lesen_geprueft`); for folders with personal data and a cloud model – or use `CONFIDENTIAL=true` |
| `TEMPLATES` | `true` = writes letters and documents from the templates in `<NAME>/_vorlagen` (needs `CODE=true`) |
| `CONFIDENTIAL` | `true` = answers, titles and image transcription only with the local model of the privacy guard (`setup.sh` stops without `PRIVACY_GUARD=true`) |
| `GUARD_EXEMPT` | `true` = for the members of the Keycloak group `GUARD_EXEMPT_GROUP` (`groups.env`) the agent's chats are **not** checked by the privacy guard (own virtual key `vk-librechat-exempt` with its own budget); for everyone else the agent is checked like any other. Needs `AGENT_GROUPS=true` (without it the agent stays hidden) and is listed in the groups that are to see it – PRIVACY-GUARD.md, section "Agents without the privacy check". Without the privacy guard no effect; not together with `CONFIDENTIAL` or `IMAGES`. Shipped: `95-security` |
| `IMAGES` | `true` = image agent; needs the `AGENT_ID` of an agent created in the web interface (README) |
| `CODE` | `true` = may run code in the sandbox: analyses, charts and documents (Word, Excel, PowerPoint, PDF, CSV) that appear in the chat with preview and download (only with `CODE_INTERPRETER=true`) |
| `AGENT_ID` | image agents only: ID from LibreChat (`agent_…`) |
| `ENABLED` | `false` = hidden without deleting the files |

Which group sees which agents: `groups.env` (only with `AGENT_GROUPS=true`, README).

Put values containing spaces in quotes. The text of the `.md` file is used unchanged as the instruction.
Titles, descriptions and instructions are German – they are what the users see. With `KIRA_LANGUAGE=en`, `TITLE_EN`,
`DESCRIPTION_EN` and `NN-name.en.md` replace them where present (supplied for the standard agents); an agent without
them stays German.
