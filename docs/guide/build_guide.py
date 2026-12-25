"""Build docs/guide/supportpilot-guide.pdf from supportpilot-guide.md.

Steps (all local, no network):
  1. Every ```mermaid <name> "<caption>"``` block is rendered to diagrams/<name>.svg
     with Mermaid running in headless Chrome.
  2. The Markdown becomes one HTML page (cover, table of contents, sections,
     diagrams inlined as SVG): supportpilot-guide.html.
  3. Chrome prints it to PDF with page numbers. A second pass reads which page
     each section landed on (PyMuPDF) and writes those numbers into the TOC.

Requirements:
  pip install playwright markdown pymupdf      (into the project venv)
  npm install --prefix <tools dir>  using docs/guide/tools/package.json  (pinned Mermaid)
  Google Chrome or Microsoft Edge installed (used through Playwright, nothing downloaded)

Run:
  .venv\\Scripts\\python docs/guide/build_guide.py [--tools-dir <dir>]   (default: .cache/guide-tools, gitignored)
  Env: GUIDE_TOOLS_DIR (same as --tools-dir), GUIDE_BROWSER_CHANNEL (chrome | msedge).
"""

from __future__ import annotations

import argparse
import html
import os
import re
import sys
from pathlib import Path

import markdown
import pymupdf as fitz
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SRC = HERE / "supportpilot-guide.md"
OUT_HTML = HERE / "supportpilot-guide.html"
OUT_PDF = HERE / "supportpilot-guide.pdf"
DIAGRAMS = HERE / "diagrams"
DEFAULT_TOOLS = str(HERE.parents[1] / ".cache" / "guide-tools")  # repo-local, gitignored

MERMAID_BLOCK = re.compile(r'^```mermaid[ \t]+([\w-]+)[ \t]+"([^"]*)"[ \t]*\n(.*?)^```[ \t]*$', re.M | re.S)
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)

MERMAID_CONFIG = {
    "startOnLoad": False,
    "theme": "base",
    "securityLevel": "strict",
    "fontFamily": "Segoe UI, Arial, sans-serif",
    "themeVariables": {
        "primaryColor": "#eef3fb",
        "primaryBorderColor": "#4a6fa5",
        "primaryTextColor": "#1d2733",
        "lineColor": "#4a5a70",
        "secondaryColor": "#f4f6f8",
        "tertiaryColor": "#fafbfc",
        "clusterBkg": "#f7f9fc",
        "clusterBorder": "#a9b8cc",
        "fontSize": "15px",
        "actorBkg": "#eef3fb",
        "actorBorder": "#4a6fa5",
        "noteBkgColor": "#fff7e6",
    },
    "flowchart": {
        "htmlLabels": True,
        "curve": "basis",
        "nodeSpacing": 28,
        "rankSpacing": 34,
        "useMaxWidth": False,
    },
    "sequence": {"mirrorActors": False, "useMaxWidth": False, "messageFontSize": 14, "actorFontSize": 14},
}

CSS = """
@page { size: A4; margin: 20mm 18mm 20mm 18mm; }
* { box-sizing: border-box; }
html { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; color: #1d2733; line-height: 1.5; }
body { margin: 0; }
h1, h2, h3 { color: #13233a; line-height: 1.25; break-after: avoid; }
h1 { font-size: 20pt; margin: 0 0 10pt; padding-bottom: 6pt; border-bottom: 2px solid #4a6fa5; break-before: page; }
h2 { font-size: 13.5pt; margin: 18pt 0 6pt; }
h3 { font-size: 11.5pt; margin: 14pt 0 4pt; }
p { margin: 0 0 7pt; }
ul, ol { margin: 0 0 8pt; padding-left: 18pt; }
li { margin-bottom: 2pt; }
code { font-family: Consolas, "Cascadia Mono", monospace; font-size: 9pt; background: #f1f3f6; padding: 0 3px; border-radius: 3px; }
pre { background: #f4f6f8; border: 1px solid #dde3ea; border-radius: 4px; padding: 7pt 9pt; font-size: 8.8pt;
      white-space: pre-wrap; word-break: break-word; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9.3pt; break-inside: auto; }
tr { break-inside: avoid; }
th, td { border: 1px solid #d3dae3; padding: 4pt 6pt; text-align: left; vertical-align: top; }
th { background: #eef3fb; }
strong { color: #0f1d30; }
figure { margin: 10pt 0 14pt; break-inside: avoid; text-align: center; }
figure svg { max-width: 100%; height: auto; max-height: 150mm; }
figure img { max-width: 100%; max-height: 110mm; border: 1px solid #d5dbe5; border-radius: 6px; }
figcaption { font-size: 9pt; color: #4a5a70; margin-top: 5pt; font-style: italic; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover h1 { font-size: 34pt; border: 0; break-before: auto; margin-bottom: 6pt; }
.cover .sub { font-size: 15pt; color: #4a5a70; margin-bottom: 30pt; }
.cover .meta { font-size: 10pt; color: #4a5a70; border-top: 1px solid #d3dae3; padding-top: 10pt; }
.toc { break-before: page; }
.toc h1 { break-before: auto; }
.toc ol { list-style: none; padding: 0; }
.toc li { display: flex; align-items: baseline; margin: 0 0 5pt; font-size: 11pt; }
.toc li.l2 { padding-left: 16pt; font-size: 9.8pt; color: #33445a; margin-bottom: 3pt; }
.toc li a { color: inherit; text-decoration: none; }
.toc li .dots { flex: 1; border-bottom: 1px dotted #9aa8b8; margin: 0 6pt; transform: translateY(-3pt); }
.toc li .pg { min-width: 18pt; text-align: right; font-variant-numeric: tabular-nums; }
"""

FOOTER = (
    '<div style="width:100%;font-size:8pt;color:#6b7a8c;font-family:Segoe UI,Arial,sans-serif;'
    'padding:0 18mm;display:flex;justify-content:space-between;">'
    "<span>SupportPilot: an end-to-end guide</span>"
    '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
)


def render_diagrams(page, blocks: list[tuple[str, str, str]]) -> dict[str, str]:
    DIAGRAMS.mkdir(exist_ok=True)
    svgs: dict[str, str] = {}
    for name, _caption, code in blocks:
        svg = page.evaluate(
            "async ([id, code]) => (await mermaid.render(id, code)).svg",
            [f"d-{name}", code],
        )
        if "Syntax error" in svg or "<svg" not in svg:
            raise SystemExit(f"Mermaid failed for {name}")
        # Make the file a stand-alone, valid SVG document.
        (DIAGRAMS / f"{name}.svg").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n' + svg, encoding="utf-8"
        )
        svgs[name] = svg
        print(f"  diagram {name}: {len(svg) // 1024} KB")
    return svgs


def build_html(
    md_text: str, svgs: dict[str, str], captions: dict[str, str], toc_pages: dict[str, int] | None
) -> tuple[str, list[tuple[int, str, str]]]:
    meta = {}
    fm = FRONT_MATTER.match(md_text)
    if fm:
        for line in fm.group(1).splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
        md_text = md_text[fm.end() :]

    def figure(m: re.Match) -> str:
        name = m.group(1)
        return f'\n<figure id="fig-{name}">{svgs[name]}<figcaption>{html.escape(captions[name])}</figcaption></figure>\n'

    md_text = MERMAID_BLOCK.sub(figure, md_text)
    md = markdown.Markdown(
        extensions=["tables", "fenced_code", "toc", "sane_lists"],
        extension_configs={"toc": {"toc_depth": "1-2"}},
    )
    body = md.convert(md_text)

    entries: list[tuple[int, str, str]] = []

    def walk(tokens, level=1):
        for t in tokens:
            entries.append((level, t["id"], html.unescape(t["name"])))
            walk(t.get("children", []), level + 1)

    walk(md.toc_tokens)
    items = []
    for level, hid, name in entries:
        pg = str(toc_pages.get(hid, "")) if toc_pages else "00"
        items.append(
            f'<li class="l{level}"><a href="#{hid}">{html.escape(name)}</a>'
            f'<span class="dots"></span><span class="pg">{pg}</span></li>'
        )
    cover = (
        f'<section class="cover"><h1>{html.escape(meta.get("title", "SupportPilot"))}</h1>'
        f'<div class="sub">{html.escape(meta.get("subtitle", ""))}</div>'
        '<div class="meta">A learning guide to the whole project: the problem, the design, '
        "how to run and test it, the eval results, the postmortem, and how to explain it.<br>"
        "Built from <code>docs/guide/supportpilot-guide.md</code> by <code>docs/guide/build_guide.py</code>.</div></section>"
    )
    toc = f'<section class="toc"><h1 id="contents">Contents</h1><ol>{"".join(items)}</ol></section>'
    doc = (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(meta.get("title", ""))}</title>'
        f"<style>{CSS}</style></head><body>{cover}{toc}<main>{body}</main></body></html>"
    )
    return doc, entries


def heading_pages(pdf_path: Path, entries: list[tuple[int, str, str]]) -> dict[str, int]:
    """Find the first page (after the TOC) whose text contains each heading, in order."""
    doc = fitz.open(pdf_path)
    texts = [" ".join(p.get_text().split()) for p in doc]
    toc_last = max(i for i, t in enumerate(texts[:6]) if "Contents" in t)
    pages: dict[str, int] = {}
    cursor = toc_last + 1
    for _level, hid, name in entries:
        needle = " ".join(name.split())
        for i in range(cursor, len(texts)):
            if needle in texts[i]:
                pages[hid] = i + 1
                cursor = i
                break
        else:
            print(f"  warning: heading not found in PDF: {name!r}")
    return pages


def print_pdf(page, html_doc: str) -> None:
    OUT_HTML.write_text(html_doc, encoding="utf-8")
    page.goto(OUT_HTML.as_uri())
    page.pdf(
        path=str(OUT_PDF),
        format="A4",
        print_background=True,
        display_header_footer=True,
        header_template="<span></span>",
        footer_template=FOOTER,
        margin={"top": "18mm", "bottom": "18mm", "left": "18mm", "right": "18mm"},
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools-dir", default=os.getenv("GUIDE_TOOLS_DIR", DEFAULT_TOOLS))
    ap.add_argument("--channel", default=os.getenv("GUIDE_BROWSER_CHANNEL", "chrome"))
    args = ap.parse_args()

    mermaid_js = Path(args.tools_dir) / "node_modules" / "mermaid" / "dist" / "mermaid.min.js"
    if not mermaid_js.exists():
        print(
            f"Mermaid not found at {mermaid_js}.\nRun: npm install --prefix {args.tools_dir} "
            f"(after copying {HERE / 'tools' / 'package.json'} there)",
            file=sys.stderr,
        )
        return 2

    md_text = SRC.read_text(encoding="utf-8")
    blocks = [(m.group(1), m.group(2), m.group(3)) for m in MERMAID_BLOCK.finditer(md_text)]
    captions = {n: c for n, c, _ in blocks}
    print(f"{len(blocks)} diagrams in {SRC.name}")

    import json

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel)
        page = browser.new_page()
        page.set_content("<!DOCTYPE html><html><body></body></html>")
        page.add_script_tag(path=str(mermaid_js))
        page.evaluate(f"mermaid.initialize({json.dumps(MERMAID_CONFIG)})")
        svgs = render_diagrams(page, blocks)

        html1, entries = build_html(md_text, svgs, captions, None)
        print_pdf(page, html1)  # pass 1: placeholder page numbers
        pages = heading_pages(OUT_PDF, entries)
        html2, _ = build_html(md_text, svgs, captions, pages)
        print_pdf(page, html2)  # pass 2: real page numbers
        if heading_pages(OUT_PDF, entries) != pages:
            print("  warning: page numbers shifted between passes", file=sys.stderr)
        browser.close()

    n = len(fitz.open(OUT_PDF))
    print(f"wrote {OUT_PDF} ({n} pages, {OUT_PDF.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
