"""Build the PDF user manual from docs/KULLANIM_KILAVUZU.md.

    python scripts/build_manual_pdf.py            # -> docs/V-Detect_Kullanim_Kilavuzu.pdf

Markdown is converted to HTML (python-markdown) and printed to PDF with Qt
WebEngine (Chromium, part of PySide6), so no external tools are needed.
Re-run it whenever the manual or its screenshots change.
"""

import datetime
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
SOURCE = os.path.join(DOCS, "KULLANIM_KILAVUZU.md")
OUTPUT = os.path.join(DOCS, "V-Detect_Kullanim_Kilavuzu.pdf")

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
body { font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; font-size: 10pt;
       line-height: 1.45; color: #1f2937; }
h1 { font-size: 22pt; color: #111827; margin: 0 0 6pt; }
h2 { font-size: 15pt; color: #111827; border-bottom: 2px solid #3b82f6; padding-bottom: 3pt;
     margin-top: 0; page-break-before: always; }
h3 { font-size: 12pt; color: #111827; margin-top: 14pt; }
h2, h3 { page-break-after: avoid; }
a { color: #2563eb; text-decoration: none; }
code { font-family: Consolas, Menlo, monospace; font-size: 9pt; background: #f3f4f6;
       padding: 0 3px; border-radius: 3px; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9pt;
        page-break-inside: auto; }
tr { page-break-inside: avoid; }
th { background: #e5e7eb; text-align: left; }
th, td { border: 1px solid #d1d5db; padding: 4px 6px; vertical-align: top; }
img { max-width: 100%; border: 1px solid #d1d5db; page-break-inside: avoid; }
p img:not(:only-child) { max-width: 42%; vertical-align: top; margin-right: 2%; }
blockquote { margin: 8pt 0; padding: 6pt 10pt; background: #eff6ff; border-left: 4px solid #3b82f6; }
blockquote p { margin: 0; }
hr { display: none; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover .product { font-size: 40pt; font-weight: 700; color: #111827; }
.cover .title { font-size: 24pt; color: #3b82f6; margin-top: 4pt; }
.cover .meta { margin-top: 30pt; color: #6b7280; font-size: 11pt; }
.toc { page-break-before: always; }
.toc h2 { page-break-before: avoid; }
.toc ol { font-size: 11pt; line-height: 1.9; }
"""


def github_slug(text: str) -> str:
    """Anchor ids like GitHub, so the manual's own [links](#...) work in the PDF."""
    text = re.sub(r"<[^>]+>", "", text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return text.replace(" ", "-")


def read_version() -> str:
    with open(os.path.join(ROOT, "backend", "version.py"), encoding="utf-8") as f:
        m = re.search(r'VERSION\s*=\s*"([^"]+)"', f.read())
    return m.group(1) if m else ""


def build_html() -> str:
    import markdown

    with open(SOURCE, encoding="utf-8") as f:
        text = f.read()

    # Title (H1) and table of contents get their own pages
    title_match = re.match(r"#\s+(.+)\n", text)
    title = title_match.group(1).strip() if title_match else "Kullanım Kılavuzu"
    text = text[title_match.end():] if title_match else text
    toc_match = re.search(r"## İçindekiler\n(.*?)\n---\n", text, flags=re.S)
    toc_md = toc_match.group(1) if toc_match else ""
    if toc_match:
        text = text[:toc_match.start()] + text[toc_match.end():]

    md = markdown.Markdown(
        extensions=["tables", "sane_lists", "toc"],
        extension_configs={"toc": {"slugify": lambda value, sep: github_slug(value)}},
    )
    body = md.convert(text)
    toc_html = markdown.markdown(toc_md, extensions=["sane_lists"])
    intro, _, rest = body.partition("<h2")
    rest = "<h2" + rest if rest else ""

    product, _, subtitle = title.partition(" ")
    today = datetime.date.today().strftime("%d.%m.%Y")
    return f"""<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8"><title>{title}</title><style>{CSS}</style></head>
<body>
<section class="cover">
  <div class="product">{product}</div>
  <div class="title">{subtitle}</div>
  <div class="meta">Sürüm {read_version()} · {today}</div>
  <div class="meta">{re.sub(r"<[^>]+>", "", intro).strip()}</div>
</section>
<section class="toc"><h2>İçindekiler</h2>{toc_html}</section>
{rest}
</body></html>"""


def print_pdf(html: str, output: str) -> bool:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QMarginsF, QTimer, QUrl
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])
    # Written next to the manual so relative image paths (images/...) resolve
    tmp_html = os.path.join(DOCS, ".manual_print.html")
    with open(tmp_html, "w", encoding="utf-8") as f:
        f.write(html)

    page = QWebEnginePage()
    loop = QEventLoop()
    result = {"loaded": False, "ok": False}

    def on_loaded(ok):
        result["loaded"] = ok
        loop.quit()

    def on_printed(path, ok):
        result["ok"] = ok
        loop.quit()

    page.loadFinished.connect(on_loaded)
    page.pdfPrintingFinished.connect(on_printed)
    QTimer.singleShot(60000, loop.quit)  # safety timeout
    try:
        page.load(QUrl.fromLocalFile(tmp_html))
        loop.exec()
        if not result["loaded"]:
            print("Error: HTML could not be loaded")
            return False
        layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait,
                             QMarginsF(15, 16, 15, 16), QPageLayout.Millimeter)
        page.printToPdf(output, layout)
        loop.exec()
    finally:
        os.remove(tmp_html)
        del page
        app.processEvents()
    return result["ok"]


def main() -> int:
    html = build_html()
    if "--html" in sys.argv:  # debugging: write the intermediate HTML
        with open(os.path.join(DOCS, "manual_preview.html"), "w", encoding="utf-8") as f:
            f.write(html)
    if print_pdf(html, OUTPUT):
        os.chmod(OUTPUT, 0o644)  # Chromium writes 0600
        print(f"PDF created: {OUTPUT}")
        return 0
    print("Error: PDF could not be created")
    return 1


if __name__ == "__main__":
    sys.exit(main())
