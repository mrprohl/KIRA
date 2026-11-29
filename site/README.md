# Product page

An optional public page that presents KIRAhub, in German (`/`) and English (`/en/`). Its "Log in" button leads to
KIRA; the page itself has no login, no form and no account. Caddy serves it as static files on a domain of its own.

| Path | Content |
|---|---|
| `src/index.html`, `src/en/index.html` | the page in German and English |
| `src/assets/` | style sheet, logo and icon – everything the page loads comes from here |
| `/opt/site/public/` | what Caddy serves; built from `src/` by `setup.sh` (`kira/scripts/site-build.py`), not in the package |

## Switching it on

`setup.sh` (or the settings of the admin interface, section "Product page") asks:

| Setting | Meaning |
|---|---|
| `SITE_ENABLED` | `true` = build the page and add the site `sites/site.caddy` to Caddy |
| `SITE_DOMAIN` | domain of the page, e.g. `example.com`. It must differ from `KIRA_DOMAIN` – KIRA then runs e.g. on `chat.example.com` |
| `SITE_IMPRINT_URL` | optional link "Imprint" at the bottom; address with `https://`. Without it there is no link, and `setup.sh` warns |
| `SITE_PRIVACY_URL` | optional link "Privacy policy" (of the website, not of KIRA) |
| `SITE_REPO_URL` | not asked. Target of the links to the source code (default: the public repository) |

DNS: the domain points to this server or to the upstream proxy, like the domain of KIRA. With an upstream proxy that
holds the certificates, add the domain there.

A public website usually needs an imprint and a privacy policy; which rules apply to you is a question for your legal
department, not for this package.

### Moving KIRA to another domain

If the page is to use the domain KIRA has had so far: set `KIRA_DOMAIN` in `/opt/kira/env/setup.env` to the new domain
(e.g. `chat.example.com`), set `SITE_DOMAIN`, run `bash /opt/kira/setup.sh`. Then in Keycloak replace the redirect
URIs of the clients `kira` (`https://<new domain>/oauth/openid/callback`, post logout `https://<new domain>/login`)
and, with documents per agent, `kira-docs` (`https://<new domain>/dokumente/oauth2/callback`). Users have to log in
again; links to old chats with the old domain no longer work.

## Changing the texts

Edit the files in `/opt/site/src` and run `bash /opt/kira/setup.sh` – it builds the page again. A new package
overwrites `src/`: keep your own version elsewhere and copy it back after an update. Placeholders in the HTML files:
`{{CHAT_URL}}`, `{{REPO_URL}}`, `{{IMPRINT_URL}}`, `{{PRIVACY_URL}}`; `<!--if:NAME-->…<!--end-->` stays only if `NAME` is
set. The values are checked (`https://` only) and escaped. Keep the page static: the policy below blocks every script
and every inline style, and `tests/site/test_site.py` fails if the page contains one.

## Security

The page is the public front door, so it does as little as possible:

- **Nothing to attack behind it:** static files, no script, no form, no cookie, no database, no container of its own.
  Caddy answers `GET` and `HEAD` only (everything else: 405) and serves no dot files.
- **Headers:** `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none';
  form-action 'none'; frame-ancestors 'none'` – no script can run even if one got into the page, nothing is loaded
  from elsewhere, the page cannot be framed (clickjacking). Plus HSTS, `nosniff`, `Referrer-Policy: no-referrer`,
  a `Permissions-Policy` without camera, microphone or location, and no `Server` header.
- **The login is not here:** "Log in" is a plain link to `https://<KIRA_DOMAIN>`, written when the page is built – no
  redirect parameter anyone could bend. The login itself happens at Keycloak ([SECURITY.md](../kira/SECURITY.md),
  section "Login check").
- **No tracking:** no analytics, no fonts or scripts from other servers. Caddy writes no access log either – only
  start messages and errors (`docker logs caddy`); requests are logged by an upstream proxy, if there is one.

Check it from the outside, together with the login: `python3 -I /opt/kira/scripts/login-check.py`.
