#!/usr/bin/env python3
"""
build-pdf.py – the German documentation (docs-de/) as one PDF with cover, table of contents and page numbers.

    python3 docs-de/build-pdf.py [output.pdf]        (default: docs-de/KIRA-Dokumentation-de.pdf, not in git)

Needs: pip install markdown pypdf playwright && playwright install chromium; fonts Inter, Noto Color Emoji,
DejaVu (Debian/Ubuntu: fonts-inter fonts-noto-color-emoji fonts-dejavu). Images from kira/docs/. Renders twice: the
first pass finds the page of every chapter for the table of contents. The chapters are listed in CHAPTERS – a new
German file is added there.
"""
import asyncio
import base64
import datetime
import html
import pathlib
import re
import sys
import tempfile

import markdown
from playwright.async_api import async_playwright
from pypdf import PdfReader

S = pathlib.Path(__file__).resolve().parent
DE = S
IMG = S.parent / "kira" / "docs"
OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else S / "KIRA-Dokumentation-de.pdf")

CHAPTERS = [
    ("README.md", "ch-ueberblick-repo"),
    ("kira/README.md", "ch-kira"),
    ("kira/INSTALL.md", "ch-install"),
    ("kira/NETWORK.md", "ch-network"),
    ("kira/SECURITY.md", "ch-security"),
    ("kira/PRIVACY-GUARD.md", "ch-guard"),
    ("vllm/README.md", "ch-vllm"),
    ("codeinterpreter/README.md", "ch-code"),
    ("docs/README.md", "ch-docs"),
    ("admin/README.md", "ch-admin"),
    ("site/README.md", "ch-site"),
    ("kira/agents/README.md", "ch-agents"),
    ("kira/UPDATING.md", "ch-updating"),
]
LINKMAP = {p: a for p, a in CHAPTERS}


def img_uri(name):
    p = IMG / pathlib.Path(name).name
    mime = "image/svg+xml" if p.suffix == ".svg" else "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def render(path, anchor):
    src = (DE / path).read_text(encoding="utf-8")
    src = re.sub(r"!\[([^\]]*)\]\((docs/[^)]+)\)", lambda m: f"![{m.group(1)}]({img_uri(m.group(2))})", src)

    def link(m):
        text, target = m.group(1), m.group(2)
        for p, a in LINKMAP.items():
            if target == p or target.endswith("/" + p):
                return f"[{text}](#{a})"
        return m.group(0)
    src = re.sub(r"(?<!!)\[([^\]]+)\]\(([^)#]+\.md)\)", link, src)
    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"],
                           extension_configs={"toc": {"slugify": lambda v, s: anchor + "-" + markdown.extensions.toc.slugify(v, s)}})
    body = md.convert(src)
    body = re.sub(r'(<h2 id="[^"]+">Architektur</h2>)\s*<p><img alt="(Architektur[^"]*)" src="([^"]+)" /></p>',
                  r'<div class="wide">\1<img alt="\2" src="\3" /><p class="cap">\2</p></div>', body)
    body = body.replace("<li>[ ] ", "<li>☐ ")          # check lists (- [ ] …) as boxes
    toc = [t for t in md.toc_tokens]
    body = body.replace("<h1 ", f'<h1 class="chapter" data-ch="{anchor}" ', 1)
    return f'<section class="chapter" id="{anchor}">{body}</section>', toc


def build_html(pages):
    parts, toc_rows = [], []
    for i, (path, anchor) in enumerate(CHAPTERS, 1):
        sec, toc = render(path, anchor)
        parts.append(sec)
        h1 = toc[0]
        pg = pages.get(anchor, "")
        toc_rows.append(f'<li class="t1"><a href="#{anchor}"><span class="n">{i}</span>{html.escape(h1["name"])}<span class="pg">{pg}</span></a></li>')
        for h2 in h1["children"]:
            pg = pages.get(h2["id"], "")
            toc_rows.append(f'<li class="t2"><a href="#{h2["id"]}">{html.escape(h2["name"])}<span class="pg">{pg}</span></a></li>')
    today = datetime.date.today().strftime("%d.%m.%Y")
    css = (S / "pdf.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8"><title>KIRAhub – Dokumentation</title>
<style>{css}</style></head><body>
<section class="cover">
  <div class="brand"><span class="name">KIRA</span><span class="hub">hub</span></div>
  <h1 class="cover-title">Dokumentation</h1>
  <p class="cover-sub">Installation, Betrieb, Sicherheit, Privacy Guard, Dokumente, Agenten und Updates</p>
  <p class="cover-meta">Deutsche Fassung der öffentlichen Dokumentation (github.com/mrprohl/KIRA)<br>Stand: {today}</p>
  <p class="cover-note">Übersetzung aus dem Englischen. Maßgeblich bleiben die englischen Anleitungen im Repository.
  Befehle, Variablen und Dateinamen sind unverändert.</p>
</section>
<section class="toc"><h2 class="toc-h">Inhalt</h2><ul>{''.join(toc_rows)}</ul></section>
{''.join(parts)}
</body></html>"""


FOOTER = """<div style="width:100%;font-family:Inter,sans-serif;font-size:7.5pt;color:#7a7f87;padding:0 16mm;display:flex;justify-content:space-between">
<span>KIRAhub – Dokumentation</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>"""


async def pdf(html_text, out):
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        await pg.set_content(html_text, wait_until="load")
        await pg.pdf(path=str(out), format="A4", print_background=True, display_header_footer=True,
                     header_template="<div></div>", footer_template=FOOTER,
                     margin={"top": "18mm", "bottom": "18mm", "left": "16mm", "right": "16mm"})
        await b.close()


def page_numbers(pdf_path, html_text):
    """Map each TOC target id to its page via the link annotations of the TOC."""
    targets = re.findall(r'<li class="t[12]"><a href="#([^"]+)"', html_text)
    r = PdfReader(str(pdf_path))
    idx = {pg.indirect_reference.idnum: i for i, pg in enumerate(r.pages)}
    dests = []
    for page in r.pages[1:8]:
        for a in page.get("/Annots") or []:
            a = a.get_object()
            d = a.get("/Dest")
            if d is None and "/A" in a:
                d = a["/A"].get("/D")
            if d is None:
                continue
            if isinstance(d, (str, bytes)) or hasattr(d, "startswith"):
                d = r.named_destinations.get(str(d))
                if d is None:
                    continue
                dests.append(idx[d.page.idnum] + 1)
            else:
                dests.append(idx[d[0].idnum] + 1)
    dests = dests[:len(targets)]  # TOC links come first; later pages hold chapter links
    assert dests == sorted(dests), dests
    return dict(zip(targets, dests))


async def main():
    with tempfile.TemporaryDirectory() as d:
        tmp = pathlib.Path(d) / "pass1.pdf"
        h = build_html({})
        await pdf(h, tmp)
        pages = page_numbers(tmp, h)
    h = build_html(pages)
    await pdf(h, OUT)
    pages2 = page_numbers(OUT, h)
    if pages2 != pages:
        sys.exit(f"Error: page numbers of the table of contents shifted in the second pass ({OUT}).")
    print(f"{OUT}: {len(PdfReader(str(OUT)).pages)} pages")


if __name__ == "__main__":
    asyncio.run(main())
