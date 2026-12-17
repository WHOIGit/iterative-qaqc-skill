#!/usr/bin/env python3
"""Turn the hand-written REPORT.md into one self-contained HTML file (images inlined).

  uv run --with markdown python build_report.py qaqc/report/REPORT.md qaqc/report/report.html

Relative image links (![caption](figures/x.png)) are resolved against the Markdown file's
folder and embedded as base64, so the HTML can be emailed or published as-is. Warns about
missing images and images that were never referenced in the Markdown (were they forgotten?).

Styling is shared with the run report (REPORT_CSS in qcframework.py, next to this file)
and follows the system's light/dark setting. Markdown conventions that give actionable
content weight (documented in references/final_report.md):

  [ERROR] [WARNING] [INFO] [OK] [GAP]  severity badges      [HIGH] [MEDIUM] [LOW]  priority badges
  Q-001                                link to that question's card (a chip if it has none)
  ### [ERROR] Title                    heading starting with a badge: its section becomes a card,
                                       ending at the next heading of the same or higher level, or at ---
  ### [HIGH] Q-001 Question?           question card, anchor #q-001
  **Action:** ...                      highlighted action line inside a card
  Rests on Q-001 ... / Depends on ...  paragraph that marks the card as provisional (dashed border)
  - [OK] ...  (on every item)          "checked and found fine" list with check marks
  !!! action "Do these first"          callout; also error, warning, info, gap, question, note
  !!! tiles                            count tiles, one list item each:
      - error: 3 | Errors, established | 2,906 records
"""
from __future__ import annotations

import base64
import html
import importlib.util
import mimetypes
import re
import sys
from pathlib import Path

TOKENS = "ERROR|WARNING|INFO|OK|GAP|HIGH|MEDIUM|LOW"
PRIORITIES = ("high", "medium", "low")
TILE_KINDS = ("error", "warning", "info", "ok", "question")
_SKIP_TAGS = ("code", "pre", "a", "script", "style")


def _shared_css() -> str:
    spec = importlib.util.spec_from_file_location("_qcframework", Path(__file__).with_name("qcframework.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses needs the module registered
    spec.loader.exec_module(mod)
    return mod.REPORT_CSS


def _map_text(body: str, fn) -> str:
    """Apply fn to text nodes only, skipping tags and the contents of code/pre/a."""
    out, skip = [], []
    for part in re.split(r"(<[^>]+>)", body):
        if part.startswith("<"):
            m = re.match(r"<(/?)([a-zA-Z0-9]+)", part)
            if m and m.group(2).lower() in _SKIP_TAGS and not part.endswith("/>"):
                if m.group(1):
                    if skip and skip[-1] == m.group(2).lower():
                        skip.pop()
                else:
                    skip.append(m.group(2).lower())
            out.append(part)
        else:
            out.append(part if skip else fn(part))
    return "".join(out)


def _badges(text: str) -> str:
    return re.sub(rf"\[({TOKENS})\]",
                  lambda m: f"<span class='badge b-{m.group(1).lower()}'>{m.group(1).lower()}</span>", text)


def _found_fine(body: str) -> str:
    def fine(m):
        items = re.findall(r"<li>(.*?)</li>", m.group(1), re.S)
        if items and all(re.match(r"\s*\[OK\]", li) for li in items):
            return '<ul class="fine">' + re.sub(r"<li>\s*\[OK\]\s*", "<li>", m.group(1)) + "</ul>"
        return m.group(0)
    return re.sub(r"<ul>(.*?)</ul>", fine, body, flags=re.S)


def _callouts(body: str) -> str:
    """python-markdown admonitions -> callouts; the 'tiles' admonition -> count tiles."""
    def tiles(m):
        cells = []
        for li in re.findall(r"<li>(.*?)</li>", m.group(0), re.S):
            mm = re.match(r"\s*(\w+)\s*:\s*(.*)", li, re.S)
            kind, rest = (mm.group(1).lower(), mm.group(2)) if mm else ("info", li)
            kind = kind if kind in TILE_KINDS else "info"
            value, label, note = ([p.strip() for p in rest.split("|")] + ["", ""])[:3]
            zero = " zero" if value in ("0", "") else ""
            cells.append(f"<div class='tile t-{kind}{zero}'><div class=label>{label}</div>"
                         f"<div class=value>{value}</div><div class=note>{note}</div></div>")
        return "<div class=tiles>" + "".join(cells) + "</div>"

    body = re.sub(r'<div class="admonition tiles">.*?</div>', tiles, body, flags=re.S)
    body = re.sub(r'<div class="admonition ([\w-]+)">', lambda m: f'<div class="callout c-{m.group(1)}">', body)
    return body.replace('<p class="admonition-title">', '<p class="title">')


def _cards(body: str) -> str:
    """Wrap each heading that starts with a badge token, plus its section, in a card."""
    heads = list(re.finditer(r"<h([1-6])([^>]*)>(.*?)</h\1>", body, re.S))
    out, pos = [], 0
    for i, h in enumerate(heads):
        level, inner = int(h.group(1)), h.group(3).strip()
        m = re.match(rf"\[({TOKENS})\]", inner)
        if not m or h.start() < pos:
            continue
        end = next((h2.start() for h2 in heads[i + 1:] if int(h2.group(1)) <= level), len(body))
        # a horizontal rule (--- in Markdown) also ends the card; it is consumed as the marker
        hr = re.compile(r"<hr\s*/?>\s*").search(body, h.end(), end)
        resume = end
        if hr:
            end, resume = hr.start(), hr.end()
        kind, attrs = m.group(1).lower(), h.group(2)
        if kind in PRIORITIES:
            cls = f"card question p-{kind}"
            q = re.search(r"\bQ-(\d+)\b", inner)
            if q:
                attrs = re.sub(r'\sid="[^"]*"', "", attrs) + f' id="q-{q.group(1)}"'
                inner = inner.replace(q.group(0), f"<span class=qid>{q.group(0)}</span>", 1)
        else:
            cls = f"card f-{kind}"
        rest = body[h.end():end]
        if re.search(r"<p>\s*(Rests on|Depends on)\b", rest):
            cls += " dependent"
            rest = re.sub(r"<p>(\s*(?:Rests on|Depends on)\b)", r'<p class="rests">\1', rest)
        rest = re.sub(r"<p>\s*<strong>Action:</strong>", '<p class="action"><strong>Action:</strong>', rest)
        out += [body[pos:h.start()], f'<div class="{cls}"><h{level}{attrs}>{inner}</h{level}>{rest}</div>\n']
        pos = resume
    out.append(body[pos:])
    return "".join(out)


def _qrefs(body: str) -> str:
    defined = set(re.findall(r'id="q-(\d+)"', body))

    def link(text):
        return re.sub(r"\bQ-(\d+)\b", lambda m: (f"<a class=qref href='#q-{m.group(1)}'>{m.group(0)}</a>"
                                                  if m.group(1) in defined else f"<span class=qref>{m.group(0)}</span>"), text)
    parts = re.split(r"(<span class=qid>Q-\d+</span>)", body)  # a card's own id stays as it is
    return "".join(p if p.startswith("<span class=qid>") else _map_text(p, link) for p in parts)


def enhance(body: str) -> str:
    """Apply the report conventions to python-markdown output."""
    body = re.sub(r"(</h1>\s*)<p>", r'\1<p class="sub">', body, count=1)  # line under the title
    body = _found_fine(body)
    body = _callouts(body)
    body = _cards(body)
    body = _map_text(body, _badges)
    return _qrefs(body)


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
    body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc", "attr_list", "admonition"])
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
    body = enhance(body)
    title = re.search(r"^#\s+(.+)$", md, re.M)
    title = re.sub(rf"\[({TOKENS})\]\s*", "", title.group(1)).strip() if title else "QA/QC report"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("<!doctype html><html lang=en><meta charset='utf-8'>"
                   "<meta name=viewport content='width=device-width,initial-scale=1'>"
                   f"<meta name=color-scheme content='light dark'><title>{html.escape(title)}</title>"
                   f"<style>{_shared_css()}</style>\n{body}\n")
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
