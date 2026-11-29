# Code-Interpreter (Stack `/opt/codeinterpreter`, optional)

Mit dem Code-Interpreter schreibt KIRA kleine Python-Programme und führt sie in einer Sandbox aus: Berechnungen,
Auswertungen hochgeladener Dateien, Diagramme – und Dokumente. Word-, Excel-, PowerPoint-, PDF- oder CSV-Dateien, die das
Programm unter `/mnt/data` speichert, erscheinen **direkt im Chat**: Word, Excel und PowerPoint mit Vorschau im
Seitenbereich, jede Datei mit Download-Schaltfläche. Sie werden in LibreChat wie Uploads gespeichert.

Die Software ist das Open-Source-Projekt ClickHouse/code-interpreter (https://github.com/ClickHouse/code-interpreter,
Apache 2.0). Es gibt keine öffentlichen Images: `setup.sh` klont das festgelegte Release nach `src/` und baut es. Dieser
Ordner ergänzt nur die Einstellungen von KIRA.

```
LibreChat ── Netzwerk kira-code ──► codeapi :3112 ─► Worker ─► Sandbox: eine kleine VM je Lauf (eigener Kernel, kein Netz)
  signiertes Token je Lauf                          │             └► Egress-Gateway ─► Dateiserver ─► MinIO
  (Ed25519, 5 Minuten gültig)                       └► Redis           (alles in codeinterpreter_backend, intern)
```

## Voraussetzungen

- **Hardware-Virtualisierung auf dem KIRA-Server:** `/dev/kvm` muss existieren – prüfen mit `ls -l /dev/kvm` und
  `grep -c -E 'vmx|svm' /proc/cpuinfo` (> 0). Bare Metal oder eine VM mit verschachtelter Virtualisierung (CPU-Typ
  `host`). Ein LXC-Container funktioniert nicht.
- Docker Compose ≥ 2.24, `git`; etwa 2 GB RAM je parallelem Lauf (`CODE_PARALLEL`, Standard 4) plus etwa 2 GB für die
  Dienste, etwa 30 GB Festplatte für die Images.
- Für den Build: Internet (GitHub, Docker Hub, Paketspiegel). Im Betrieb braucht der Stack kein Internet.

## Einschalten

```bash
nano /opt/kira/env/setup.env          # CODE_INTERPRETER="true" (oder die Frage in setup.sh beantworten)
bash /opt/kira/setup.sh               # mit „ja“ starten – der erste Build dauert 30 Minuten oder länger
bash /opt/kira/scripts/self-test.sh   # Abschnitt „Code-Interpreter“: Container, API, ein Python-Lauf, der eine .docx schreibt
```

`setup.sh` dann

1. klont `CODEAPI_VERSION` (`env/versions.env`, Standard v1.10.13) nach `src/` und prüft dessen Commit
   (`CODEAPI_COMMIT`),
2. erzeugt die Geheimnisse in `env/codeapi.env` (600) und legt dort den öffentlichen Schlüssel von LibreChat ab,
3. setzt die Code-Interpreter-Variablen in `/opt/kira/env/librechat.env` (privater Schlüssel, `http://codeapi:3112/v1`),
4. schaltet die Codeausführung für die Agenten mit `CODE=true` ein (KIRA, Code, Textwerkstatt, Protokoll),
5. baut die Images (nur bei geänderter Version) und startet den Stack vor LibreChat,
6. setzt die Ablaufzeit seines Speichers: Dateien dort werden nach 2 Tagen gelöscht (sie werden nur 24 Stunden genutzt).

In KIRA: „Erstelle eine Word-Datei mit einer Einladung zum Sommerfest“ → die `.docx` erscheint im Chat.

Briefe und Dokumente aus den eigenen Vorlagen der Organisation (Agenten mit `TEMPLATES=true`) laufen ebenfalls hier: Der
Vorlagen-Skill `vorlagen-<agent>` bringt die Dateien in die Sandbox (`/mnt/data/skills/…`) – Kapitel „Dokumente je
Agent“.

## Was `compose.kira.yml` ändert

| Projekt-Standard (Entwicklermodus) | Für KIRA |
|---|---|
| `LOCAL_MODE=true` – keine Anmeldung | nur von KIRA signierte Tokens (`librechat-jwt`, EdDSA, max. 5 Minuten) |
| Passwörter `localdev`, `minioadmin`, Beispielschlüssel | eigene Geheimnisse, erzeugt in `env/codeapi.env` |
| API, Redis, MinIO, Dateiserver, Sandbox, Egress-Gateway auf dem Host veröffentlicht | keine veröffentlichten Ports; LibreChat erreicht nur die API über `kira-code` |
| Standardnetzwerk mit Internet | `codeinterpreter_backend` intern: kein Internet, kein LAN |
| Remote-Bridge (externe Sandbox-VMs) aktiviert | aus |
| 8 parallele Läufe | `CODE_PARALLEL` (Standard 4) |
| Containernamen `api`, `redis`, `minio` … | `codeapi`, `codeapi-redis`, `codeapi-minio` …; Neustart nach Reboot, Log-Rotation |
| MinIO-Image `quay.io/minio/minio` (braucht seit 09/2026 eine Anmeldung) | `cgr.dev/chainguard/minio:latest` (kostenlos, aus den Quellen gebaut), als root ohne Capabilities; eigenes Image über `MINIO_IMAGE` |
| Standard-Capabilities, keine Limits | `no-new-privileges`, `cap_drop: ALL` und Speicherlimits für die Dienste; der Sandbox-Runner behält seine Einstellungen, mit einem Speicherlimit für alle VMs (`CODE_SANDBOX_MEM` = 2 GB × `CODE_PARALLEL` + 1 GB) |

Die Härtung des Projekts bleibt an: KVM-microVM mit NsJail darin, seccomp, Egress-Gateway, signierte
Ausführungsmanifeste.

## Betrieb

| Was | Wie |
|---|---|
| Status | `bash /opt/codeinterpreter/codeapi.sh ps` |
| Protokolle | `bash /opt/codeinterpreter/codeapi.sh logs --tail 100 api` (auch `service-worker`, `sandbox-runner`, `file_server`) |
| Neustart | `bash /opt/codeinterpreter/codeapi.sh restart` |
| Update | in `/opt/codeinterpreter/env/versions.env` `CODEAPI_VERSION=v1.x.y` **und** dessen Commit `CODEAPI_COMMIT` (`git ls-remote https://github.com/ClickHouse/code-interpreter 'refs/tags/v1.x.y^{}'`), danach `bash /opt/kira/setup.sh` (baut neu) |
| Parallele Läufe | `CODE_PARALLEL` in `/opt/kira/env/setup.env`, danach `setup.sh` |
| Abschalten | `CODE_INTERPRETER=false` in `/opt/kira/env/setup.env`, `bash /opt/kira/setup.sh`, danach `bash /opt/codeinterpreter/codeapi.sh down` |
| Sicherung | `scripts/backup.sh` sichert `env/` und die Einstellungen; `src/`, Images und temporäre Dateien werden neu gebaut |

## Sicherheit

- Die Sandbox führt Code aus, den ein Sprachmodell geschrieben hat. Jeder Lauf bekommt eine eigene kleine VM (eigener
  Kernel) ohne Netzwerk; sie spricht nur mit dem Egress-Gateway, das nur Dateien und Werkzeugaufrufe durchlässt.
- Der private Schlüssel bleibt in `/opt/kira/env/librechat.env`; der Code-Interpreter kennt nur den öffentlichen.
- Keine Ports, nur internes Netzwerk; die LAN-Sperre hält ihn auch von den Diensten des Hosts fern (SSH …).
- Nur der festgelegte Commit wird gebaut – die Quellen laufen beim Build und in den Containern als root.
- Nie ohne KVM betreiben (`KVM_ENABLED=false` teilt den Host-Kernel – nur für die Entwicklung).
- Ein Ausbruch aus der Sandbox landete auf dem KIRA-Server: den Host aktuell halten und `CODEAPI_VERSION` bei
  Sicherheits-Releases anheben.
