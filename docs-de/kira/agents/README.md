# Agenten festlegen

Zwei gleichnamige Dateien je Agent: `NN-name.env` (Einstellungen) und `NN-name.md` (Anweisung/System-Prompt). Die Nummer
am Anfang legt die Reihenfolge in der Auswahl fest. Neuer Agent: ein Paar kopieren, anpassen, danach
`bash /opt/kira/setup.sh` – es erzeugt `config/librechat.yaml` neu und bietet an, LibreChat neu zu starten.

| Feld | Bedeutung |
|---|---|
| `NAME` | technischer Name, nur `a-z`, `0-9`, `-` (eindeutig) |
| `TITLE` | Anzeigename in KIRA |
| `DESCRIPTION` | Untertitel in der Auswahl |
| `TITLE_EN`, `DESCRIPTION_EN` | optional, werden bei `KIRA_LANGUAGE=en` stattdessen genutzt (die Anweisung kommt dann aus `NN-name.en.md`, falls vorhanden) |
| `MODEL` | Bifrost-Modell-ID mit Anbieter, z. B. `anthropic/claude-sonnet-5-5`, `openai/gpt-6.1-sol` – muss für den Schlüssel `vk-librechat` in `/opt/bifrost/config/bifrost.json` erlaubt sein (`setup.sh` prüft das). Claude-Modelle laufen mit Prompt-Caching am Endpunkt „Bifrost“, andere Anbieter an „Bifrost OpenAI“ usw. ohne |
| `ICON` | optional, Bilddatei in `agents/` (`.webp`, `.png`, `.jpg`, `.svg`, max. 256 KB), als Symbol des Agenten angezeigt – die mitgelieferten Symbole sind weiße Zeichen auf einem abgerundeten Quadrat mit Farbverlauf im Stil des KIRA-Logos (`<nn-name>.svg`); `40-images.png` ist dasselbe Symbol als Avatar für den Bild-Agenten In der Admin-Oberfläche lässt sich ein Symbol auch hochladen oder von einem Modell aus dem Titel zeichnen (`scripts/agent-icon.py`, Modell: `ICON_MODEL`) |
| `TEMPERATURE` | optional, 0 bis 1 bei Claude, 0 bis 2 bei OpenAI (niedrig = sachlich, hoch = kreativ); Opus ignoriert sie |
| `DEFAULT` | `true` = vorausgewählt (nur ein Agent) |
| `WEB_SEARCH` | `true` = darf im Internet suchen (SearXNG + Firecrawl) |
| `FILE_SEARCH` | `true` = darf hochgeladene Dokumente durchsuchen (RAG) |
| `INTRANET` | `true` = durchsucht das Intranet über Onyx (nur wenn Onyx aktiv ist; mit der Dokumentensuche `DOCS_ENABLED` durch `DOCS` ersetzt) |
| `DOCS` | `true` = durchsucht seinen eigenen Ordner `<NAME>` auf dem NAS, Quellen als Links zum Original (Kapitel „Dokumente je Agent“, nur mit `DOCS_ENABLED=true`) |
| `DOCS_READ` | `true` = zusätzlich zur Suche darf der Agent ein gefundenes Dokument am Stück lesen (Werkzeug `dokument_lesen`, etwa 40.000 Zeichen je Aufruf) – für Zusammenfassungen und lange Abschnitte. Dabei geht deutlich mehr Text an das Modell: höhere Kosten, bei einem Cloud-Modell mehr Inhalt an den Anbieter. Braucht `DOCS=true`; Vorgabe `false` |
| `DOCS_UNCHECKED` | `true` (Vorgabe) = der Privacy Guard prüft nicht, was der Agent in seinem eigenen Ordner findet (`dokumente_suchen`, `dokument_lesen`): kein Hinweis, keine lokale Antwort, auch nicht, wenn das Modell daraus zitiert – die Dokumente wurden bewusst dort abgelegt. Was Nutzer schreiben oder hochladen, wird geprüft wie immer. `false` = die Fundstellen werden geprüft wie jedes andere Werkzeugergebnis (der Agent hat dann die Werkzeuge `dokumente_suchen_geprueft` / `dokument_lesen_geprueft`); für Ordner mit Personendaten und ein Cloud-Modell – oder `CONFIDENTIAL=true` nutzen |
| `TEMPLATES` | `true` = schreibt Briefe und Dokumente aus den Vorlagen in `<NAME>/_vorlagen` (braucht `CODE=true`) |
| `CONFIDENTIAL` | `true` = Antworten, Titel und Bildtranskription nur mit dem lokalen Modell des Privacy Guard (`setup.sh` bricht ohne `PRIVACY_GUARD=true` ab) |
| `GUARD_EXEMPT` | `true` = für die Mitglieder der Keycloak-Gruppe `GUARD_EXEMPT_GROUP` (`groups.env`) prüft der Privacy Guard die Chats des Agenten **nicht** (eigener Virtual Key `vk-librechat-exempt` mit eigenem Budget); für alle anderen wird der Agent geprüft wie jeder andere. Braucht `AGENT_GROUPS=true` (ohne das bleibt der Agent ausgeblendet) und steht in den Gruppen, die ihn sehen sollen – Kapitel „Privacy Guard“, Abschnitt „Agenten ohne Datenschutzprüfung“. Ohne Privacy Guard ohne Wirkung; nicht zusammen mit `CONFIDENTIAL` oder `IMAGES`. Mitgeliefert: `95-security` |
| `IMAGES` | `true` = Bild-Agent; braucht die `AGENT_ID` eines in der Weboberfläche angelegten Agenten (Kapitel „Überblick“) |
| `CODE` | `true` = darf Code in der Sandbox ausführen: Auswertungen, Diagramme und Dokumente (Word, Excel, PowerPoint, PDF, CSV), die im Chat mit Vorschau und Download erscheinen (nur mit `CODE_INTERPRETER=true`) |
| `AGENT_ID` | nur Bild-Agenten: ID aus LibreChat (`agent_…`) |
| `ENABLED` | `false` = ausgeblendet, ohne die Dateien zu löschen |

Welche Gruppe welche Agenten sieht: `groups.env` (nur mit `AGENT_GROUPS=true`, Kapitel „Überblick“).

Werte mit Leerzeichen in Anführungszeichen setzen. Der Text der `.md`-Datei wird unverändert als Anweisung genutzt.
Titel, Beschreibungen und Anweisungen sind deutsch – sie sehen die Nutzer. Mit `KIRA_LANGUAGE=en` ersetzen `TITLE_EN`,
`DESCRIPTION_EN` und `NN-name.en.md` sie, wo vorhanden (für die Standard-Agenten mitgeliefert); ein Agent ohne sie
bleibt deutsch.
