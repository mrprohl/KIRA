"""Shared helpers of the KIRA admin interface: configuration, language, time, pseudonyms."""
import datetime
import hashlib
import hmac
import logging
import os
import re
import threading
import zoneinfo

# KIRA_LANGUAGE (from env/setup.env via setup.sh): language of the interface unless the admin chose another one
# (switch at the top right, cookie kira_lang). Every request runs in its own thread – the choice is kept per thread.
DEFAULT_LANG = os.environ.get("KIRA_LANGUAGE", "de") if os.environ.get("KIRA_LANGUAGE") in ("de", "en") else "de"
_REQUEST = threading.local()


def lang():
    return getattr(_REQUEST, "lang", None) or DEFAULT_LANG


def set_lang(value):
    """Language of this request: 'de', 'en' or anything else for the language of KIRA."""
    _REQUEST.lang = value if value in ("de", "en") else None


def tr(de, en):
    """The text in the language of this request."""
    return en if lang() == "en" else de


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise SystemExit(f"{name} is not set")
    return value


def setup_logging(name):
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s " + name + ": %(message)s")
    return logging.getLogger(name)


try:
    TZ = zoneinfo.ZoneInfo(os.environ.get("KIRA_TZ") or "Europe/Berlin")
except (zoneinfo.ZoneInfoNotFoundError, ValueError):
    TZ = zoneinfo.ZoneInfo("UTC")
UTC = datetime.timezone.utc


def now():
    return datetime.datetime.now(UTC)


def local(ts):
    """Aware or naive (UTC) datetime in the time zone of KIRA."""
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(TZ)


def fmt_dt(ts, seconds=False):
    ts = local(ts)
    if ts is None:
        return "–"
    if lang() == "en":
        return ts.strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")
    return ts.strftime("%d.%m.%Y %H:%M:%S" if seconds else "%d.%m.%Y %H:%M")


def fmt_day(day):
    """'2026-11-29' or a date as a short day label."""
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    return day.strftime("%m-%d") if lang() == "en" else day.strftime("%d.%m.")


def fmt_num(value, digits=0):
    """Number in the format of the language (de: 1.234,56 – en: 1,234.56)."""
    if value is None:
        return "–"
    text = f"{value:,.{digits}f}"
    if lang() == "en":
        return text
    return text.replace(",", " ").replace(".", ",").replace(" ", ".")


def fmt_usd(value):
    return fmt_num(value or 0, 2) + " $"


def parse_ts(text):
    """ISO time stamp (also with Z or nanoseconds, as Docker writes them) → aware datetime, None if unreadable."""
    if not text:
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(text).strip().replace("Z", "+00:00"))   # nanoseconds → microseconds
    try:
        ts = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


class Pseudonyms:
    """Stable pseudonym per person (HMAC of the e-mail address with a secret of this installation)."""

    def __init__(self, secret):
        self.secret = secret.encode()

    def of(self, email):
        if not email:
            return tr("unbekannt", "unknown")
        digest = hmac.new(self.secret, email.strip().lower().encode(), hashlib.sha256).hexdigest()
        return tr("Person", "Person") + "-" + digest[:8]
