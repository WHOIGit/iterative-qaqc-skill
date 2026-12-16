#!/usr/bin/env python3
"""Turn the hand-written REPORT.md into one self-contained HTML file (images inlined).

  uv run --with markdown python build_report.py qaqc/report/REPORT.md qaqc/report/report.html

Relative image links (![caption](figures/x.png)) are resolved against the Markdown file's
folder and embedded as base64, so the HTML can be emailed or published as-is. Warns about
missing images and images that were never referenced in the Markdown (were they forgotten?).
"""
from __future__ import annotations

import base64
import mimetypes
import re
import sys
from pathlib import Path

CSS = """body{font:15px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;max-width:980px;margin:2em auto;padding:0 1.2em;color:#1d1d1f}
h1{font-size:1.8em;margin-bottom:.2em}h2{margin-top:1.8em;border-bottom:1px solid #e5e5e5;padding-bottom:.2em}
table{border-collapse:collapse;margin:.6em 0 1.4em;font-size:13.5px}td,th{border:1px solid #ddd;padding:4px 8px;vertical-align:top;text-align:left}
th{background:#f5f5f7}code{font:13px ui-monospace,Menlo,monospace;background:#f5f5f7;padding:0 3px}
pre{background:#f5f5f7;padding:8px;overflow:auto}img{max-width:100%;border:1px solid #e5e5e5;border-radius:4px}
blockquote{border-left:3px solid #d0d0d0;margin:0;padding-left:1em;color:#555}"""


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        import markdown
    except ImportError:
        sys.exit("needs the 'markdown' package: uv run --with markdown python build_report.py ...")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    base = src.parent
    md = src.read_text()
    body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc", "attr_list"])
    used, missing = set(), []

    def inline(m):
        url = m.group(2)
        if re.match(r"^(data:|https?:)", url):
            return m.group(0)
        p = (base / url).resolve()
        if not p.exists():
            missing.append(url)
            return m.group(0)
        used.add(p)
        mime = mimetypes.guess_type(p.name)[0] or "image/png"
        return f'{m.group(1)}"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"'

    body = re.sub(r'(<img[^>]*?src=)"([^"]+)"', inline, body)
    title = re.search(r"^#\s+(.+)$", md, re.M)
    title = title.group(1).strip() if title else "QA/QC report"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(f"<!doctype html><meta charset='utf-8'><title>{title}</title><style>{CSS}</style>\n{body}\n")
    figs = {p.resolve() for p in base.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg", ".gif")}
    unused = sorted(str(p.relative_to(base.resolve())) for p in figs - used)
    print(f"wrote {dst} ({dst.stat().st_size:,} bytes, {len(used)} images inlined)")
    if missing:
        print("MISSING images:", missing)
    if unused:
        print("images in folder but not referenced:", unused)
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
