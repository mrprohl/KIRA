<img src="kira/agents/10-kira.svg" alt="KIRA logo: a white speech bubble with a spark on an indigo tile" width="96">

# KIRAhub

Personal AI assistant on its own server: [LibreChat](https://www.librechat.ai) as the chat interface, fixed agents per
Keycloak group, [Bifrost](https://docs.getbifrost.ai) as the LLM gateway (Anthropic, OpenAI, Azure OpenAI) with budgets, web search
with SearXNG and Firecrawl, optional intranet search with Onyx, documents per agent from a NAS and a code interpreter in
a KVM sandbox – everything behind Caddy (optionally behind an upstream proxy such as nginx), login via Keycloak SSO.
Optionally a privacy guard checks every request with own LLMs before it leaves the house.

## Features

- **Chat with fixed agents** (KIRA, code, intranet, images, writing, minutes, optionally security) – which agents a user sees comes from
  the Keycloak groups; own agents with the models of the user's model groups
- **LLM gateway** Bifrost: one virtual key per application, budgets per time window, cost logs, fallbacks
- **Web search** without a search API (SearXNG, Firecrawl), **search in uploaded files** (RAG, no Onyx needed), **intranet search** (Onyx, optional) – the search in the agents' own NAS folders is the separate module below
- **Documents per agent** (optional, [details](docs/README.md)): each agent searches its own folder on the NAS (also
  scans and handwriting – image model in the cloud or local on vLLM), cites sources with a link to the original (login and rights check) and writes letters from
  its own templates
- **Code interpreter and documents** (optional, needs KVM on the server): Python in a sandbox for analyses and
  charts; Word, Excel, PowerPoint and PDF files appear directly in the chat with preview and download
- **Images and speech** (optional), own logo, favicon and agent icons
- **Privacy guard** (optional, [details](kira/PRIVACY-GUARD.md)): personal or secret data and sensitive safety findings
  are answered by a local model on own vLLM servers, harmful requests are refused (both on a strictness scale of 1–10), only clean requests go to the agent's model;
  modes observe / inform / enforce, and a test mode with cloud models before the GPU servers exist
- **Security:** only Caddy is published, egress firewall (no LAN access for the containers), secrets generated on the
  server – [security review](kira/SECURITY.md)
- **Admin interface** (optional, [details](admin/README.md)): system state, costs, usage and findings of the privacy guard on
  an own domain behind the Keycloak login; names and chat content only after an unlock with a reason, every access in an audit log
- **Operation:** one `setup.sh` for everything, self-test, monitoring (Uptime Kuma optional, otherwise Slack), backups, Slack reports

## Structure

The folders are extracted to `/opt` on the server, one Docker Compose stack each:

| Folder | Content |
|---|---|
| [`kira/`](kira/) | LibreChat, `setup.sh` (sets up all stacks), scripts, agents, branding (logo, favicon), documentation |
| [`caddy/`](caddy/) | reverse proxy with Let's Encrypt, or behind an upstream proxy that holds the certificates |
| [`bifrost/`](bifrost/) | LLM gateway with virtual keys and budgets; `plugins/privacy-guard/` for the optional privacy guard |
| [`websearch/`](websearch/) | SearXNG and Firecrawl |
| [`onyx/`](onyx/) | optional intranet search (SharePoint and more) |
| [`codeinterpreter/`](codeinterpreter/) | optional code interpreter (KVM sandbox, built from source by `setup.sh`) |
| [`docs/`](docs/) | optional documents per agent: NAS sync to Onyx, search per agent, templates, downloads behind login |
| [`site/`](site/) | optional product page: static, German and English, "Log in" leads to KIRA |
| [`admin/`](admin/) | optional admin interface: system state, costs, usage, findings of the privacy guard, chats behind an unlock, audit log |
| [`vllm/`](vllm/) | templates for the GPU servers of the optional privacy guard (not for the KIRA server) |
| [`tests/`](tests/) | tests of the setup and the own code, run by the CI (`.github/workflows/ci.yml`) – not needed on the server |
| [`docs-de/`](docs-de/) | German translation of the documentation and `build-pdf.py` (one PDF) – not needed on the server |

## Documentation

- [kira/README.md](kira/README.md) – overview, system requirements per module, settings, agents, groups, troubleshooting
- [kira/INSTALL.md](kira/INSTALL.md) – installation step by step
- [kira/NETWORK.md](kira/NETWORK.md) – networks and containers
- [kira/SECURITY.md](kira/SECURITY.md) – security review
- [kira/PRIVACY-GUARD.md](kira/PRIVACY-GUARD.md) – optional privacy guard with own LLMs (vLLM)
- [vllm/README.md](vllm/README.md) – setting up the vLLM servers for it
- [codeinterpreter/README.md](codeinterpreter/README.md) – code interpreter and documents in the chat
- [docs/README.md](docs/README.md) – documents per agent (NAS folders, templates, downloads, Keycloak client `kira-docs`)
- [site/README.md](site/README.md) – product page (static, own domain) and how to check the login from the outside
- [admin/README.md](admin/README.md) – admin interface (system state, costs, usage, findings, chats with unlock, audit log)
- [kira/agents/README.md](kira/agents/README.md) – defining agents
- [kira/UPDATING.md](kira/UPDATING.md) – updates: checklist per component (LibreChat, Bifrost, Onyx, code interpreter),
  new AI models (`kira/models.env`)
- [tests/README.md](tests/README.md) – tests and CI
- [docs-de/](docs-de/) – the documentation in German (`python3 docs-de/build-pdf.py` makes one PDF of it)

## Quick start

```bash
unzip kira-stack.zip -d /opt        # or: git clone … and copy the folders to /opt
bash /opt/kira/setup.sh             # asks for everything, generates secrets and configuration
bash /opt/kira/scripts/self-test.sh
```

## Not in this repository

Secrets and everything generated on the server stay out (see [.gitignore](.gitignore)): every `env/` folder,
`kira/config/`, `kira/agents/groups.env`, `bifrost/config/bifrost.json`, the Caddy site files and backups.
`setup.sh` creates them on the server.

## License

[MIT](LICENSE). The configuration templates are examples – domains and IP addresses are placeholders
(`example.com`, `203.0.113.x`, `<KIRA-IP>`, `<KEYCLOAK-IP>`, `<PROXY-IP>`). The components KIRA sets up (LibreChat,
Bifrost, Onyx, SearXNG, Firecrawl …) are not part of this repository and have licences of their own – overview in
[THIRD-PARTY.md](THIRD-PARTY.md).
