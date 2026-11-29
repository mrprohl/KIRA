#!/usr/bin/env python3
# ============================================================================
# agent-icon.py – draws the icon of an agent from its title with a language model, in the layout of the icons of
# the package: a rounded tile with a colour gradient, a white pictogram, details in the dark tone of the tile.
#
#   python3 -I /opt/kira/scripts/agent-icon.py <NN-name> "<title>" ["<description>"]     writes agents/<NN-name>.svg
#   python3 -I /opt/kira/scripts/agent-icon.py --check <file.svg>                         is this an icon this script accepts?
#
# The admin interface uses it (admin-apply.py, operation "icon"). The model only supplies the pictogram: what it
# answers is read as data, never trusted. Kept are only simple shapes (path, circle, rect, ellipse, line, polyline,
# polygon) with numbers, white or the accent colour – no script, style, link, text, image or foreign address can get
# into the file. Tile, gradient and colours come from this script; the colour is chosen from the file name, so an
# agent keeps its colour when the icon is drawn again.
#
# Model: ICON_MODEL in env/setup.env (admin interface: Settings → Functions), otherwise ICON_MODEL_DEFAULT in
# kira/models.env. The request goes through Bifrost with the key of KIRA (costs count towards KIRA's budget) – sent from
# inside the LibreChat container, the way KIRA itself reaches Bifrost. With the privacy guard it is checked like a chat.
# Python standard library only.
# ============================================================================
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

KIRA = os.environ.get("KIRA_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STEM = re.compile(r"\d{2}-[a-z0-9][a-z0-9-]{0,40}")
TEXT = re.compile(r'[^"$`\\\r\n<>]{1,300}')
# light and dark tone of the tile, accent for details on white – the first three are the colours of the package's icons
PALETTES = [("#7378e8", "#3f43b3", "#4f53c6"), ("#34c08f", "#0b6e50", "#12805d"), ("#f0b54a", "#b06f0c", "#c47f14"),
            ("#5aa9f0", "#1c5fb0", "#2470c8"), ("#ef7f8e", "#b3304a", "#c9405a"), ("#b48cf0", "#6a3fb8", "#7c4fd0"),
            ("#4cc4d0", "#12798a", "#178a9c"), ("#f0935a", "#b3541c", "#c96424")]
SHAPES = {"path", "circle", "rect", "ellipse", "line", "polyline", "polygon"}
NUMBER = re.compile(r"-?\d{1,3}(\.\d{1,3})?")
NUMERIC = {"cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "width", "height", "stroke-width",
           "opacity", "fill-opacity", "stroke-opacity"}
OTHER = {"d": re.compile(r"[MmLlHhVvCcSsQqTtAaZz0-9eE.,\s+-]{1,2500}"), "points": re.compile(r"[0-9.,\s-]{1,1500}"),
         "stroke-linecap": re.compile(r"round|butt|square"), "stroke-linejoin": re.compile(r"round|miter|bevel"),
         "fill-rule": re.compile(r"evenodd|nonzero")}
WHITE = {"#fff", "#ffffff", "white"}
MAX_SHAPES, MAX_BYTES = 24, 6000


class Refused(Exception):
    """The answer of the model is no usable pictogram."""


def die(text):
    sys.exit(f"agent-icon.py: {text}")


def env_file(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r'^([A-Z0-9_]+)="?([^"\n]*)"?\s*$', line)
            if m:
                out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def model():
    own = env_file(os.path.join(KIRA, "env", "setup.env")).get("ICON_MODEL")
    return (own or env_file(os.path.join(KIRA, "env", "models.env")).get("ICON_MODEL_DEFAULT")
            or env_file(os.path.join(KIRA, "models.env")).get("ICON_MODEL_DEFAULT") or "")


def palette(stem):
    return PALETTES[int(hashlib.sha256(stem.encode()).hexdigest(), 16) % len(PALETTES)]


def colour(value, accent):
    value = value.strip().lower()
    if value in WHITE:
        return "#fff"
    if value in ("accent", "currentcolor", accent):
        return accent
    if value == "none":
        return "none"
    return None


def shapes(answer, accent):
    """The shapes of the model's answer as a list of (tag, {attribute: value}) – only what the rules above allow."""
    text = re.sub(r"```[a-z]*", "", answer or "")
    start, end = text.find("<"), text.rfind(">")
    if start < 0 or end <= start:
        raise Refused("the answer contains no shapes")
    text = text[start:end + 1]
    if len(text) > 20000 or "<!" in text or "<?" in text or "&" in text:
        raise Refused("the answer contains more than plain shapes")
    try:
        root = ET.fromstring(f"<g>{text}</g>")           # noqa: S314 – no DTD or entity can be in the text (checked above)
    except ET.ParseError:
        raise Refused("the answer is not well-formed") from None
    out = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag not in SHAPES:
            continue                                      # svg, g and anything else: only their shapes are looked at
        attrs = {}
        for name, value in node.attrib.items():
            name = name.rsplit("}", 1)[-1]
            if name in NUMERIC and NUMBER.fullmatch(value.strip()):
                attrs[name] = value.strip()
            elif name in OTHER and OTHER[name].fullmatch(value.strip()):
                attrs[name] = " ".join(value.split())
            elif name in ("fill", "stroke") and colour(value, accent):
                attrs[name] = colour(value, accent)
        if tag == "path" and "d" not in attrs or tag in ("polyline", "polygon") and "points" not in attrs:
            continue
        if "fill" not in attrs and "stroke" not in attrs:
            attrs["fill"] = "#fff"
        if "stroke" in attrs and "fill" not in attrs:
            attrs["fill"] = "none"
        out.append((tag, attrs))
    if not out:
        raise Refused("the answer contains no usable shape")
    if len(out) > MAX_SHAPES:
        raise Refused("the answer contains too many shapes")
    return out


def build(stem, answer):
    """The finished icon file (bytes) from the answer of the model."""
    light, dark, accent = palette(stem)
    body = "".join("<" + tag + "".join(f' {k}="{v}"' for k, v in attrs.items()) + "/>" for tag, attrs in shapes(answer, accent))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
           f'<stop offset="0" stop-color="{light}"/><stop offset="1" stop-color="{dark}"/></linearGradient></defs>'
           f'<rect width="64" height="64" rx="14" fill="url(#g)"/>{body}</svg>\n').encode()
    if len(svg) > MAX_BYTES:
        raise Refused("the pictogram is too large")
    return svg


TEMPLATE = re.compile(r'<svg xmlns="http://www\.w3\.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                      r'<stop offset="0" stop-color="(#[0-9a-f]{6})"/><stop offset="1" stop-color="(#[0-9a-f]{6})"/></linearGradient></defs>'
                      r'<rect width="64" height="64" rx="14" fill="url\(#g\)"/>(.*)</svg>\n?', re.S)


def check(data):
    """True if data is an icon exactly as build() writes it (any palette of this script)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    m = TEMPLATE.fullmatch(text)
    if not m or len(data) > MAX_BYTES:
        return False
    pal = next((p for p in PALETTES if p[:2] == m.group(1, 2)), None)
    if not pal:
        return False
    try:
        again = "".join("<" + tag + "".join(f' {k}="{v}"' for k, v in attrs.items()) + "/>" for tag, attrs in shapes(m.group(3), pal[2]))
    except Refused:
        return False
    return again == m.group(3)


def prompt(title, description):
    return f"""You draw the pictogram of an app icon. The background tile (64×64, rounded, coloured) is already there –
you only supply the pictogram on top of it.

It stands for an AI assistant called "{title}"{f' – {description}' if description else ''}.

Rules:
- Only these SVG elements: path, circle, rect, ellipse, line, polyline, polygon. No text, no letters, no other element.
- Canvas 0..64 in both directions; keep everything within 12..52. Whole numbers or one decimal.
- Main shapes: fill="#fff". Details that lie on a white shape: fill="accent" or stroke="accent".
- Lines: stroke-width 3 to 3.5, stroke-linecap="round", stroke-linejoin="round", fill="none".
- Simple and bold, recognisable at 24 pixels: one clear object, at most 8 elements.
- Answer with the SVG elements only – no explanation, no code fence, no <svg> around them.

Two examples of the style.
Code: <rect x="11" y="14" width="42" height="36" rx="6" fill="#fff"/><path d="M25 25l-7 7 7 7M39 25l7 7-7 7M35 22l-6 20" stroke="accent" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
Writing: <path d="M43 11.5l9.5 9.5-26 26-12 3 3-12z" fill="#fff"/><path d="M37.5 17l9.5 9.5" stroke="accent" stroke-width="3" stroke-linecap="round" fill="none"/><path d="M32 52h18" stroke="#fff" stroke-width="3.5" stroke-linecap="round" fill="none"/>"""


NODE = """
const [url, token, body] = process.argv.slice(1);
fetch(url, { method: "POST", headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" }, body,
             signal: AbortSignal.timeout(90000) })
  .then(async r => { process.stdout.write(JSON.stringify({ status: r.status, text: await r.text() })); })
  .catch(e => { process.stdout.write(JSON.stringify({ status: 0, text: String(e.cause && e.cause.code || e.message) })); });
"""


def ask(body):
    """POST /v1/chat/completions at Bifrost → (status, text). KIRA_ICON_URL (tests): directly; otherwise from inside the
    LibreChat container, which is the one that reaches Bifrost in operation."""
    key = env_file(os.path.join(KIRA, "env", "librechat.env")).get("BIFROST_API_KEY", "")
    direct = os.environ.get("KIRA_ICON_URL")
    if direct:
        req = urllib.request.Request(direct, data=body.encode(), headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as res:        # noqa: S310 – address from the environment of a test
                return res.status, res.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as err:
            return 0, str(err)
    if not key:
        raise Refused("BIFROST_API_KEY is missing in env/librechat.env")
    try:
        res = subprocess.run(["docker", "exec", "-i", "librechat", "node", "-e", NODE, "http://bifrost:8080/v1/chat/completions", key, body],  # noqa: S603,S607
                             capture_output=True, text=True, timeout=120, check=False)
        out = json.loads(res.stdout)
        return int(out["status"]), str(out["text"])
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
        raise Refused("Bifrost could not be reached from the LibreChat container (is KIRA running?)") from None


def generate(stem, title, description=""):
    """The icon file (bytes) for an agent; Refused with the reason if the model gives no usable answer."""
    if not STEM.fullmatch(stem) or not TEXT.fullmatch(title) or (description and not TEXT.fullmatch(description)):
        raise Refused("file name, title or description have a form that is not allowed")
    name = model()
    if not re.fullmatch(r"[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise Refused("no model for icons: set ICON_MODEL (Settings → Functions) or ICON_MODEL_DEFAULT in kira/models.env")
    body = json.dumps({"model": name, "max_tokens": 1500, "messages": [{"role": "user", "content": prompt(title, description)}]})
    last = "no answer"
    for _ in range(2):                                   # a second try if the first answer is no usable pictogram
        status, text = ask(body)
        if status != 200:
            raise Refused(f"the model {name} answered with HTTP {status}: {' '.join(text.split())[:200]}")
        try:
            answer = json.loads(text)["choices"][0]["message"]["content"]
            return build(stem, answer if isinstance(answer, str) else "")
        except (ValueError, KeyError, IndexError, TypeError):
            last = "the answer of the model has an unexpected form"
        except Refused as err:
            last = str(err)
    raise Refused(f"{name}: {last}")


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--check":
        ok = check(open(args[1], "rb").read())
        print("ok" if ok else "not an icon as this script writes it")
        sys.exit(0 if ok else 1)
    if len(args) not in (2, 3):
        sys.exit('usage: agent-icon.py <NN-name> "<title>" ["<description>"]   |   agent-icon.py --check <file.svg>')
    try:
        data = generate(args[0], args[1], args[2] if len(args) == 3 else "")
    except Refused as err:
        die(str(err))
    path = os.path.join(KIRA, "agents", args[0] + ".svg")
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, 0o644)
    print(f"{path} written ({len(data)} bytes, model {model()}). Set ICON={args[0]}.svg in the agent file and run setup.sh.")


if __name__ == "__main__":
    main()
