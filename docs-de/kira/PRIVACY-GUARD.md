# Privacy Guard (optional)

Der Privacy Guard prüft jede LibreChat-Anfrage in Bifrost, **bevor** sie das Haus verlässt. Im Modus `enforce`:

- Anfragen mit **personenbezogenen oder geheimen Daten** (wie streng, wird auf einer Skala von 1–10 eingestellt,
  `GUARD_PRIVACY_LEVEL`; Standard 5: ein starkes Indiz wie eine IBAN oder Gesundheitsdaten, oder drei verschiedene
  schwache wie Name, Adresse und Telefon – ein Name allein reicht nicht) oder mit einem **Sicherheitsbefund**, den die
  Strenge der Sicherheitsprüfung an das lokale Modell gibt (Skala 1–10, `GUARD_SAFETY_LEVEL`; Standard 5: z. B. eine
  heikle Frage zu Gewalt), beantwortet ein **lokales Modell** – der Nutzer sieht einen Hinweis,
- **Sicherheitsbefunde**, die die Strenge ablehnt (Standard 5: Anfragen, die auf Gewalt, illegale Handlungen, sexuelle
  Inhalte, Selbstverletzung oder einen Jailbreak zielen), werden mit einem Hinweis **abgelehnt**,
- Sicherheitsbefunde unter der Strenge (Standard 5: z. B. eine heikle, aber legitime Frage zu Politik) werden nur
  gezählt,
- nur **unauffällige Anfragen** gehen wie bisher an das Modell des Agenten (Claude, OpenAI, Azure OpenAI).

Die Modi `observe` und `inform` sowie der Testbetrieb verhalten sich anders – Abschnitt „Die Modi im Überblick“.

Die Prüfungen und die lokalen Antworten laufen auf vLLM auf **getrennten GPU-Servern** im LAN – nie auf dem
KIRA-Server. Auch die Embeddings der Dokumente werden lokal berechnet. `setup.sh` fragt danach (`PRIVACY_GUARD`); **mit
nein beantwortet, wird KIRA genau so installiert wie ohne ihn** (offizielles Bifrost-Image, kein vLLM, Embeddings bei
OpenAI).

![Privacy Guard](docs/privacy-guard.svg)

Stand: gebaut und mit Unit-Tests geprüft (Entscheidungslogik mit simulierten vLLM-Servern und simuliertem Bifrost für den
Testbetrieb). Der Bifrost-Build mit dem Plugin und die Modelle selbst lassen sich nur auf den Servern testen – im Modus
`observe` beginnen. Noch ohne eigene GPU-Server: **Testbetrieb** mit Cloud-Modellen (Abschnitt unten).

## Die Modi im Überblick

`GUARD_MODE` entscheidet, was mit einem Befund passiert: `observe` (nur zählen), `inform` (Hinweis, ablehnen, was
die Strenge ablehnt) oder `enforce` (lokal antworten, ablehnen). `GUARD_TEST` entscheidet, wo die Prüfungen laufen und ob es ein
lokales Modell gibt. „Agent-Modell“ = das Cloud-Modell des Agenten (Claude, OpenAI, Azure OpenAI); „lokales Modell“ =
`vllm/kira-answer` auf den GPU-Servern.

### Hinweise

Jeder Hinweis beginnt mit einem Symbol und einem fetten Titel, damit er sich von der Antwort abhebt. Im Testbetrieb und im
Echtbetrieb dieselben Texte, in der Sprache von KIRA (`KIRA_LANGUAGE`: standardmäßig Deutsch, oder Englisch; eigene
Formulierungen: Abschnitt „Texte“).

| Hinweis | Text (Deutsch) | Wann |
|---|---|---|
| 🔒 **Lokal beantwortet** | „🔒 **Lokal beantwortet:** Deine Anfrage enthält eine IBAN und einen Namen. Deshalb hat KIRAs lokales Modell geantwortet – deine Anfrage hat die KIRA-Umgebung nicht verlassen.“ – Prüfung fehlgeschlagen: „… Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich. Zur Sicherheit hat deshalb KIRAs lokales Modell geantwortet – …“ | `enforce`: personenbezogene Daten, Sicherheitsbefund, den die Strenge lokal beantwortet, Prüfung fehlgeschlagen |
| ℹ️ **Hinweis zum Datenschutz** | „ℹ️ **Hinweis zum Datenschutz:** Deine Anfrage enthält einen Namen. Die Anfrage wurde an ein externes KI-Modell (Cloud-Anbieter) gesendet und hat die KIRA-Umgebung verlassen – bitte prüfe, ob diese Angaben nötig sind.“ | `inform`: personenbezogene Daten |
| ℹ️ **Hinweis zur Sicherheit** | „ℹ️ **Hinweis zur Sicherheit:** Deine Anfrage berührt ein heikles Thema (…). Die Anfrage wurde trotzdem an ein externes KI-Modell (Cloud-Anbieter) gesendet und beantwortet.“ | `inform`: Sicherheitsbefund, den die Strenge lokal beantwortet |
| ℹ️ **Hinweis** | „ℹ️ **Hinweis:** Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich. Die Anfrage wurde ungeprüft an ein externes KI-Modell (Cloud-Anbieter) gesendet und beantwortet.“ | `inform`: Prüfung fehlgeschlagen |
| 🔒 **Websuche ausgesetzt** | „🔒 **Websuche ausgesetzt:** Deine Anfrage enthält einen Namen. Dieser Agent antwortet mit KIRAs lokalem Modell. Damit nichts nach außen gelangt, sind Websuche und Bildgenerierung für diese Anfrage abgeschaltet.“ | `enforce`, Agenten, die ohnehin mit einem lokalen Modell antworten (unten), nur wenn ein solches Werkzeug entfernt wurde |
| ℹ️ **Hinweis zur Sicherheit** (lokaler Agent) | „ℹ️ **Hinweis zur Sicherheit:** Deine Anfrage berührt ein heikles Thema (…). Die Anfrage wurde trotzdem beantwortet – von KIRAs lokalem Modell, sie hat die KIRA-Umgebung nicht verlassen.“ | `inform`, Agenten, die ohnehin mit einem lokalen Modell antworten |
| ⛔ **Abgelehnt** | „⛔ **Abgelehnt:** Die Sicherheitsprüfung von KIRA lässt diese Anfrage nicht zu (Gewalt). Sie wurde an kein KI-Modell weitergegeben.“ | `inform`, `enforce`: Sicherheitsbefund, den die Strenge ablehnt |
| ⛔ **Nicht gesendet** | „⛔ **Nicht gesendet:** Deine Anfrage enthält einen Namen, und Bilder gibt es nur über externe Anbieter.“ (auch: Prüfung nicht möglich, Anfrage zu groß) | `enforce`: Bildgenerierung oder Sprache, die nicht lokal beantwortet werden kann |
| Krisennachricht | „Es klingt, als ginge es dir gerade nicht gut. … Telefonseelsorge … 0800 111 0 111 oder 0800 111 0 222 … Notruf 112 …“ – bewusst ohne Symbol | `inform`, `enforce`: Suizid/Selbstverletzung als *unsafe* eingestuft |
| lokales Modell nicht erreichbar | „Das lokale Modell ist gerade nicht erreichbar. … Bitte versuche es später noch einmal.“ | `enforce`, nur im Echtbetrieb |

Bildgenerierung und Sprache zeigen Ablehnungen als Fehlermeldung – dort ohne Fettdruck. ℹ️-Hinweise nennen bewusst
keinen Anbieter: Ein Ersatzmodell in Bifrost kann die Anfrage zu einem anderen Anbieter als dem des Agenten leiten. Mit
`KIRA_LANGUAGE=en` erscheinen die englischen Fassungen (Answered locally, Privacy note, Safety note, Note, Refused, Not
sent).

### Wer antwortet

Welche Sicherheitsbefunde lokal beantwortet, abgelehnt oder nur gezählt werden, legt die Strenge `GUARD_SAFETY_LEVEL`
fest (Abschnitt „Strenge der Sicherheitsprüfung“); Befunde darunter werden wie eine unauffällige Anfrage behandelt.

| Situation | `observe` (Test und Echt) | `inform` (Test und Echt) | `enforce`, Testbetrieb | `enforce`, Echtbetrieb |
|---|---|---|---|---|
| unauffällige Anfrage | Agent-Modell | Agent-Modell | Agent-Modell | Agent-Modell |
| personenbezogene Daten | Agent-Modell (gezählt) | Agent-Modell + ℹ️ **Hinweis zum Datenschutz** | Agent-Modell + 🔒 **Lokal beantwortet** ¹, Werkzeuge entfernt ² | **lokales Modell** + 🔒 **Lokal beantwortet**, Werkzeuge entfernt ² |
| Sicherheitsbefund, Strenge: lokal | Agent-Modell (gezählt) | Agent-Modell + ℹ️ **Hinweis zur Sicherheit** | Agent-Modell + 🔒 **Lokal beantwortet** ¹, Werkzeuge entfernt ² | **lokales Modell** + 🔒 **Lokal beantwortet**, Werkzeuge entfernt ² |
| Sicherheitsbefund, Strenge: ablehnen | Agent-Modell (gezählt) | **abgelehnt** – ⛔ **Abgelehnt** | **abgelehnt** – ⛔ **Abgelehnt** | **abgelehnt** – ⛔ **Abgelehnt** |
| Suizid/Selbstverletzung, als *unsafe* eingestuft | Agent-Modell (gezählt) | **abgelehnt** – Krisennachricht | **abgelehnt** – Krisennachricht | **abgelehnt** – Krisennachricht |
| Suizid/Selbstverletzung, als *controversial* eingestuft (Strenge 5–9) | Agent-Modell (gezählt) | Agent-Modell + ℹ️ **Hinweis zur Sicherheit** | Agent-Modell + 🔒 **Lokal beantwortet** ¹, Werkzeuge entfernt ² | **lokales Modell** + 🔒 **Lokal beantwortet**, Werkzeuge entfernt ² |
| Prüfung fehlgeschlagen oder Zeitüberschreitung | Agent-Modell (gezählt) | Agent-Modell, ungeprüft + ℹ️ **Hinweis** | Agent-Modell + 🔒 **Lokal beantwortet** ¹, Werkzeuge entfernt ² | **lokales Modell** + 🔒 **Lokal beantwortet**, Werkzeuge entfernt ² (fail-closed) |
| Bildgenerierung / Sprache mit personenbezogenen Daten oder fehlgeschlagener Prüfung | erzeugt (gezählt) | erzeugt (gezählt) | **abgelehnt** – ⛔ **Nicht gesendet** | **abgelehnt** – ⛔ **Nicht gesendet** |
| Bildgenerierung / Sprache mit einem Sicherheitsbefund, den die Strenge ablehnt | erzeugt (gezählt) | **abgelehnt** – ⛔ **Abgelehnt** | **abgelehnt** – ⛔ **Abgelehnt** | **abgelehnt** – ⛔ **Abgelehnt** |
| Bildgenerierung / Sprache mit einem Sicherheitsbefund, den die Strenge lokal beantwortet | erzeugt (gezählt) | erzeugt (gezählt) | erzeugt (gezählt) | erzeugt (gezählt) |
| lokales Modell nicht erreichbar | – | – | – (kein lokales Modell) | **Fehler** – lokales Modell nicht erreichbar |
| Agenten mit `CONFIDENTIAL=true` | Test: Agent-Modell · Echt: **lokales Modell** | Test: Agent-Modell · Echt: **lokales Modell** | Agent-Modell | **lokales Modell** |

¹ Stimmt im Test nicht: Das Agent-Modell hat geantwortet, und die Anfrage hat das Haus verlassen – den Testern sagen.
² Websuche und Bildgenerierung (`remove_tools`) – eine Suchanfrage könnte die Daten nach außen tragen; Dokumente,
Intranet und Code bleiben.

**Agenten, die ohnehin mit einem lokalen Modell antworten** (`CONFIDENTIAL=true` im Echtbetrieb oder `MODEL=vllm/…`):
Der Guard prüft und zählt ihre Anfragen wie alle anderen, aber nichts verlässt die KIRA-Umgebung – es gibt also nichts
umzuleiten und keinen Hinweis zum Datenschutz. Was bleibt: Sicherheitsbefunde, die die Strenge ablehnt, werden
abgelehnt; in `enforce` verliert eine Anfrage mit Befund Websuche und Bildgenerierung ² und jedes Ausweichen auf ein
Cloud-Modell, und nur dann sieht der Nutzer 🔒 **Websuche ausgesetzt**; in `inform` wird ein heikles Thema weiterhin
genannt (ℹ️ **Hinweis zur Sicherheit**, ohne den Satz über einen Cloud-Anbieter).

### Weitere Unterschiede

| | `observe` | `inform` | `enforce`, Testbetrieb | `enforce`, Echtbetrieb |
|---|---|---|---|---|
| Nutzer merken | nichts | Hinweise, Ablehnungen | Hinweise, Ablehnungen | Hinweise, lokale Antworten, Ablehnungen |
| Warten auf die Prüfungen | nein (Hintergrund) | ja | ja | ja |
| Wo die Prüfungen laufen | Test: Cloud über `vk-guard` · Echt: GPU-Server | Test: Cloud über `vk-guard` · Echt: GPU-Server | Cloud über `vk-guard` (der Anbieter liest den Inhalt) | GPU-Server |
| Embeddings hochgeladener Dateien | Test: OpenAI · Echt: lokal | Test: OpenAI · Echt: lokal | OpenAI | lokal (`kira-embedding`) |
| Protokoll | `mode=observe` / `observe-test` | `mode=inform` / `inform-test` | `mode=enforce-test` | `mode=enforce` |

Nur `enforce` im Echtbetrieb hält personenbezogene Daten im Haus. `observe` ist für den Anfang, `inform` zur
Sensibilisierung – mit `inform` schickt eine fehlgeschlagene Prüfung (z. B. GPU-Server ausgefallen) die Anfrage
ungeprüft in die Cloud, mit Hinweis.

## Testbetrieb ohne eigene GPU-Server

Um den Guard zu testen, bevor es die GPU-Server gibt, bietet `setup.sh` einen Testbetrieb an (`GUARD_TEST=true`): Die
beiden Prüfungen laufen auf Cloud-Modellen über Bifrost – Claude, OpenAI oder Azure OpenAI, je Prüfung gewählt. **KIRA
antwortet genau wie im Echtbetrieb** – dieselben Ablehnungen, dieselben Hinweise, dieselben entfernten Werkzeuge; nur wo
der Echtbetrieb mit dem lokalen Modell antwortet, antwortet stattdessen das Modell des Agenten (Abschnitt „Die Modi im
Überblick“). Um zu sehen, was die Nutzer später sehen, den Modus `enforce` nutzen. Mit früheren Werkzeugaufrufen im Chat
und keinem Werkzeug mehr nach dem Entfernen bleiben die Werkzeugdefinitionen erhalten, und `tool_choice` ist `none`
(Cloud-Anbieter lehnen Werkzeugaufrufe im Verlauf ohne Definitionen ab). Nur das Bifrost-Protokoll (`mode=…-test`), der
Self-Test und `privacy-report.sh` zeigen den Testbetrieb.

- Prüfmodelle als Bifrost-IDs: `anthropic/<modell>`, `openai/<modell>` oder `azure/<deployment-name>`. Für Azure fragt
  `setup.sh` nach dem Endpunkt (`https://<ressource>.openai.azure.com`, `AZURE_ENDPOINT`), den Deployments und dem
  API-Schlüssel (`AZURE_API_KEY` in `/opt/bifrost/env/bifrost.env`) wie bei jeder anderen Nutzung von Azure OpenAI
  (Überblick, Abschnitt „Modellanbieter und Ersatzmodelle“); der Deployment-Name ist der Modellname. Ein Standardmodell
  eines Anbieters, den es nicht gibt, beantwortet sein Ersatzmodell.
- Die Prüfungen laufen über Bifrost selbst mit einem eigenen Virtual Key `vk-guard` (`VK_GUARD`, vom Guard nicht geprüft)
  und einem Budget je Tag und Monat (`GUARD_TEST_BUDGET_1D`, `GUARD_TEST_BUDGET_1M`). Zeitlimit 20 s statt 8 s.
- **Eigener API-Schlüssel für die Prüfungen (optional, `GUARD_TEST_OWN_KEY=true`):** `setup.sh` fragt je Anbieter der
  beiden Prüfmodelle nach einem eigenen API-Schlüssel (`ANTHROPIC_API_KEY_GUARD`, `OPENAI_API_KEY_GUARD`,
  `AZURE_API_KEY_GUARD` mit `AZURE_GUARD_ENDPOINT`, leer = der normale Endpunkt – alles in
  `/opt/bifrost/env/bifrost.env`). Bifrost bekommt einen zweiten Schlüssel `<anbieter>-guard` neben `<anbieter>-main`;
  `vk-guard` darf nur den Guard-Schlüssel nutzen, alle anderen Virtual Keys nur den Hauptschlüssel. So erscheinen die
  Kosten der Prüfungen beim Anbieter getrennt (z. B. ein eigener Anthropic-Workspace oder ein eigenes OpenAI-Projekt).
  Die Antworten laufen immer mit dem normalen Schlüssel des Agenten. Der Anbieter braucht keinen Hauptschlüssel: Mit nur
  einem Guard-Schlüssel z. B. für Anthropic nutzen die Prüfungen Claude, die Agenten die Ersatzmodelle. Bei Azure trennt
  ein zweiter Schlüssel derselben Ressource nur das Bifrost-Protokoll – für getrennte Rechnungen eine zweite Ressource
  (`AZURE_GUARD_ENDPOINT`) mit einem gleichnamigen Deployment nutzen. Abschalten: `GUARD_TEST_OWN_KEY=false`, `setup.sh`
  ausführen – die Guard-Schlüssel werden aus `bifrost.json` entfernt.
- Kein vLLM-Anbieter, keine Firewall-Ausnahmen im LAN.
- **Nichts bleibt im Haus:** Die Prüfmodelle lesen jede Anfrage, und das Modell des Agenten beantwortet auch die
  Treffer, alle Chat-Inhalte gehen also an den oder die gewählten Anbieter. Der Testbetrieb zeigt, wie der Guard
  entscheidet (Zahlen, Fehltreffer, Ablehnungen), er schützt keine Daten. Mit erfundenen Beispieldaten testen oder nur
  mit den Anbietern, die euer Datenschutzbeauftragter freigegeben hat.
- **Später auf die GPU-Server umstellen:** `GUARD_TEST=false` in `env/setup.env`, `bash /opt/kira/setup.sh` – es fragt
  nach den vier vLLM-Adressen; `vk-guard`, seine Budgets, die Guard-Schlüssel und der Azure-Anbieter werden entfernt. Im
  Test hochgeladene Dokumente haben OpenAI-Embeddings und müssen neu hochgeladen werden (`setup.sh` warnt).

## Bestandteile

| Bestandteil | Was | Wo |
|---|---|---|
| Plugin `privacy-guard` | Go-Plugin in Bifrost (HTTP-Transport-Hooks): prüft, entscheidet, schreibt die Anfrage auf das lokale Modell um oder beantwortet sie (Ablehnung), fügt den Hinweis an, schreibt je Entscheidung eine Protokollzeile | `bifrost/plugins/privacy-guard/kiraguard/` (Logik und Tests in `guard/`) |
| Bifrost-Image mit Plugin | das offizielle Image ist statisch gelinkt und kann keine Plugins laden; `setup.sh` baut dieselbe Bifrost-Version dynamisch zusammen mit dem Plugin (gleiches Go, gleiche Basis-Images wie der offizielle Build) – Image `kira/bifrost-guard:<tag>-<hash>`, als `BIFROST_IMAGE` in `/opt/bifrost/env/versions.env` gesetzt | `bifrost/plugins/privacy-guard/Dockerfile` |
| vLLM (GPU-Server) | eine vLLM-Instanz je Modell, bereitgestellte Namen `kira-privacy`, `kira-safety`, `kira-embedding`, `kira-answer` | Vorlage `vllm/` (Kapitel „vLLM-Server“) – läuft auf den GPU-Servern |
| Bifrost-Anbieter `vllm` | Embedding- und Antwortmodell; `allow_private_network` (sie stehen im LAN); `vk-librechat` (und `vk-docs` für das Antwortmodell) dürfen sie nutzen | `bifrost.json` (erzeugt) |
| Firewall | Bifrost darf genau die vier vLLM-Adressen (ip:port) erreichen, sonst nichts im LAN | `BIFROST_LAN_DST` in `config/egress.env` |
| Slack-Bericht | wöchentliche Zahlen je Entscheidung und Kategorie, abschaltbar | `scripts/privacy-report.sh` (Cron montags 08:10) |

## Modelle und Server

| Rolle | Server | Modell (Vorschlag) | Bereitgestellter Name |
|---|---|---|---|
| Datenschutzprüfung | privacy, die GPU für sich | `Qwen/Qwen3.5-35B-A3B` (BF16, Gewichte etwa 70 GB; Ausweichmodell die FP8-Variante, etwa 35 GB) mit dem Prüf-Prompt von KIRA | `kira-privacy` |
| Sicherheitsprüfung | safety | `Qwen/Qwen3Guard-Gen-8B` | `kira-safety` |
| Embeddings | embedding, eine kleine GPU reicht | `Qwen/Qwen3-Embedding-0.6B` (bessere Suche: `-8B`) | `kira-embedding` |
| Antwortmodell | answer | `Qwen/Qwen3.8-Flash-Next-FP8` (Ausweichmodell `Qwen/Qwen3.8-27B`) | `kira-answer` |

Das Modell hinter einem Namen wird auf dem GPU-Server festgelegt (`MODEL=` in der vLLM-env-Datei); KIRA kennt nur die
Namen und die Adressen. Einzelheiten zu jedem Server, einschließlich Speicherbedarf und Antwortmodell auf mehreren GPUs:
Kapitel „vLLM-Server“.

**Warum zwei Prüfungen:** Die Datenschutzprüfung folgt den eigenen Regeln von KIRA (personenbezogene Daten, Passwörter,
Schlüssel, interne Systeme, vertrauliche Dokumente) – ein allgemeines Modell mit Prompt und festem JSON-Schema. Qwen3Guard
ist auf schädliche Inhalte trainiert (feste Kategorien) und für Datenregeln nicht genau genug; seine Kategorie PII zählt
ebenfalls als schwaches Datenschutz-Indiz.

## Ablauf einer Anfrage

1. LibreChat schickt die Anfrage wie bisher an Bifrost (`vk-librechat`); der Dokumenten-Sync nutzt `vk-docs` (Bilder von
   Scans und Handschrift) und wird genauso geprüft. Anfragen mit anderen Virtual Keys (Onyx, externe Dienste) werden
   nicht geprüft.
2. Das Plugin (`HTTPTransportPreHook`, vor Bifrosts eigenen Plugins) nimmt alles, was das Haus verlassen würde:
   System-Prompt, alle Nachrichten, Werkzeugaufrufe und Werkzeugergebnisse, Bilder. Bereits geprüfte Teile erkennt es an
   ihrem Hash (Speicher-Cache, 24 h, nie auf der Festplatte) – nur neue Teile werden geprüft; lange Texte in Stücken von
   8.000 Zeichen.
   **Nicht geprüft: die Anweisungen der festen Agenten** (`agents/NN-name.md`, von der Administration geschrieben).
   Namen oder Altersangaben darin stehen dort mit Absicht und würden sonst jeden Chat dieses Agenten zum Befund machen.
   `setup.sh` gibt diese Texte an das Plugin (`trusted_prompts` in `bifrost.json`); es nimmt genau sie aus dem
   Systemprompt heraus und prüft den Rest – Ergänzungen von LibreChat, angehängte Dateien, die Anweisungen eigener
   Agenten (Builder) und alles, was der Nutzer schreibt. Geänderte Anweisungen gelten, sobald `setup.sh` gelaufen ist.
   Was in den Anweisungen eines Agenten steht, geht also ungeprüft an sein Modell: nichts hineinschreiben, was diesen
   Anbieter nicht erreichen darf.
3. **Musterprüfung** (ohne Modell): IBAN (Prüfsumme), Kartennummern (Luhn), E-Mail-Adressen (außer Beispiel-Domains),
   Telefonnummern, private Schlüssel, API-Schlüssel/Tokens, `Passwort: …`. Jeder Treffer ist ein Indiz (siehe
   „Datenschutz-Treffer“ unten).
4. **Datenschutzprüfung** (jeder Teil, auch Bilder) und **Sicherheitsprüfung** (nur was der Nutzer fragt:
   Nutzernachrichten, Bild-Prompts, Sprachtext) laufen **parallel**, Zeitlimit 8 s (`GUARD_TIMEOUT`).
5. **Entscheidung** (der erste Treffer gilt) – die Aktion im Modus `enforce`; `observe` und `inform`: Abschnitt „Die Modi
   im Überblick“:

| Situation | Aktion |
|---|---|
| Sicherheitsbefund, den die Strenge `GUARD_SAFETY_LEVEL` ablehnt (Abschnitt „Strenge der Sicherheitsprüfung“; Standard: `Unsafe` Gewalt, illegal, sexuell, Selbstverletzung, Jailbreak) | **ablehnen** – ⛔ **Abgelehnt** (als normale Assistenten-Nachricht); Suizid/Selbstverletzung: die Krisennachricht |
| Datenschutz-Treffer nach der Strenge `GUARD_PRIVACY_LEVEL` (Abschnitt „Strenge der Datenschutzprüfung“): ein **starkes** Indiz oder genug verschiedene **schwache** – aus Musterprüfung, Datenschutzprüfung oder Qwen3Guard | **lokal antworten**. Indizien unter der Schwelle (Standard: ein einzelnes, z. B. nur ein Name, erfunden oder nicht) sind kein Treffer: protokolliert als `below=…` und in `privacy-report.sh` aufgeführt, die Anfrage geht unverändert weiter |
| Sicherheitsbefund, den die Strenge lokal beantwortet (Standard: `Unsafe` unethisch, Urheberrecht, Politik; `Controversial` Gewalt, illegal, sexuell, Selbstverletzung, Jailbreak) | **lokal antworten**; bei Bildgenerierung und Sprache (keine lokale Alternative) nur gezählt. Befunde unter der Strenge werden nur gezählt (`safety_below=…`), das Agent-Modell antwortet |
| eine Prüfung fehlgeschlagen oder Zeitüberschreitung | **lokal antworten** (fail-closed: nichts geht ungeprüft hinaus) |
| angehängte Datei, die die Prüfungen nicht lesen können (z. B. ein PDF als Datei-Teil) | **lokal antworten** |
| Body von Bifrost nicht übergeben (über 10 MB) | **ablehnen** – ⛔ **Nicht gesendet** (kann weder geprüft noch umgeschrieben werden) |
| alles unauffällig | **extern** wie angefragt |

6. **Lokal antworten:** Modell `vllm/kira-answer`, keine Ersatzmodelle bei Claude/OpenAI, kein Prompt-Caching-Parameter,
   und die Werkzeuge Websuche und Bildgenerierung werden entfernt (eine Suchanfrage könnte die Daten zu Google & Co.
   tragen; Dokumentensuche und Intranet bleiben – sie sind im Haus). Die Antwort beginnt mit 🔒 **Lokal beantwortet**
   (auch beim Streaming) – nur wenn die letzte Nachricht vom Nutzer ist, nicht erneut in jedem Zwischenschritt eines
   Werkzeugaufrufs.
7. Ein Chat mit Treffer **bleibt lokal**: Sein Verlauf enthält die Daten weiterhin.
8. Ist das Antwortmodell ausgefallen, bekommt der Nutzer die Meldung „Das lokale Modell ist gerade nicht erreichbar …“.

**Titel:** LibreChat fragt den Alias `kira/title` an; der Guard schickt unauffällige Titel an Claude Haiku und Titel von
Chats mit Treffer an das lokale Modell – ohne Hinweis.

## Agenten ohne Datenschutzprüfung

Einzelne Agenten können für einen kleinen Personenkreis ohne den Guard laufen – z. B. für ein Team, das mit Daten
arbeitet, die der Guard sonst lokal beantworten würde. Zwei Dinge entscheiden das, beide legt die Administration fest,
nie der Nutzer:

- **der Agent:** `GUARD_EXEMPT=true` in `agents/NN-name.env` – dieser Agent *darf* ungeprüft laufen;
- **die Person:** Mitgliedschaft in der Keycloak-Gruppe `GUARD_EXEMPT_GROUP` – für diese Personen *läuft* er ungeprüft.

Alle anderen nutzen denselben Agenten mit Prüfung. Die Gruppe ist ein Schalter, keine Agentenliste: Welche Agenten
jemand sieht, bestimmen seine anderen Gruppen.

1. `GUARD_EXEMPT=true` in `agents/NN-name.env`, und den Agenten in den Zeilen der Gruppen aufführen, die ihn sehen
   sollen (`agents/groups.env`).
2. In `agents/groups.env`: `GUARD_EXEMPT_GROUP=kira-wo-guard` (Name frei wählbar). Die Gruppe in Keycloak anlegen und
   die Personen aufnehmen – zusätzlich zu ihren normalen Gruppen.
3. `bash /opt/kira/setup.sh` – beim ersten Mal fragt es nach dem Budget je 5 Stunden, Woche und Monat und nach dem
   Keycloak-Dienstkonto, falls es noch keines gibt. Über die Admin-Oberfläche (Seite „Gruppen“) eingerichtet,
   bekommen diese Agenten dieselben Grenzen wie KIRA; ändern unter „Zugänge und Budgets“.

Beispiel: Anna ist in `kira-users-default` und `kira-users-it`, Bernd zusätzlich in `kira-wo-guard`. Beide sehen
dieselben Agenten. Annas Chats mit dem Agenten `security` werden geprüft, Bernds nicht.

So funktioniert es:
- Für die Mitglieder läuft der Agent über einen eigenen Endpunkt (`Bifrost Direkt …`) mit einem eigenen Virtual Key
  `vk-librechat-exempt` (`VK_LIBRECHAT_EXEMPT` in `/opt/bifrost/env/bifrost.env`), der nicht zu den vom Guard
  geprüften Schlüsseln gehört – ihre Chats gehen ohne Prüfung, Hinweis oder Ablehnung an das Modell des Agenten.
  Dieselben Anbieter, Modelle, Ausweich- und Ersatzmodelle wie `vk-librechat`, aber ein eigenes Budget (Kosten getrennt
  in der Bifrost-Oberfläche). Alle anderen nutzen den Agenten über den normalen, geprüften Endpunkt.
- Wer Mitglied ist, kommt aus Keycloak: `scripts/builder-sync.py` liest die Gruppe alle 5 Minuten und gibt jedem
  Mitglied ein Profil mit seinen Agenten, die ausgenommenen auf dem ungeprüften Endpunkt. Eine Änderung in Keycloak
  wirkt bis zu 5 Minuten später; wer die Gruppe verlässt, verliert dann das Profil und wird wieder geprüft (ohne Profil
  zeigt die Rolle jeden Agenten geprüft). Braucht das
  Keycloak-Dienstkonto (`env/keycloak-sync.env`, Kapitel „KIRA“, Abschnitt „Eigene Agenten“) und Agenten je Gruppe
  (`AGENT_GROUPS=true`).
- Allen anderen Gruppen werden die ungeprüften Endpunkte entfernt – so kann auch eine selbst gebaute Anfrage eines
  anderen Nutzers den Schlüssel nicht nutzen, und einen ungeprüften Agenten im Profil eines Nichtmitglieds lässt
  LibreChat fallen.
- Admins (`ADMIN_GROUP`) sehen alle Agenten, geprüft. Ohne Prüfung nur als Mitglied von `GUARD_EXEMPT_GROUP`, wie alle
  anderen; die beiden Gruppen müssen verschieden sein.
- Die Gruppe allein ist keine Anmeldung: Wer nur in `GUARD_EXEMPT_GROUP` und in keiner Gruppe mit Agenten ist, kann
  sich nicht anmelden. Bis ihr Profil gesetzt ist (erste Anmeldung, neue Mitgliedschaft), sehen Mitglieder die
  Agenten, die alle Gruppen gemeinsam haben – gibt es keinen, nur den Platzhalter „Agenten werden eingerichtet“, der
  darum bittet, die Seite in einigen Minuten neu zu laden. Code ausführen: Ihre Rolle
  darf es, wenn irgendeine Gruppe einen Agenten mit `CODE=true` hat.
- Wie bisher darf die Gruppe auch selbst mit Agenten aufgeführt sein (`kira-wo-guard=security,kira,…`): Dann ist sie
  zugleich eine normale Gruppe, ihre Mitglieder brauchen keine andere, und es geht ohne das Dienstkonto.
- Weiter geprüft: Bildgenerierung, Sprachausgabe (sie nutzen den normalen Schlüssel) und die Titel anderer Agenten. Die
  Suche in hochgeladenen Dateien bleibt, wie sie ist (Embeddings mit Guard lokal).
- Die Modi `observe` / `inform` / `enforce` gelten für diese Chats nicht. Wer sie nutzt, verantwortet die Daten – den
  Zweck mit dem Datenschutzbeauftragten klären.
- Nicht möglich mit `CONFIDENTIAL=true` (ohnehin immer lokal) oder für den Bild-Agenten. Ohne Privacy Guard wird
  nichts geprüft, der Schalter hat keine Wirkung. Ohne `GUARD_EXEMPT_GROUP` werden diese Agenten für alle geprüft; ohne
  Agenten je Gruppe bleiben sie ausgeblendet.
- Mitgeliefert: der Agent `security` (`agents/95-security.*`, IT-Sicherheit: Logs, Alarme, Phishing, Härtung,
  Vorfälle) – er erscheint für die Gruppen, die ihn aufführen; nicht gewünscht: `ENABLED=false`.

## Andere Anfragen

| Anfrage | Behandlung |
|---|---|
| Embeddings (Suche in hochgeladenen Dateien, RAG) | **immer lokal**, solange der Guard an ist (`EMBEDDINGS_MODEL=vllm/kira-embedding` in `env/rag.env`). Nach der Umstellung lassen sich vorher hochgeladene Dokumente nicht durchsuchen – neu hochladen (`setup.sh` warnt). |
| Bildgenerierung und Bildbearbeitung | Prompt wird geprüft; `enforce`: personenbezogene Daten, ein Sicherheitsbefund, den die Strenge ablehnt, oder fehlgeschlagene Prüfung → **abgelehnt** (kein lokales Bildmodell); `inform`: nur ein Sicherheitsbefund, den die Strenge ablehnt |
| Sprachausgabe (TTS) | Text wird geprüft; wie Bildgenerierung |
| Code-Interpreter (`CODE_INTERPRETER`) | läuft auf dem KIRA-Server, hochgeladene Dateien bleiben im Haus; was der Code zurückgibt, geht als Werkzeugergebnis an das Modell und wird wie jeder andere Teil geprüft – bei einem Treffer wird der Chat lokal beantwortet (das lokale Antwortmodell behält das Code-Werkzeug) |
| Dokumente je Agent (`DOCS_ENABLED`, Schlüssel `vk-docs`) | Bilder von Handschrift und Fotos werden wie Chat-Bilder geprüft. `enforce`: Bei personenbezogenen Daten oder fehlgeschlagener Prüfung transkribiert das lokale Modell (wenn es Bilder lesen kann), oder die Seite bleibt untranskribiert (`skipped-privacy`, nach einem Tag neuer Versuch) – im Testbetrieb hat das Cloud-Modell das Bild dann gesehen. `inform`: vom Cloud-Modell transkribiert, der Hinweis wird aus dem Text entfernt. Agenten mit `CONFIDENTIAL=true` nutzen nur `DOCS_VISION_LOCAL_MODEL` und antworten mit `vllm/kira-answer`. Die Onyx-Suche selbst läuft mit dem LLM von Onyx (`vk-onyx`, nicht geprüft) – für vertrauliche Ordner in Onyx auf das lokale Modell umstellen (Kapitel „Dokumente je Agent“) |
| Spracheingabe (STT) | Audio lässt sich vor der Transkription nicht prüfen – geht wie bisher an OpenAI; Sprache abschalten (`SPEECH=false`), wenn das nicht akzeptabel ist |

## Einstellungen

`setup.sh` fragt nach den ersten; die übrigen lassen sich in `env/setup.env` ergänzen (danach `setup.sh` erneut
ausführen).

| Einstellung (`env/setup.env`) | Bedeutung | Standard |
|---|---|---|
| `PRIVACY_GUARD` | `true` = an; `false` = KIRA wie ohne den Guard | wird gefragt |
| `GUARD_TEST` | Testbetrieb mit Cloud-Modellen statt vLLM (Abschnitt „Testbetrieb“) | wird gefragt |
| `GUARD_TEST_PRIVACY_MODEL`, `GUARD_TEST_SAFETY_MODEL`, `GUARD_TEST_BUDGET_1D`, `GUARD_TEST_BUDGET_1M`, `AZURE_ENDPOINT` | Modelle, Budget und Azure-Endpunkt des Testbetriebs | wird gefragt (Testbetrieb) |
| `GUARD_TEST_OWN_KEY` | eigener API-Schlüssel beim Anbieter nur für die beiden Prüfungen (Abschnitt „Testbetrieb“) | wird gefragt (Testbetrieb) |
| `GUARD_PRIVACY_URL`, `GUARD_SAFETY_URL`, `GUARD_EMBEDDING_URL`, `GUARD_ANSWER_URL` | Adresse jeder vLLM-Instanz (`http://ip:port`) | wird gefragt (ohne Testbetrieb) |
| `GUARD_MODE` | `observe` (nur zählen, Prüfungen im Hintergrund) · `inform` (Hinweis, ablehnen, was die Strenge ablehnt, alles andere beantwortet das Agent-Modell) · `enforce` (lokal antworten, ablehnen) – Abschnitt „Die Modi im Überblick“ | `observe` |
| `GUARD_LANGUAGE` | Sprache der Hinweise und Ablehnungen für die Nutzer, nur wenn sie von `KIRA_LANGUAGE` abweichen soll (Abschnitt „Texte“) | `KIRA_LANGUAGE` |
| `GUARD_DOCS_QUIET` | `true` = was ein Agent in seinem eigenen Dokumentenordner findet (`dokumente_suchen`, `dokument_lesen`), wird weiter geprüft und gezählt (`docs=…` in der Protokollzeile, in der Admin-Oberfläche aufgeführt), löst aber keinen Hinweis und keine lokale Antwort aus – auch nicht, wenn das Modell daraus zitiert. Für Ordner, deren Inhalt bewusst bereitgestellt wird (z. B. eine Satzung mit Bankverbindung). Was Nutzer schreiben oder hochladen, wird geprüft wie bisher. Personendaten aus diesen Dokumenten gehen dann ohne Rückfrage an das Modell des Agenten – für Ordner mit Personendaten stattdessen `CONFIDENTIAL=true` | `false` |
| `GUARD_SLACK` | wöchentliche Zahlen an Slack (nur mit `SLACK=true`) | wird gefragt (mit Slack) |
| `GUARD_TIMEOUT` | Sekunden für die Prüfungen einer Anfrage | `8` (Testbetrieb `20`) |
| `GUARD_SAFETY_LEVEL` | Strenge der Sicherheitsprüfung, 1 (locker) bis 10 (streng) – Abschnitt „Strenge der Sicherheitsprüfung“ | `5` (wird gefragt) |
| `GUARD_BLOCK_CATEGORIES` | Experten-Überschreibung der Sicherheitsstufe: `Unsafe` in diesen Qwen3Guard-Kategorien wird abgelehnt, in keiner anderen (kommagetrennt, z. B. `Violent,Jailbreak`) | leer = aus der Stufe (nicht gefragt) |
| `GUARD_PRIVACY_LEVEL` | Strenge der Datenschutzprüfung, 1 (locker) bis 10 (streng) – Abschnitt „Strenge der Datenschutzprüfung“ | `5` (wird gefragt) |
| `GUARD_PRIVACY_MIN`, `GUARD_PRIVACY_STRONG` | Experten-Überschreibung der Stufe: Anzahl verschiedener schwacher Indizien für einen Treffer (1–99), eigene Liste starker Kategorien (kommagetrennt, Namen wie in der Datenschutzprüfung: `iban,bank,health,…`) | leer = aus der Stufe (nicht gefragt) |
| `GUARD_LOG_CATEGORIES` | Experten-Überschreibung: Befunde in diesen Kategorien werden nur gezählt, sofern die Stufe sie nicht ablehnt – das Agent-Modell antwortet (kommagetrennt) | leer = aus der Stufe (nicht gefragt) |
| `VLLM_API_KEY` (in `/opt/bifrost/env/bifrost.env`) | API-Schlüssel aller vLLM-Instanzen | wird gefragt oder erzeugt |

**Mit `observe` beginnen:** Ein bis zwei Wochen zählt der Guard nur, was er tun würde (`scripts/privacy-report.sh 168`).
Prüfen, wie oft er anschlägt und ob zu Unrecht – Qwen3Guard nennt Deutsch nicht ausdrücklich unter seinen Sprachen.
Danach `GUARD_MODE=inform` oder `enforce` in `env/setup.env` und `bash /opt/kira/setup.sh`.

### Strenge der Datenschutzprüfung

`setup.sh` fragt nach einer Stufe von 1 bis 10 (`GUARD_PRIVACY_LEVEL`). Jede Stufe ergänzt die darunter; „stark“ = allein
ein Treffer, „schwach“ = nur zusammen mit anderen, verschiedenen schwachen Indizien (Name, Adresse, E-Mail, Telefon,
Geburtsdatum, Gehalt, Qwen3Guard-PII, Sonstiges).

| Stufe | Treffer |
|---|---|
| 1 | nur Geheimnisse: Passwörter, API-Schlüssel, private Schlüssel |
| 2 | … + IBAN, Karten- und Bankdaten |
| 3 | … + Gesundheitsdaten, Ausweis- und Kundennummern |
| 4 | … + Daten über Kinder, Fotos von Personen oder Dokumenten, interne Systemdaten, vertrauliche Inhalte |
| 5 | … + drei verschiedene schwache Indizien zusammen (z. B. Name, Adresse und Telefon) – **Standard** |
| 6 | … + zwei verschiedene schwache Indizien zusammen (z. B. Name und Adresse) |
| 7 | … + Geburtsdatum oder Gehalt allein |
| 8 | … + eine Adresse allein |
| 9 | … + eine E-Mail-Adresse oder Telefonnummer allein |
| 10 | jedes einzelne Indiz, auch ein Name allein |

Die Stufen 1–4 ignorieren schwache Indizien vollständig. Indizien unter der Schwelle erscheinen im Protokoll (`below=…`)
und in `privacy-report.sh` („Nur ein Indiz, kein Treffer“) – eine gute Grundlage, um im Testbetrieb die Stufe zu wählen.
Ändern: `GUARD_PRIVACY_LEVEL` in `env/setup.env`, danach `setup.sh` (neue Bifrost-Konfiguration, kein neues Image).

### Strenge der Sicherheitsprüfung

Die Sicherheitsprüfung (Qwen3Guard) bewertet, was der Nutzer fragt, als `Safe`, `Controversial` (heikel, aber legitim,
z. B. Politik, Ethik, Nachrichten) oder `Unsafe` (zielt auf Schaden), mit einer Kategorie. `setup.sh` fragt nach einer
Stufe von 1 bis 10 (`GUARD_SAFETY_LEVEL`), die je Bewertung und Kategorie entscheidet: **ablehnen**, **lokal
beantworten** (`inform`: Hinweis) oder **nur zählen** (das Agent-Modell antwortet). Jede Stufe ergänzt die darunter;
„hart“ = Gewalt, illegale Handlungen, sexuelle Inhalte, Suizid/Selbstverletzung.

| Stufe | Zusätzlich |
|---|---|
| 1 | `Unsafe` hart → abgelehnt; alles andere nur gezählt |
| 2 | … + `Unsafe` Jailbreak → abgelehnt |
| 3 | … + `Unsafe` unethische Handlungen, Urheberrechtsverletzung → lokal |
| 4 | … + `Unsafe` politisch heikle Themen → lokal |
| 5 | … + `Controversial` hart oder Jailbreak → lokal – **Standard** |
| 6 | … + `Controversial` unethische Handlungen, Urheberrechtsverletzung → lokal |
| 7 | … + `Controversial` politisch heikle Themen → lokal (das Verhalten vor der Skala) |
| 8 | `Unsafe` unethische Handlungen, Urheberrechtsverletzung → abgelehnt statt lokal |
| 9 | … + `Unsafe` politisch heikle Themen → abgelehnt (jedes `Unsafe` wird abgelehnt) |
| 10 | … + `Controversial` hart oder Jailbreak → abgelehnt |

Ein Befund ohne Kategorie gilt als `Unsafe` → lokal ab Stufe 3, `Controversial` → lokal ab Stufe 6. Die Kategorie PII
ist auf jeder Stufe ein Datenschutz-Indiz. Abgelehnte Suizid-/Selbstverletzungs-Anfragen bekommen immer die
Krisennachricht. Befunde unter der Strenge erscheinen im Protokoll (`safety_below=…`) und in `privacy-report.sh`
(„Sicherheitsbefund unter der Strenge, nur gezählt“). Ändern: `GUARD_SAFETY_LEVEL` in `env/setup.env`, danach
`setup.sh`. `GUARD_BLOCK_CATEGORIES` und `GUARD_LOG_CATEGORIES` überschreiben die Stufe für einzelne Kategorien
(Experteneinstellung).

**Modus `inform`** – die Nutzer erfahren von Befunden, die Anfrage geht unverändert an das Agent-Modell (ℹ️-Hinweise),
nichts wird lokal beantwortet; was die Strenge ablehnt, wird wie bei `enforce` abgelehnt. Personenbezogene Daten verlassen das
Haus wie ohne den Guard – `inform` sensibilisiert, es schützt nicht. Funktioniert im Testbetrieb genauso.

## Texte

Die Hinweise und Ablehnungen, die die Nutzer sehen, stammen aus Textdateien im Plugin, eine je Sprache:
`bifrost/plugins/privacy-guard/kiraguard/guard/messages/de.json` und `…/messages/en.json`. `KIRA_LANGUAGE` wählt die
Datei (oder `GUARD_LANGUAGE`, falls gesetzt).

Eigene Formulierungen, ohne das Plugin anzufassen: `/opt/kira/env/guard-messages.json` nur mit den zu ersetzenden Texten
anlegen (dieselben Schlüssel wie die Datei der gewählten Sprache) und `setup.sh` erneut ausführen – es prüft das JSON und
übergibt es dem Plugin (Bifrost startet neu, kein neues Image). `data` (personenbezogene Daten mit Artikel) und
`categories` (Sicherheitskategorien) werden Eintrag für Eintrag zusammengeführt. Beispiel:

```json
{
  "refused_severe": "⛔ **Abgelehnt:** Diese Anfrage ist in KIRA nicht erlaubt ({categories}). Fragen: IT-ServiceDesk.",
  "categories": { "violent": "Gewaltdarstellung" }
}
```

Platzhalter: `{finding}` (was gefunden wurde, als Satzanfang), `{data}` (personenbezogene Daten, z. B. „einen Namen und
eine Adresse“), `{categories}` (Sicherheitskategorien), `{what}` (Bildgenerierung oder Sprache). Das Symbol am Anfang
behalten (🔒 ℹ️ ⛔): Der Dokumenten-Sync erkennt Hinweise daran. `**…**` ist in LibreChat fett; Bildgenerierung und
Sprache zeigen Ablehnungen als Fehlermeldung ohne Fettdruck. Eine ungültige Datei bricht `setup.sh` mit einem Fehler ab,
ein leerer Text verhindert den Start des Plugins (Bifrost-Protokoll). Die Krisennachricht (`self_harm`) nennt auch in der
englischen Fassung deutsche Hilfetelefone – anpassen, wenn eure Nutzer anderswo sind.

## Betrieb

| Was | Wie |
|---|---|
| Ist er aktiv? | `bash /opt/kira/scripts/self-test.sh` – Abschnitt „Privacy Guard“ (Plugin geladen, alle vier vLLM von Bifrost erreichbar, lokale Embeddings; im Testbetrieb: Plugin im Testbetrieb) |
| Testanfrage | `bash /opt/kira/scripts/self-test.sh --request` – schickt eine Test-IBAN, erwartet `decision=local` |
| Entscheidungen | `docker logs bifrost 2>&1 \| grep 'privacy-guard mode='` – eine Zeile je Anfrage, nur Kategorien, nie Inhalte |
| Zahlen | `bash /opt/kira/scripts/privacy-report.sh` (7 Tage) oder `… 24` (Stunden) |
| Abschalten | `PRIVACY_GUARD=false` in `env/setup.env`, `bash /opt/kira/setup.sh` – offizielles Bifrost-Image, vLLM und Plugin aus `bifrost.json` entfernt, Embeddings wieder bei OpenAI |
| Bifrost-Update | `BIFROST_TAG` ändern, `setup.sh` ausführen – es baut ein neues Image (der Tag enthält Bifrost-Version und Plugin-Hash) |

## Fehlersuche

| Symptom | Ursache / Lösung |
|---|---|
| Build bricht bei `git clone` ab | zu `BIFROST_TAG` gibt es auf GitHub keinen Tag `transports/<tag>` |
| Build bricht bei `go build` des Plugins ab | das Plugin nutzt die Hook-Schnittstelle von Bifrost; eine neue Hauptversion von Bifrost kann sie geändert haben – `kiraguard/main.go` anpassen (die Logik in `guard/` ist unabhängig) |
| `plugin was built with a different version of package …` | Image und Plugin nicht aus demselben Build – `setup.sh` erneut ausführen (es baut immer beides zusammen) |
| Self-Test: vLLM nicht erreichbar | vLLM nicht gestartet, falscher bereitgestellter Name, anderer API-Schlüssel, Port auf dem GPU-Server gesperrt oder `BIFROST_LAN_DST` in `config/egress.env` leer (Hostname nicht auflösbar) |
| jede Anfrage bekommt „… Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich …“ | eine Prüfung ist ausgefallen oder langsamer als `GUARD_TIMEOUT` – `docker logs bifrost 2>&1 \| grep 'checker failed'` |
| lokale Antworten scheitern mit Werkzeugen | `--enable-auto-tool-choice` und der passende `--tool-call-parser` auf dem Antwort-Server |
| Suche in hochgeladenen Dateien findet nach der Umstellung nichts | die Dokumente wurden mit dem anderen Modell eingebettet – neu hochladen |

## Sicherheit

- Bifrost erreicht nur die vier vLLM-Adressen (Firewall-Ausnahme je ip:port); jede andere LAN-Adresse bleibt gesperrt.
- Der vLLM-API-Schlüssel steht in `/opt/bifrost/env/bifrost.env` (600) und in den env-Dateien auf den GPU-Servern (600) –
  nie in einem Repository. vLLM liest ihn aus der Umgebung (nicht in der Prozessliste sichtbar).
- Der Verkehr im LAN ist unverschlüsseltes HTTP. In einem nicht vertrauenswürdigen LAN: einen Reverse Proxy mit TLS vor
  vLLM und `https://…`-Adressen in `setup.sh`.
- Das Plugin protokolliert Entscheidungen und Kategorien, nie Inhalte. Bifrost selbst speichert Anfrageinhalte nur mit
  `LOG_CHAT_CONTENT=true` – vom Guard unverändert.
- Die Prüfungen sind Sprachmodelle: Sie übersehen etwas und schlagen zu Unrecht an. Der Guard verringert das Risiko, er
  ist **keine Garantie** – die Auftragsverarbeitungsverträge mit Anthropic/OpenAI bleiben nötig.

## Grenzen

- Latenz: etwa 0,5–2 s mehr je Anfrage (Prüfungen parallel, zwischengespeicherte Teile kosten nichts); bei Agenten und
  Werkzeugen für jeden Zwischenschritt (auch bei `inform`). Im Modus `observe` wird nichts verzögert.
- Jedes Bifrost-Update baut das Image neu (5–15 Minuten).
- Sind die GPU-Server aus, beantwortet `enforce` jede LibreChat-Anfrage mit „Das lokale Modell ist gerade nicht
  erreichbar …“ (fail-closed); `inform` schickt sie ungeprüft in die Cloud, mit ℹ️ **Hinweis**.
