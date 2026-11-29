# Produktseite (optional)

Eine öffentliche Seite, die KIRAhub vorstellt, auf Deutsch (`/`) und Englisch (`/en/`). Ihr Knopf „Anmelden“ führt zu
KIRA; die Seite selbst hat keine Anmeldung, kein Formular und kein Konto. Caddy liefert sie als statische Dateien auf
einer eigenen Domain aus.

| Pfad | Inhalt |
|---|---|
| `src/index.html`, `src/en/index.html` | die Seite auf Deutsch und Englisch |
| `src/assets/` | Stylesheet, Logo und Symbol – alles, was die Seite lädt, kommt von hier |
| `/opt/site/public/` | was Caddy ausliefert; `setup.sh` baut es aus `src/` (`kira/scripts/site-build.py`), nicht im Paket |

## Einschalten

`setup.sh` (oder die Einstellungen der Admin-Oberfläche, Abschnitt „Produktseite“) fragt:

| Einstellung | Bedeutung |
|---|---|
| `SITE_ENABLED` | `true` = die Seite bauen und Caddy die Site `sites/site.caddy` geben |
| `SITE_DOMAIN` | Domain der Seite, z. B. `example.com`. Sie muss sich von `KIRA_DOMAIN` unterscheiden – KIRA läuft dann z. B. auf `chat.example.com` |
| `SITE_IMPRINT_URL` | optionaler Link „Impressum“ unten auf der Seite; Adresse mit `https://`. Ohne ihn gibt es keinen Link, und `setup.sh` warnt |
| `SITE_PRIVACY_URL` | optionaler Link „Datenschutz“ (der Website, nicht von KIRA) |
| `SITE_REPO_URL` | nicht gefragt. Ziel der Links zum Quellcode (Vorgabe: das öffentliche Repository) |

DNS: Die Domain zeigt auf diesen Server oder auf den vorgeschalteten Proxy, wie die Domain von KIRA. Hält ein
vorgeschalteter Proxy die Zertifikate, kommt die Domain auch dort dazu.

Eine öffentliche Website braucht in der Regel ein Impressum und eine Datenschutzerklärung; welche Regeln für Sie
gelten, klärt die Rechtsabteilung, nicht dieses Paket.

### KIRA auf eine andere Domain umziehen

Soll die Seite die Domain bekommen, die bisher KIRA hatte: `KIRA_DOMAIN` in `/opt/kira/env/setup.env` auf die neue
Domain setzen (z. B. `chat.example.com`), `SITE_DOMAIN` setzen, `bash /opt/kira/setup.sh` ausführen. Danach in Keycloak
die Redirect-URIs der Clients `kira` (`https://<neue Domain>/oauth/openid/callback`, Post-Logout
`https://<neue Domain>/login`) und, mit Dokumenten je Agent, `kira-docs`
(`https://<neue Domain>/dokumente/oauth2/callback`) ersetzen. Die Nutzer melden sich neu an; Links auf alte Chats mit
der alten Domain funktionieren nicht mehr.

## Texte ändern

Die Dateien in `/opt/site/src` bearbeiten und `bash /opt/kira/setup.sh` ausführen – es baut die Seite neu. Ein neues
Paket überschreibt `src/`: die eigene Fassung woanders aufbewahren und nach einem Update zurückkopieren. Platzhalter in
den HTML-Dateien: `{{CHAT_URL}}`, `{{REPO_URL}}`, `{{IMPRINT_URL}}`, `{{PRIVACY_URL}}`; `<!--if:NAME-->…<!--end-->`
bleibt nur stehen, wenn `NAME` gesetzt ist. Die Werte werden geprüft (nur `https://`) und maskiert. Die Seite muss
statisch bleiben: Die Richtlinie unten blockiert jedes Skript und jeden Inline-Stil, und `tests/site/test_site.py`
schlägt fehl, wenn die Seite eines enthält.

## Sicherheit

Die Seite ist die öffentliche Eingangstür, also tut sie so wenig wie möglich:

- **Nichts dahinter, das man angreifen könnte:** statische Dateien, kein Skript, kein Formular, kein Cookie, keine
  Datenbank, kein eigener Container. Caddy beantwortet nur `GET` und `HEAD` (alles andere: 405) und liefert keine
  Punkt-Dateien aus.
- **Header:** `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none';
  form-action 'none'; frame-ancestors 'none'` – kein Skript kann laufen, selbst wenn eines in die Seite geriete,
  nichts wird von woanders geladen, die Seite lässt sich nicht in einen Rahmen einbetten (Clickjacking). Dazu HSTS,
  `nosniff`, `Referrer-Policy: no-referrer`, eine `Permissions-Policy` ohne Kamera, Mikrofon und Standort und kein
  `Server`-Header.
- **Die Anmeldung liegt nicht hier:** „Anmelden“ ist ein einfacher Link auf `https://<KIRA_DOMAIN>`, der beim Bauen
  der Seite geschrieben wird – kein Weiterleitungs-Parameter, den jemand verbiegen könnte. Die Anmeldung selbst
  läuft bei Keycloak ([Sicherheit](../kira/SECURITY.md), Abschnitt „Anmeldung prüfen“).
- **Kein Tracking:** keine Analyse, keine Schriften oder Skripte von fremden Servern. Caddy schreibt auch kein
  Zugriffsprotokoll – nur Startmeldungen und Fehler (`docker logs caddy`); Anfragen protokolliert ein vorgeschalteter
  Proxy, falls es einen gibt.

Von außen prüfen, zusammen mit der Anmeldung: `python3 -I /opt/kira/scripts/login-check.py`.
