# Third-party software

KIRA itself (this repository) is licensed under the [MIT licence](LICENSE). It contains no third-party code except
the nginx templates in [`onyx/nginx/`](onyx/nginx/) – unchanged copies from Onyx under Onyx's MIT licence
([`onyx/nginx/LICENSE`](onyx/nginx/LICENSE)).

Everything else is **not part of this repository**: `setup.sh` pulls the components as unchanged Docker images from
their official sources, builds them on the server from their sources (Bifrost with the privacy-guard plugin, the code
interpreter, the document services) or installs them as Python packages. Their own licences apply to them and to
whoever runs them. Overview – check the licence of the version you use (`env/versions.env`) yourself; this list is no
legal advice:

| Component | Used as | Licence |
|---|---|---|
| [LibreChat](https://github.com/danny-avila/LibreChat), RAG API | image | MIT |
| [Bifrost](https://github.com/maximhq/bifrost) | image; with the privacy guard built on the server together with the plugin | Apache 2.0 |
| [Onyx](https://github.com/onyx-dot-app/onyx) (Community Edition) | images | MIT, except the `ee` directories (Onyx Enterprise License) |
| [ClickHouse code interpreter](https://github.com/ClickHouse/code-interpreter) | cloned and built on the server | Apache 2.0 |
| [SearXNG](https://github.com/searxng/searxng) | image | AGPL-3.0 |
| [Firecrawl](https://github.com/firecrawl/firecrawl) and its Playwright service | images | AGPL-3.0 |
| MinIO (build by Chainguard, code interpreter) | image | AGPL-3.0 |
| [Caddy](https://github.com/caddyserver/caddy) | image | Apache 2.0 |
| [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy) | image | MIT |
| nginx | image | BSD-2-Clause |
| PostgreSQL, pgvector | images | PostgreSQL Licence |
| OpenSearch | image | Apache 2.0 |
| Meilisearch | image | MIT |
| RabbitMQ | image | MPL 2.0 |
| MongoDB | image | SSPL (source-available) |
| Redis 7.4 | image | RSALv2 / SSPL (source-available) |
| vLLM | image on the GPU servers | Apache 2.0 |
| Models on the GPU servers (e.g. Qwen) | downloaded by vLLM | the licence of each model (e.g. Apache 2.0 or Qwen Community License) – read it before use |
| Python packages of the document services ([`docs/app/requirements.txt`](docs/app/requirements.txt)) | installed when the image is built | MIT, BSD, Apache 2.0, PSF, HPND |

**AGPL-3.0 (SearXNG, Firecrawl, MinIO):** KIRA uses them unchanged as separate services that users do not reach
directly. Whoever **modifies** them and makes them available over a network has to offer the source code of the
modified version (§ 13 AGPL).

**SSPL / RSALv2 (MongoDB, Redis):** using them internally, as KIRA does, is allowed; offering them themselves as a
service to third parties is restricted.

**Word mark in `kira/branding/logo.svg`:** the letters are outlines of the typeface Inter (SIL Open Font License 1.1); the font
itself is not part of the package.
