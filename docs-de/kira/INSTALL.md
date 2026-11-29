# Installation Schritt für Schritt

Für den Server `kira.example.com` (Ubuntu-Server <KIRA-IP> mit KVM), Neuinstallation. Jeder Schritt endet mit einem
**Prüfpunkt**: erst weitermachen, wenn er erfüllt ist. Hintergrund zu Architektur und Modulen: Kapitel „Überblick“.

Zeitbedarf: etwa 30 Minuten ohne Onyx, mit Onyx zusätzlich 30–60 Minuten (erster Start, Indizierung), mit dem
Code-Interpreter zusätzlich 30–60 Minuten (erster Build).

## Schritt 1 – Vorbereiten (vor dem Termin)

Bereithalten (nicht in Chats oder Tickets einfügen):

- [ ] Schlüssel der vorhandenen Modellanbieter – Claude (Anthropic), OpenAI, Azure OpenAI; mindestens einer. Ein
      fehlender Anbieter ist in Ordnung: `setup.sh` fragt dann, welches Ersatzmodell seine Modelle beantwortet (siehe unten)
- [ ] Azure OpenAI (optional): Endpunkt `https://<ressource>.openai.azure.com`, API-Schlüssel und die Deployment-Namen
- [ ] Anthropic-API-Schlüssel und OpenAI-API-Schlüssel (`sk-proj-…`), falls vorhanden. Anthropic: möglichst ein
      **Service-Account-Schlüssel** (hängt nicht an einer Person), **auf einen Workspace beschränkt** – ein Schlüssel ohne
      Workspace braucht den Header `anthropic-workspace-id`, den Bifrost nicht schickt (Fehler 400). Ein persönlicher
      Schlüssel (`sk-ant-usr…`) geht auch, funktioniert aber nicht mehr, wenn sein Besitzer die Organisation verlässt.
- [ ] Liste der externen Dienste, die die LLM-API nutzen (z. B. Automatisierungswerkzeuge, eigene Skripte); sollen sie
      ihren bisherigen Bifrost-Schlüssel behalten, diesen (`sk-bf-…`) bereithalten
- [ ] Budgets in USD: LibreChat je 5 Stunden / Woche / Monat, Onyx je Tag / Monat, jeder externe Dienst je Tag / Monat
- [ ] optional Uptime Kuma: die Push-Monitore **„KIRA Container“** (Intervall 360 s) und **„KIRA Backup“** (90000 s) anlegen,
      die Push-URLs notieren
- [ ] optional ein Slack-Incoming-Webhook für Budgetwarnungen
- [ ] Entscheidungen: Onyx ja/nein, Bilder ja/nein, Sprache ja/nein, **Nutzerdaten und Chat-Inhalte in Bifrost
      ja/nein** (nur mit Wissen der Nutzer)
- [ ] Entscheidungen: Nutzungsbedingungen ja/nein und Text (Vorlage `kira/terms-of-use.md.example` im Paket –
      Löschfristen werden automatisch eingesetzt), Löschfrist für Chats (z. B. 90 Tage), Aufbewahrung der
      Bifrost-Protokolle; Adressen für Datenschutzerklärung und Hilfeseite (optional)
- [ ] bei Agenten je Gruppe: Keycloak-Gruppen und welche Agenten jede sieht (`kira/agents/groups.env.example`)
- [ ] Entscheidung: Privacy Guard ja/nein (Kapitel „Privacy Guard“) – bei ja müssen zuerst die vLLM-Server laufen
      (Schritt 1b)
- [ ] Entscheidung: Code-Interpreter ja/nein – Python in einer KVM-Sandbox, Dokumente (Word, Excel, PowerPoint, PDF)
      direkt im Chat (Kapitel „Code-Interpreter“)
- [ ] Entscheidung: Admin-Oberfläche ja/nein – eigene Domain, die Adressen der Admins und in Keycloak der Client
      `kira-admin` mit seinem Secret und eine eigene Gruppe für ihre Admins (z. B. `kirahub-admins`, getrennt von `kira-admins`) ([Admin-Oberfläche](../admin/README.md), Abschnitt „Keycloak-Client“)
- [ ] Entscheidung: Produktseite ja/nein – eine öffentliche Seite auf der Hauptdomain; KIRA bekommt dann eine Subdomain
      wie `chat.example.com`; Adressen von Impressum und Datenschutzerklärung ([Produktseite](../site/README.md))
- [ ] **Server:** Ubuntu Server 24.04 LTS, feste Adresse <KIRA-IP>, 4 vCPU, 8 GB RAM, 60 GB Platte (mehr je optionalem
      Modul: Kapitel „KIRA“, Abschnitt „Systemvoraussetzungen“). Als VM: CPU-Typ `host` (AVX für MongoDB) und für den Code-Interpreter
      **verschachtelte Virtualisierung** auf dem Hypervisor – auf dem Server prüfen: `ls -l /dev/kvm` existiert

Nur wenn Onyx genutzt wird:
- [ ] Server mit **8 vCPU, 24 GB RAM, 150 GB Platte**
- [ ] auf dem Server: `echo 'vm.max_map_count=262144' > /etc/sysctl.d/99-opensearch.conf && sysctl --system`
- [ ] DNS-Eintrag für die Onyx-Domain (z. B. `onyx.example.com`) auf die öffentliche IP des vorgeschalteten Proxys,
      und die Domain bei diesem Proxy ergänzen
- [ ] öffentliche IPs der Admins, die die Onyx-Weboberfläche öffnen dürfen (`ONYX_ALLOWED_IPS`)

Nur wenn der Code-Interpreter genutzt wird:
- [ ] zusätzlich **2 GB RAM je parallelem Lauf** (Standard 4 → 8 GB) plus 2 GB für seine Dienste, und **30 GB Platte**

Nur wenn die Dokumente je Agent genutzt werden (Kapitel „Dokumente je Agent“, braucht Onyx):
- [ ] NAS-Freigabe (z. B. `kira-docs`) mit einem Ordner je Agent (`writing`, `intranet`), Vorlagen in
      `writing\_vorlagen`; ein Konto **nur mit Leserechten** (SMB 2 oder 3), sein Passwort, ggf. Windows-Domäne
- [ ] Firewall des NAS: Port 445 von <KIRA-IP>
- [ ] Keycloak-Client **`kira-docs`** angelegt wie im Kapitel „Dokumente je Agent“ (Abschnitt „Keycloak-Client“),
      Client-Secret bereit
- [ ] Budget in USD für das Übertragen von Handschrift und Fotos je Tag / Monat; Download-Protokoll ja/nein und
      Aufbewahrung (90 Tage)
- [ ] etwa 1 GB Platte je Agent für die Kopie der Dateien plus den Index in Onyx

**Prüfpunkt:** alles abgehakt.

## Schritt 1b – vLLM-Server (nur mit Privacy Guard)

Auf den vLLM-Servern, nicht auf dem KIRA-Server – Einzelheiten im Kapitel „vLLM-Server“:

| Server | Instanzen (env-Datei) | Empfohlenes Modell | Adresse für setup.sh |
|---|---|---|---|
| privacy | `privacy.env` (`kira-privacy`, Port 8101) | `Qwen/Qwen3.5-35B-A3B` (die GPU für sich) | `http://<ip>:8101` |
| safety | `safety.env` (`kira-safety`, Port 8102) | `Qwen/Qwen3Guard-Gen-8B` | `http://<ip>:8102` |
| embedding | `embedding.env` (`kira-embedding`, Port 8103) | `Qwen/Qwen3-Embedding-0.6B` (oder `-8B`) | `http://<ip>:8103` |
| answer | `answer.env` (`kira-answer`, Port 8104) | `Qwen/Qwen3.8-Flash-Next-FP8` (Ausweichmodell `Qwen/Qwen3.8-27B`) | `http://<ip>:8104` |

- Die Modelle sind Empfehlungen (`MODEL=` in der env-Datei); die bereitgestellten Namen (`kira-…`) bleiben fest.
- Ein API-Schlüssel für alle Instanzen – in `setup.sh` leer lassen (es erzeugt einen) und danach in den env-Dateien der
  vLLM-Server eintragen, oder auf beiden Seiten einen eigenen setzen.
- Die Ports auf den vLLM-Servern nur von `<KIRA-IP>` erlauben.

**Prüfpunkt:** Auf jedem vLLM-Server listet `curl -s -H "Authorization: Bearer <key>" http://127.0.0.1:<port>/v1/models`
den bereitgestellten Namen. (Sie können auch nach Schritt 3 gestartet werden – der Self-Test meldet sie dann als nicht
erreichbar.)

## Schritt 2 – Paket entpacken

```bash
ss -tlnp | grep -E ':(80|443|8080) '                   # Ports müssen frei sein – keine Ausgabe
apt install -y cron python3 curl openssl unzip git
docker compose version || curl -fsSL https://get.docker.com | sh   # Docker Engine mit Compose-Plugin
ls -l /dev/kvm                                          # nur für den Code-Interpreter: muss existieren
cd /root && unzip -o kira-stack.zip -d /opt             # direkt auf dem Server entpacken, nicht unter Windows
umask 077; scp root@<KEYCLOAK-IP>:/opt/keycloak/env/kira-client-kira.env /opt/kira/env/keycloak-client.env
ls /opt                                                 # caddy bifrost kira websearch onyx codeinterpreter docs admin site vllm
```

**Prüfpunkt:** `ls -l /opt/kira/setup.sh` zeigt `-rwxr-xr-x`.

## Schritt 3 – Mit setup.sh einrichten

```bash
bash /opt/kira/setup.sh
```

**Oder im Browser** – dieselben Fragen als Seiten mit Erklärungen statt auf der Konsole:

```bash
bash /opt/kira/setup.sh --web          # auf dem Server; gibt einen Einmal-Code aus
ssh -L 8765:127.0.0.1:8765 <benutzer>@<server>   # auf dem eigenen Rechner, dann http://localhost:8765 öffnen
```

Ohne Tunnel, in einem Netz, dem man vertraut: `bash /opt/kira/setup.sh --web-lan`, dann
`http://<Adresse des Servers>:8765` (die Adresse, kein Name). Die Seite ist dann aus jedem Netz erreichbar, in dem der
Server steht, **ohne Verschlüsselung** – wer unterwegs mitlesen kann, liest die eingetippten Schlüssel und Geheimnisse.

Mit `--web` ist die Seite nur auf dem Server selbst erreichbar (127.0.0.1) – Schlüssel und Geheimnisse laufen also durch den
SSH-Tunnel, nie unverschlüsselt über das Netz. Die Schritte ausfüllen (Deutsch oder Englisch, Umschalter oben rechts; jedes Feld ist erklärt, weitere
Felder erscheinen, sobald ihr Schalter an ist), die Zusammenfassung prüfen, starten: Die Seite zeigt die Ausgabe von `setup.sh` und, falls es
abbricht, den Grund – Wert korrigieren und erneut starten. Im Browser nicht gefragt: externe Dienste mit eigenem
Virtual Key (danach in der Admin-Oberfläche unter „Zugänge und Budgets“ oder mit
`scripts/external-service.py` ergänzen). Der Assistent startet nur, solange KIRA noch nicht
eingerichtet ist; danach ändern die Admin-Oberfläche ([Admin-Oberfläche](../admin/README.md)) oder `setup.sh` die
Einstellungen.

Antworten für diesen Server:

| Frage | Antwort |
|---|---|
| Domain für KIRA | `kira.example.com` |
| Sprache von KIRA | `de` (oder `en`: Texte, Agenten, Hinweise und Berichte auf Englisch) |
| Nachrichten an Slack? | `ja`, wenn ihr einen Slack-Incoming-Webhook habt (aus Schritt 1; wird später gefragt), sonst `nein` |
| vorgeschalteter Reverse Proxy | `<PROXY-IP>` |
| vorgeschalteter Proxy holt die Zertifikate | `yes`, wenn der Proxy (z. B. nginx mit certbot) die Let's-Encrypt-Zertifikate hat – Caddy nutzt dann ein internes; `no` = Caddy holt eigene über HTTP-01 (der Proxy leitet `/.well-known/acme-challenge/` auf Port 80 weiter) |
| E-Mail-Adresse für Let's Encrypt | nur ohne Zertifikate vom Proxy: ein Postfach, das gelesen wird, z. B. `kira@example.com` (Ablaufwarnungen) |
| interne IP des Keycloak-Servers | `<KEYCLOAK-IP>` |
| Onyx / Bilder / Sprache | wie in Schritt 1 entschieden; Bildmodell `openai/gpt-image-2` (OpenAI) oder `azure/gpt-image-2` (Azure OpenAI, nach `azure/` der Deployment-Name); Sprachausgabe z. B. `gpt-4o-mini-tts`, die Standardstimme leer lassen (= `fable`) |
| Code-Interpreter? | wie in Schritt 1 entschieden; parallele Läufe leer = `4` |
| Dokumentensuche je Agent? | wie in Schritt 1 entschieden (nur mit Onyx angeboten); NAS-Adresse, Freigabe, Domäne, Konto und Passwort, weitere ausgeschlossene Ordner (leer), Bildmodell `yes` (Scans, Fotos, Handschrift – ohne es bleiben solche Seiten leer), dann `cloud` mit seinem Budget oder `local` mit der vLLM-Adresse von `kira-vision`, Download-Protokoll `yes` / leer = 90 Tage, Client-Secret von `kira-docs`; **beide Onyx-Schlüssel leer** – den mit Admin-Rechten für den Dokumenten-Sync und den für die Dokumentensuche (sie kommen in Schritt 8d) |
| Admin-Oberfläche? | wie in Schritt 1 entschieden; Domain (z. B. `admin.example.com`), erlaubte IPs der Admins, Keycloak-Gruppe ihrer Admins (z. B. `kirahub-admins` – eine eigene Gruppe, nicht `kira-admins`), Client-Secret von `kira-admin` |
| Produktseite? | wie in Schritt 1 entschieden; Domain der Seite (nicht die Domain von KIRA), Links zu Impressum und Datenschutzerklärung (leer = kein Link) |
| Privacy Guard? | wie in Schritt 1 entschieden; bei `yes`: Testbetrieb `no` und die vier vLLM-Adressen aus Schritt 1b, Modus `observe`, Slack-Zahlen `yes`; vLLM-API-Schlüssel leer = erzeugen. **Noch ohne GPU-Server:** Testbetrieb `yes` (antwortet wie im Echtbetrieb, das Modell des Agenten statt des lokalen; Modus `enforce`, um Ablehnungen und Hinweise zu sehen), die beiden Prüfmodelle (leer = Standard; `azure/<deployment>` fragt nach Endpunkt und Schlüssel), Budget je Tag/Monat; nach den API-Schlüsseln gefragt: eigener API-Schlüssel nur für die Prüfungen (`yes` = getrennte Kosten beim Anbieter, fragt nach dem Schlüssel) – Einzelheiten im Kapitel „Privacy Guard“, Abschnitt „Testbetrieb“ |
| Agenten je Keycloak-Gruppe beschränken? | `yes`, wenn die Gruppen in Keycloak eingerichtet sind – Mapper `groups`, Standardgruppe `kira-users-default` unter *Realm settings* → *User registration* → *Default groups* (Überblick, Abschnitt „Agenten je Keycloak-Gruppe“), sonst `no` |
| Wie lange gilt eine Anmeldung? | leer = `30d` (möglich `8h` bis `365d`) |
| Nachrichten je Nutzer und Minute | leer = `20` |
| Nutzungsbedingungen bei der ersten Anmeldung | wie in Schritt 1 entschieden – **vor Schritt 5** die Kontaktzeile in `/opt/kira/config/terms-of-use.md` ausfüllen und `setup.sh` erneut ausführen |
| Links zu Datenschutzerklärung / Hilfeseite | Intranet-Adressen aus Schritt 1, sonst leer |
| Expertenelemente ausblenden (MCP Server, Fork) | `yes` |
| Modus des Privacy Guard | leer = `observe` (damit beginnen, später `inform` oder `enforce`) |
| Strenge der Sicherheitsprüfung 1–10 (mit Privacy Guard) | `5` (lehnt Anfragen ab, die auf Gewalt, illegale Handlungen, sexuelle Inhalte, Selbstverletzung oder einen Jailbreak zielen; heikle, aber legitime Fragen zu Politik werden nur gezählt; Kapitel „Privacy Guard“) |
| Strenge der Datenschutzprüfung 1–10 (mit Privacy Guard) | `5` (drei verschiedene Angaben zusammen, z. B. Name, Adresse und Telefon; Kapitel „Privacy Guard“) |
| Fallback von Azure OpenAI zu OpenAI/Claude (nur mit Azure) | `no`, wenn Azure wegen der Datenregion gewählt wurde, sonst `yes` |
| Fallback-Modell für … (nur Modelle ohne Standard, z. B. ein Azure-Deployment mit eigenem Namen) | ein Modell eines anderen Anbieters, z. B. `anthropic/claude-sonnet-5-5`; leer = keins |
| Chats löschen nach / temporäre Chats | Frist aus Schritt 1 (z. B. `90d`) / leer = `24h` |
| Bereich „Kontextfenster“ | `no` |
| lange Chats zusammenfassen ab | leer = `100000` Token |
| Bifrost-Protokolle aufbewahren | leer = `90` Tage |
| größte Datei / Dateien je Nachricht / nur Office-Dateitypen | leer = `20` MB / leer = `10` / `yes` |
| Nutzerdaten / Chat-Inhalte in Bifrost | `no` / `no` (nur mit Wissen der Nutzer) |
| LAN-Sperre | `yes` |
| Domain für die LLM-API | `llm.example.com`, erlaubte IPs: `203.0.113.10 203.0.113.20` |
| Domain für die Bifrost-Weboberfläche | `bifrost.example.com`; erlaubte IPs: die Adressen der Admins (z. B. das Admin-Netz) |
| Anthropic- / OpenAI-API-Schlüssel | aus Schritt 1 – leer, wenn es diesen Anbieter nicht gibt |
| Azure-OpenAI-Endpunkt, Deployment-Namen, API-Schlüssel | aus Schritt 1 – Endpunkt leer = kein Azure OpenAI |
| Ersatzmodell für … | nur wenn ein Anbieter fehlt: für jedes genutzte Modell dieses Anbieters (Agenten, Modellgruppen eigener Agenten, Titel, Embeddings, Bilder, Sprache …) ein Modell eines verfügbaren Anbieters, z. B. `anthropic/claude-sonnet-5-5` oder `azure/<deployment>`; für Bilder, Sprache und Embeddings leer = Funktion aus |
| Name des externen Dienstes | ein Name je Dienst (z. B. `automation`, `crm`), dann sein bisheriger Schlüssel; leer = fertig |
| Budgets | aus Schritt 1 |
| Onyx: Schlüssel für KIRA | **leer** lassen (kommt in Schritt 7 – Onyx gibt es erst nach dem ersten Start) |
| Monitoring mit Uptime Kuma? | `ja` (oder `nein` – dann Container-Probleme nur an Slack, falls eingeschaltet) |
| Slack-Incoming-Webhook-URL | nur mit Slack: aus Schritt 1 |
| Push-URLs von Uptime Kuma | aus Schritt 1, interne IP von Uptime Kuma |
| Stacks jetzt starten? | `yes` |

`setup.sh` lädt die Images, startet bifrost → websearch → (codeinterpreter) → (onyx) → (docs) → kira → caddy und führt
den Self-Test aus. Beim ersten Start dauert das einige Minuten, mit Onyx bis zu 20 Minuten. Mit Privacy Guard baut es
zuerst Bifrost mit dem Plugin (weitere 5–15 Minuten), mit Code-Interpreter baut es diesen aus dem Quellcode (30 Minuten
oder mehr, nur beim ersten Mal und nach einem Versionswechsel).

**Prüfpunkt:** am Ende „Self-test: all OK.“ – abgesehen vom Hinweis zum Zertifikat, falls Let's Encrypt noch läuft. Bei
Fehlern zeigt der Self-Test für jeden Punkt den nächsten Befehl; siehe Abschnitt „Fehlersuche“ im Überblick.

## Schritt 4 – Keycloak anpassen

Keycloak-Admin (`https://id.example.com`) → Realm **kira** → Clients → **kira** → Einstellungen:

- **Valid redirect URIs:** `https://kira.example.com/oauth/openid/callback` ergänzen
- **Valid post logout redirect URIs:** `https://kira.example.com/login`
- Client scopes → `kira-dedicated` → Evaluate mit einem Testnutzer: Das **ID-Token** enthält `"roles": ["user"]` (oder
  `admin`) – sonst einen Mapper **User Client Role** hinzufügen (Client `kira`, Claim `roles`, zum ID-Token hinzufügen).
- Mit Agenten je Gruppe zusätzlich: Mapper **Group Membership** (`groups`, Full group path aus) und die Standardgruppe
  `kira-users-default` (Überblick, Abschnitt „Agenten je Keycloak-Gruppe“); Evaluate zeigt dann auch `"groups": [...]`.

**Prüfpunkt:** Evaluate zeigt `roles` (und mit Agenten je Gruppe `groups`) im ID-Token.

## Schritt 5 – Erste Anmeldung und Test

1. `https://kira.example.com` öffnen → Weiterleitung über Keycloak zu Microsoft 365 → zurück in KIRA.
2. Mit einem Konto aus `kira-admins` anmelden und die Rolle prüfen:
   ```bash
   . /opt/kira/env/mongodb.env; docker exec librechat-mongodb mongosh -u "$MONGO_INITDB_ROOT_USERNAME" \
     -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --quiet LibreChat \
     --eval 'db.users.find({}, {email: 1, role: 1, _id: 0}).toArray()'
   ```
   Erwartet: das Admin-Konto mit `role: 'ADMIN'`, alle anderen `USER` (mit Agenten je Gruppe: der Name ihrer Gruppe).
3. Agent **KIRA** wählen: „Welche Version hat LibreChat aktuell?“ → Antwort mit Quellen (Websuche).
4. Agent **Textwerkstatt**: ein PDF hochladen, „Fasse das Dokument zusammen“ → Antwort mit Zitat (Dokumentensuche).
5. In der Seitenleiste nach einem Wort aus dem ersten Chat suchen → der Chat wird gefunden (Chat-Suche).
6. Die Bifrost-Weboberfläche prüfen: `https://bifrost.example.com` von einer erlaubten IP (Rückfallweg: SSH-Tunnel
   `ssh -L 8080:127.0.0.1:8080 root@<host>`, dann `http://localhost:8080`) (Anmeldung:
   `grep ^BIFROST_ADMIN /opt/bifrost/env/bifrost.env`) → die Protokolle zeigen die Anfragen (mit Nutzer, falls
   eingeschaltet).

**Prüfpunkt:** alle sechs Punkte funktionieren.

## Schritt 6 – Bild-Agent (nur bei eingeschalteten Bildern)

```bash
/opt/kira/scripts/agent-builder.sh on
```

In KIRA (als Admin, etwa 1 Minute nach dem Befehl neu laden; Bezeichnungen können je Version leicht abweichen):
1. In der Seitenleiste **Agenten erstellen** öffnen (Roboter-Symbol) → einen neuen Agenten anlegen.
2. Name und Beschreibung wie `TITLE` und `DESCRIPTION` in `agents/40-images.env`, Anbieter **Bild-Agent**, Modell
   `anthropic/claude-haiku-5-5` (das Bild selbst kommt vom Bildmodell `IMAGE_MODEL`, egal welches Chat-Modell).
3. Anweisungen: den Text aus `/opt/kira/agents/40-images.md` einfügen.
4. **Werkzeuge hinzufügen** → **OpenAI Image Tools** → speichern.
5. **Teilen** → „Mit allen teilen“ (Betrachter) → speichern. Die **Agent-ID** (`agent_…`) kopieren.

```bash
nano /opt/kira/agents/40-images.env                    # AGENT_ID=agent_… eintragen
/opt/kira/scripts/agent-builder.sh off                 # Normalbetrieb, der Bild-Agent erscheint
```

**Prüfpunkt:** Bild-Agent: „Ein Leuchtturm im Sonnenuntergang, flacher Illustrationsstil“ → ein Bild erscheint.

**Optional – eigene Agenten:** Überblick, Abschnitt „Eigene Agenten (Builder und Modellgruppen)“ (Keycloak-Client
`kira-sync`, `BUILDER_GROUP` und Zeilen `builder.…` in `agents/groups.env`, dann `setup.sh`). Beim Bild-Agenten den
Endpunkt **Bild-Agent** wählen – `agent-builder.sh off` verschiebt ihn ohnehin dorthin.

## Schritt 7 – Onyx (nur bei eingeschaltetem Onyx)

1. `https://<onyx-domain>` von einer erlaubten IP (`ONYX_ALLOWED_IPS`) → sofort das erste Konto anlegen (wird Admin),
   dann in den Onyx-Admin-Einstellungen die Registrierung auf eingeladene Nutzer beschränken (Bezeichnung kann je
   Version abweichen).
2. **LLM:** Admin → Language Models → *Gateways & Routers* → **Bifrost** → Connect (oder *Custom Models* →
   OpenAI-kompatibel): Basis-URL `http://bifrost:8080/v1`, API-Schlüssel `grep ^VK_ONYX /opt/bifrost/env/bifrost.env`,
   Modell `anthropic/claude-sonnet-5-5` (schnelles Modell `anthropic/claude-haiku-5-5`).
3. **SharePoint:** In Entra eine App-Registrierung „KIRA Onyx“ mit der Anwendungsberechtigung **Sites.Selected**
   anlegen (Admin-Zustimmung), ein Client-Secret erzeugen; über Microsoft Graph der App **nur Lesezugriff auf die
   freigegebenen Sites** geben (z. B. Handbücher, Notizen, Dokumente). In Onyx: Connectors → SharePoint → Tenant-ID,
   Client-ID, Secret, Site-URLs → Indizierung starten.
4. **Schlüssel für KIRA:** Service Accounts (API-Schlüssel) brauchen einen Business-/Enterprise-Plan – in der Community
   Edition ein **Access Token** des Onyx-Admins nutzen: Settings → Accounts & Access → Access Tokens → neues Token,
   *Full access*, ohne Ablauf (oder 365 Tage, dann erneuern) → kopieren, dann:

```bash
bash /opt/kira/setup.sh                                # fragt nach dem Onyx-API-Schlüssel, Start mit „yes“
```

**Prüfpunkt** (mit den Dokumenten je Agent stattdessen: Schritt 8d)**:** Die Suche in Onyx findet ein Dokument; in KIRA
erscheint der Agent **Intranet** und beantwortet eine Frage zu einem eurer Dokumente mit einem Link darauf.

## Schritt 8 – Monitoring und externe Dienste prüfen

```bash
/opt/kira/scripts/monitor.sh && echo ok                # mit Uptime Kuma: Push „KIRA Container“ wird grün
/opt/kira/scripts/backup.sh                            # erstes Backup; mit Uptime Kuma: Push „KIRA Backup“ grün
/opt/kira/scripts/egress-firewall.sh status | head -3  # LAN-Sperre aktiv
```

Mit Uptime Kuma: dort die HTTP-Monitore anlegen: **„KIRA Web“** `https://kira.example.com/health` (Schlüsselwort `OK`) und
**„KIRA LLM API“** `https://llm.example.com/v1/models` (akzeptierter Status 403). Je externem Dienst einen Workflow
auslösen – er läuft mit seinem Virtual Key und ist in der Bifrost-Weboberfläche unter Logs mit dem Namen des Dienstes
sichtbar.

**Prüfpunkt:** alle Monitore grün, Workflows der externen Dienste erfolgreich.

## Schritt 8b – Privacy Guard (nur wenn eingeschaltet)

```bash
bash /opt/kira/scripts/self-test.sh --request          # Abschnitt „Privacy guard“: Plugin, vier vLLM, Test-IBAN
docker logs bifrost 2>&1 | grep 'privacy-guard mode=' | tail -5
```

In KIRA: „Schreib eine Mahnung an Herrn Max Müller, IBAN DE89 3704 0044 0532 0130 00“ – im Modus `observe` kommt die
Antwort wie gewohnt von Claude, und das Protokoll zeigt `decision=local`; im Modus `inform` antwortet Claude, und die
Antwort beginnt mit „ℹ️ **Hinweis zum Datenschutz:** …“; im Modus `enforce` beginnt sie mit „🔒 **Lokal beantwortet:** …“
(im Testbetrieb derselbe Hinweis, die Antwort kommt vom Modell des Agenten) – alle Modi: Kapitel „Privacy Guard“,
Abschnitt „Die Modi im Überblick“. Nach ein bis zwei Wochen: `scripts/privacy-report.sh`, dann `GUARD_MODE=inform` oder
`enforce` in `env/setup.env` und erneut `setup.sh`.

**Prüfpunkt:** Self-Test-Abschnitt „Privacy guard“ alles OK, die Test-IBAN wird erkannt.

## Schritt 8c – Code-Interpreter (nur wenn eingeschaltet)

```bash
bash /opt/codeinterpreter/codeapi.sh ps                 # alle Dienste „Up“, codeapi-sandbox „healthy“
bash /opt/kira/scripts/self-test.sh                     # Abschnitt „Code interpreter“: ein Python-Lauf schreibt eine .docx
```

In KIRA (Agent **KIRA**):
1. „Erstelle eine Word-Datei mit einer Einladung zum Sommerfest am 3. Juli“ → die `.docx` erscheint im Chat; anklicken
   → Vorschau in der Seitenleiste, Download funktioniert.
2. „Erstelle eine Excel-Tabelle mit den Monaten 2027 und einer Summenzeile“ → `.xlsx` mit Formeln.
3. Eine CSV hochladen, „Zeichne ein Diagramm der Werte“ → Diagramm im Chat.

**Prüfpunkt:** Self-Test-Abschnitt „Code interpreter“ OK, alle drei Dateien lassen sich öffnen.

## Schritt 8d – Dokumente je Agent (nur wenn eingeschaltet)

1. Ein Schlüssel mit Admin-Rechten für den Dokumenten-Sync: das Access Token aus Schritt 7 (Full access des Admins) oder
   ein zweites; mit Business/Enterprise ein Service Account mit der Gruppe Admin. Dann `bash /opt/kira/setup.sh` – es
   fragt danach und nach dem Such-Schlüssel (leer = der Schlüssel von LibreChat), Start mit `yes`.
2. Prüfungen:

```bash
docker exec docs-sync python -m kiradocs.sync --check      # NAS lesbar, Ordner writing/intranet/… „ok“
docker exec docs-sync python -m kiradocs.sync --estimate   # Seiten/Bilder für das Bildmodell (Kostenschätzung)
docker logs -f docs-sync                                   # erster Durchlauf – „indexed (…)“ je Datei
bash /opt/kira/scripts/self-test.sh                        # Abschnitt „Documents“
```

3. In KIRA (Agent **Textwerkstatt**): nach einem der Dokumente in `writing` fragen → die Antwort nennt die Quelle als
   Link; anklicken → Keycloak-Anmeldung (meist ohne Eingabe) → die Datei öffnet sich oder wird heruntergeladen. Mit einem
   Nutzer, der den Agenten nicht sieht, antwortet der Link „Nicht gefunden“.
4. Vorlagen: „Schreib dem Betrieb Müller eine Erinnerung als Brief“ – der Vorlagen-Skill ist nach dem nächtlichen
   Neustart aktiv, sofort mit `bash /opt/kira/scripts/templates-reload.sh`.

**Prüfpunkt:** Self-Test-Abschnitt „Documents“ OK, Quellenlink und Download funktionieren, der Vorlagenbrief erscheint
als `.docx`.

## Schritt 8e – Admin-Oberfläche und Produktseite (nur wenn eingeschaltet)

1. **Admin-Oberfläche:** `https://<Admin-Domain>` von einer erlaubten Adresse öffnen → Keycloak-Anmeldung → der
   Überblick. Der Zustand des Servers erscheint nach höchstens zwei Minuten (der Sammler läuft per Cron). Einen
   Agententext ändern, die Unterschiede prüfen, bestätigen – unter „Änderungen“ ist er nach etwa einer Minute angewendet.
2. **Produktseite:** `https://<Domain der Seite>` und `/en/` öffnen; „Anmelden“ führt zu KIRA. Ohne Link zum Impressum
   warnt `setup.sh` – ihn nachtragen (`SITE_IMPRINT_URL`), bevor die Seite öffentlich wird.

```bash
docker logs --tail 20 admin-login                          # Anmeldungen der Admin-Oberfläche
journalctl -t kira-admin-apply -n 20                       # Änderungen, die der Server angewendet hat
curl -sI https://<Domain der Seite> | grep -i content-security-policy   # default-src 'none' …
```

**Prüfpunkt:** Die Admin-Oberfläche zeigt den Systemzustand und wendet eine Änderung an; die Produktseite antwortet in
beiden Sprachen, und ihr „Anmelden“ öffnet KIRA.

## Schritt 9 – Abschluss

- [ ] Die Anmeldung von außen prüfen: `python3 -I /opt/kira/scripts/login-check.py` – kein `FAIL`; danach die Punkte,
      die in Keycloak von Hand zu prüfen sind ([Sicherheit](SECURITY.md), Abschnitt „Anmeldung prüfen“).
- [ ] Kurze Nachricht an die Testnutzer: Adresse `https://kira.example.com`, Anmeldung mit dem gewohnten Konto.
