# KIRAhub

Persönliche KI-Assistentin auf eigenem Server: [LibreChat](https://www.librechat.ai) als Chat-Oberfläche, feste Agenten
je Keycloak-Gruppe, [Bifrost](https://docs.getbifrost.ai) als LLM-Gateway (Anthropic, OpenAI, Azure OpenAI) mit Budgets,
Websuche mit SearXNG und Firecrawl, optional Intranet-Suche mit Onyx, Dokumente je Agent von einem NAS und ein
Code-Interpreter in einer KVM-Sandbox – alles hinter Caddy (optional hinter einem vorgeschalteten Proxy wie nginx),
Anmeldung über Keycloak-SSO. Optional prüft ein Privacy Guard jede Anfrage mit eigenen LLMs, bevor sie das Haus verlässt.

## Funktionen

- **Chat mit festen Agenten** (KIRA, Code, Intranet, Bilder, Textwerkstatt, Protokoll, optional Security) – welche Agenten jemand sieht,
  ergibt sich aus den Keycloak-Gruppen; eigene Agenten mit den Modellen der Modellgruppen des Nutzers
- **LLM-Gateway** Bifrost: ein Virtual Key je Anwendung, Budgets je Zeitfenster, Kostenprotokolle, Fallbacks
- **Websuche** ohne Such-API (SearXNG, Firecrawl), **Suche in hochgeladenen Dateien** (RAG, ohne Onyx), **Intranet-Suche** (Onyx, optional) – die Suche in den NAS-Ordnern der Agenten ist das eigene Modul darunter
- **Dokumente je Agent** (optional, [Details](docs/README.md)): Jeder Agent durchsucht seinen eigenen Ordner auf dem NAS
  (auch Scans und Handschrift – Bildmodell in der Cloud oder lokal auf vLLM), nennt Quellen mit Link auf das Original
  (Anmeldung und Rechteprüfung) und schreibt Briefe nach eigenen Vorlagen
- **Code-Interpreter und Dokumente** (optional, braucht KVM auf dem Server): Python in einer Sandbox für Auswertungen und
  Diagramme; Word-, Excel-, PowerPoint- und PDF-Dateien erscheinen direkt im Chat mit Vorschau und Download
- **Bilder und Sprache** (optional), eigenes Logo, Favicon und Agenten-Symbole
- **Privacy Guard** (optional, [Details](kira/PRIVACY-GUARD.md)): Personenbezogene oder geheime Daten und heikle
  Sicherheitsbefunde beantwortet ein lokales Modell auf eigenen vLLM-Servern, schädliche Anfragen werden abgelehnt (beides mit einer Strenge von 1–10), nur unauffällige
  Anfragen gehen an das Modell des Agenten; Modi observe / inform / enforce und ein Testbetrieb mit Cloud-Modellen, bevor
  es die GPU-Server gibt
- **Sicherheit:** nur Caddy ist veröffentlicht, Egress-Firewall (kein LAN-Zugriff für die Container), Geheimnisse werden
  auf dem Server erzeugt – [Sicherheitsprüfung](kira/SECURITY.md)
- **Admin-Oberfläche** (optional, [Details](admin/README.md)): Systemzustand, Kosten, Nutzung und Befunde des Privacy Guards auf
  eigener Domain hinter der Keycloak-Anmeldung; Namen und Chat-Inhalte nur nach Freischaltung mit Begründung, jeder Zugriff im Protokoll
- **Betrieb:** ein `setup.sh` für alles, Self-Test, Monitoring (Uptime Kuma optional, sonst Slack), Backups, Slack-Berichte

## Aufbau

Die Ordner werden auf dem Server nach `/opt` entpackt, jeder ist ein eigener Docker-Compose-Stack:

| Ordner | Inhalt |
|---|---|
| `kira/` | LibreChat, `setup.sh` (richtet alle Stacks ein), Skripte, Agenten, Branding (Logo, Favicon), Dokumentation |
| `caddy/` | Reverse Proxy mit Let's Encrypt, oder hinter einem vorgeschalteten Proxy, der die Zertifikate hält |
| `bifrost/` | LLM-Gateway mit Virtual Keys und Budgets; `plugins/privacy-guard/` für den optionalen Privacy Guard |
| `websearch/` | SearXNG und Firecrawl |
| `onyx/` | optionale Intranet-Suche (SharePoint und mehr) |
| `codeinterpreter/` | optionaler Code-Interpreter (KVM-Sandbox, von `setup.sh` aus dem Quellcode gebaut) |
| `docs/` | optionale Dokumente je Agent: NAS-Sync zu Onyx, Suche je Agent, Vorlagen, Downloads hinter der Anmeldung |
| `site/` | optionale Produktseite: statisch, Deutsch und Englisch, „Anmelden“ führt zu KIRA |
| `admin/` | optionale Admin-Oberfläche: Systemzustand, Kosten, Nutzung, Befunde des Privacy Guards, Chats hinter einer Freischaltung, Protokoll |
| `vllm/` | Vorlagen für die GPU-Server des optionalen Privacy Guards (nicht für den KIRA-Server) |
| `tests/` | Tests des Setups und des eigenen Codes, laufen in der CI (`.github/workflows/ci.yml`) – auf dem Server nicht nötig |
| `docs-de/` | diese deutsche Fassung der Dokumentation und `build-pdf.py` (dieses PDF) – auf dem Server nicht nötig |

## Dokumentation

Dieses PDF enthält alle Anleitungen:

- [Überblick, Systemvoraussetzungen je Modul, Einstellungen, Agenten, Gruppen, Fehlersuche](kira/README.md)
- [Installation Schritt für Schritt](kira/INSTALL.md)
- [Netzwerke und Container](kira/NETWORK.md)
- [Sicherheitsprüfung](kira/SECURITY.md)
- [Optionaler Privacy Guard mit eigenen LLMs (vLLM)](kira/PRIVACY-GUARD.md)
- [Einrichtung der vLLM-Server dafür](vllm/README.md)
- [Code-Interpreter und Dokumente im Chat](codeinterpreter/README.md)
- [Dokumente je Agent (NAS-Ordner, Vorlagen, Downloads, Keycloak-Client `kira-docs`)](docs/README.md)
- [Produktseite (statisch, eigene Domain) und Prüfung der Anmeldung von außen](site/README.md)
- [Admin-Oberfläche (Systemzustand, Kosten, Nutzung, Befunde, Chats mit Freischaltung, Protokoll)](admin/README.md)
- [Agenten festlegen](kira/agents/README.md)
- [Aktualisieren: Prüfliste je Komponente und neue KI-Modelle](kira/UPDATING.md)

## Schnellstart

```bash
unzip kira-stack.zip -d /opt        # oder: git clone … und die Ordner nach /opt kopieren
bash /opt/kira/setup.sh             # fragt alles ab, erzeugt Geheimnisse und Konfiguration
bash /opt/kira/scripts/self-test.sh
```

## Nicht im Repository

Geheimnisse und alles, was auf dem Server erzeugt wird, bleiben draußen (siehe `.gitignore`): jeder Ordner `env/`,
`kira/config/`, `kira/agents/groups.env`, `bifrost/config/bifrost.json`, die Caddy-Site-Dateien und Backups.
`setup.sh` legt sie auf dem Server an.

## Lizenz

MIT. Die Konfigurationsvorlagen sind Beispiele – Domains und IP-Adressen sind Platzhalter (`example.com`,
`203.0.113.x`, `<KIRA-IP>`, `<KEYCLOAK-IP>`, `<PROXY-IP>`). Einzige Fremdbestandteile im Repository sind die
nginx-Vorlagen in `onyx/nginx/` – unveränderte Kopien aus Onyx unter dessen MIT-Lizenz (`onyx/nginx/LICENSE`).

Die Komponenten, die KIRA einrichtet, gehören nicht zum Repository und haben eigene Lizenzen (Übersicht in
`THIRD-PARTY.md`): MIT (LibreChat, Onyx Community Edition ohne die `ee`-Verzeichnisse, oauth2-proxy, Meilisearch),
Apache 2.0 (Bifrost, Code-Interpreter, Caddy, OpenSearch, vLLM), AGPL-3.0 (SearXNG, Firecrawl, MinIO), SSPL bzw.
RSALv2 (MongoDB, Redis 7.4), dazu die Lizenzen der Modelle auf den GPU-Servern. KIRA nutzt sie unverändert als
getrennte Dienste. Wer AGPL-Komponenten verändert und über ein Netzwerk bereitstellt, muss den Quellcode der
veränderten Fassung anbieten. Diese Übersicht ist keine Rechtsauskunft – die Lizenz der eingesetzten Version selbst
prüfen.
