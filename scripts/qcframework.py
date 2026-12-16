"""qcframework: a small, dependency-free engine for QA/QC check suites.

Copied verbatim into every generated check package as `<pkg>/_framework.py`.
The package's own modules register loaders, checks and illustrators with the
decorators below; the engine discovers them, runs them over a folder of data,
and writes machine-readable findings (JSON Lines + summary JSON) and a
human-readable HTML report with example illustrations.

Nothing here assumes a data type. An "item" is a file (or directory, if a
loader claims directories); what a file *means* is up to the loaders.

Public API
----------
@loader(name, applies_to="*.ext" | callable(Item)->bool, dirs=False)
    fn(path: Path) -> object. Lazily called, cached per item.
@check(id, description, category="general", severity="warning",
       scope="item" | "dataset", applies_to=None, enabled=True)
    scope="item":    fn(item: Item) -> iterable[Finding] | None
    scope="dataset": fn(ds: Dataset) -> iterable[Finding] | None
@illustrate(check_id, max_examples=3)
    fn(finding: dict, ds: Dataset) -> matplotlib Figure | PIL Image | bytes (PNG)
                                     | Path to image | str (text/HTML snippet) | None
Finding(message, item=None, location=None, value=None, expected=None,
        severity=None, evidence=None)
CONFIG: put a module-level dict named CONFIG in any checks module; it is
    recorded in the report. Values can be overridden with --config file.json.
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import html
import importlib
import io
import json
import os
import pkgutil
import platform
import sys
import time
import traceback
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

FRAMEWORK_VERSION = "1.0"
SEVERITIES = ("error", "warning", "info")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}

_LOADERS: dict[str, dict] = {}
_CHECKS: dict[str, dict] = {}
_ILLUSTRATORS: dict[str, dict] = {}


# --------------------------------------------------------------------------- registration
def _matcher(applies_to):
    if applies_to is None:
        return lambda item: True
    if callable(applies_to):
        return applies_to
    pats = [applies_to] if isinstance(applies_to, str) else list(applies_to)
    return lambda item: any(fnmatch.fnmatch(item.name.lower(), p.lower()) or fnmatch.fnmatch(item.rel.lower(), p.lower()) for p in pats)


def loader(name: str, applies_to=None, dirs: bool = False):
    def deco(fn):
        _LOADERS[name] = dict(name=name, fn=fn, match=_matcher(applies_to), dirs=dirs, module=fn.__module__)
        return fn
    return deco


def check(id: str, description: str, category: str = "general", severity: str = "warning",
          scope: str = "item", applies_to=None, enabled: bool = True):
    if severity not in SEVERITIES:
        raise ValueError(f"{id}: severity must be one of {SEVERITIES}")
    if scope not in ("item", "dataset"):
        raise ValueError(f"{id}: scope must be 'item' or 'dataset'")

    def deco(fn):
        if id in _CHECKS and _CHECKS[id]["fn"] is not fn:
            raise ValueError(f"duplicate check id {id} ({_CHECKS[id]['module']} and {fn.__module__})")
        _CHECKS[id] = dict(id=id, description=description, category=category, severity=severity,
                           scope=scope, match=_matcher(applies_to), enabled=enabled, fn=fn,
                           module=fn.__module__, order=len(_CHECKS))
        return fn
    return deco


def illustrate(check_id: str, max_examples: int = 3):
    def deco(fn):
        _ILLUSTRATORS[check_id] = dict(fn=fn, max_examples=max_examples)
        return fn
    return deco


@dataclass
class Finding:
    message: str
    item: str | None = None          # relative path; filled in automatically for item-scope checks
    location: Any = None             # anything that pinpoints it: row, byte offset, pixel box, time, JSON pointer...
    value: Any = None
    expected: Any = None
    severity: str | None = None      # overrides the check default
    evidence: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- data access
class Item:
    """One file (or claimed directory) in the dataset. Loaded representations are cached."""

    def __init__(self, root: Path, path: Path):
        self.root, self.path = root, path
        self.rel = path.relative_to(root).as_posix()
        self.name = path.name
        self.is_dir = path.is_dir()
        self._cache: dict[str, Any] = {}
        self._errors: dict[str, str] = {}

    @property
    def size(self) -> int:
        return self.path.stat().st_size if not self.is_dir else sum(p.stat().st_size for p in self.path.rglob("*") if p.is_file())

    def head(self, n: int = 4096) -> bytes:
        if self.is_dir:
            return b""
        with open(self.path, "rb") as f:
            return f.read(n)

    def sha256(self) -> str:
        if "_sha256" not in self._cache:
            h = hashlib.sha256()
            with open(self.path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            self._cache["_sha256"] = h.hexdigest()
        return self._cache["_sha256"]

    def loaders(self) -> list[str]:
        return [n for n, l in _LOADERS.items() if (l["dirs"] == self.is_dir) and l["match"](self)]

    def get(self, name: str):
        """Return the representation produced by loader `name`. Raises LoadError if it failed."""
        if name in self._errors:
            raise LoadError(self.rel, name, self._errors[name])
        if name not in self._cache:
            if name not in _LOADERS:
                raise KeyError(f"no loader named {name!r}")
            try:
                self._cache[name] = _LOADERS[name]["fn"](self.path)
            except Exception as e:  # recorded, re-raised as LoadError to the caller
                self._errors[name] = f"{type(e).__name__}: {e}"
                raise LoadError(self.rel, name, self._errors[name]) from e
        return self._cache[name]

    def try_get(self, name: str, default=None):
        try:
            return self.get(name)
        except LoadError:
            return default

    def release(self):
        self._cache = {k: v for k, v in self._cache.items() if k == "_sha256"}

    def __repr__(self):
        return f"Item({self.rel!r})"


class LoadError(Exception):
    def __init__(self, rel, loader_name, msg):
        super().__init__(f"{rel}: loader {loader_name!r} failed: {msg}")
        self.rel, self.loader_name, self.msg = rel, loader_name, msg


class Dataset:
    def __init__(self, root: Path, items: list[Item], config: dict, cache_items: int = 64):
        self.root, self.items, self.config = root, items, config
        self._by_rel = {i.rel: i for i in items}
        self._lru: OrderedDict[str, None] = OrderedDict()
        self._cache_items = cache_items

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def item(self, rel: str) -> Item:
        return self._by_rel[rel]

    def get(self, rel: str, loader_name: str):
        """Cached access for dataset-scope checks; keeps at most `cache_items` items' data in memory."""
        it = self._by_rel[rel]
        out = it.get(loader_name)
        self._lru[rel] = None
        self._lru.move_to_end(rel)
        while len(self._lru) > self._cache_items:
            old, _ = self._lru.popitem(last=False)
            self._by_rel[old].release()
        return out

    def with_loader(self, loader_name: str) -> list[Item]:
        return [i for i in self.items if loader_name in i.loaders()]


# --------------------------------------------------------------------------- discovery
def discover(root: Path, include: list[str] | None, exclude: list[str] | None, split: dict | None, subset: str,
             max_items: int | None) -> tuple[list[Item], list[str]]:
    dir_claims = [l for l in _LOADERS.values() if l["dirs"]]
    items: list[Item] = []
    claimed_dirs: list[Path] = []

    def ok(rel, name):
        if include and not any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in include):
            return False
        if exclude and any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in exclude):
            return False
        return True

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        dp = Path(dirpath)
        if any(c in dp.parents or c == dp for c in claimed_dirs):
            dirnames[:] = []
            continue
        if dp != root and dir_claims:
            probe = Item(root, dp)
            if any(l["match"](probe) for l in dir_claims) and ok(probe.rel, probe.name):
                items.append(probe)
                claimed_dirs.append(dp)
                dirnames[:] = []
                continue
        for fn in sorted(filenames):
            if fn.startswith(".") or fn in ("Thumbs.db",):
                continue
            p = dp / fn
            if p.is_symlink() and not p.exists():
                continue
            rel = p.relative_to(root).as_posix()
            if ok(rel, fn):
                items.append(Item(root, p))
    unsplit = []
    if split:
        known = set(split.get("dev", [])) | set(split.get("holdout", []))
        unsplit = [i.rel for i in items if i.rel not in known]
        if subset in ("dev", "holdout"):
            allowed = set(split.get(subset, []))
            items = [i for i in items if i.rel in allowed]
    items.sort(key=lambda i: i.rel)
    if max_items:
        items = items[:max_items]
    return items, unsplit


def import_suite(package: str):
    """Import a package and all its submodules so their decorators register."""
    mod = importlib.import_module(package)
    if hasattr(mod, "__path__"):
        for m in pkgutil.walk_packages(mod.__path__, package + "."):
            if m.name.split(".")[-1].startswith("_"):
                continue
            importlib.import_module(m.name)
    return mod


def collect_config() -> dict:
    cfg = {}
    for m in list(sys.modules.values()):
        if m and isinstance(getattr(m, "CONFIG", None), dict) and any(c["module"] == m.__name__ for c in _CHECKS.values()):
            cfg[m.__name__] = m.CONFIG
    return cfg


# --------------------------------------------------------------------------- running
def _jsonable(v, depth=0):
    if depth > 6:
        return repr(v)
    if v is None or isinstance(v, (bool, int, float, str)):
        if isinstance(v, float) and v != v:
            return "NaN"
        return v
    if isinstance(v, Path):
        return str(v)
    if isinstance(v, dict):
        return {str(k): _jsonable(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        v = list(v)
        out = [_jsonable(x, depth + 1) for x in v[:200]]
        if len(v) > 200:
            out.append(f"... {len(v) - 200} more")
        return out
    if hasattr(v, "item") and callable(v.item):
        try:
            return _jsonable(v.item(), depth + 1)
        except Exception:
            pass
    if hasattr(v, "tolist"):
        try:
            return _jsonable(v.tolist(), depth + 1)
        except Exception:
            pass
    if isinstance(v, (bytes, bytearray)):
        return v[:64].hex() + ("..." if len(v) > 64 else "")
    s = repr(v)
    return s if len(s) < 500 else s[:500] + "..."


def _normalize(f, meta, item_rel):
    if not isinstance(f, Finding):
        f = Finding(message=str(f))
    sev = f.severity or meta["severity"]
    if sev not in SEVERITIES:
        sev = meta["severity"]
    return {
        "check": meta["id"], "category": meta["category"], "severity": sev,
        "item": f.item if f.item is not None else item_rel,
        "location": _jsonable(f.location), "value": _jsonable(f.value), "expected": _jsonable(f.expected),
        "message": f.message, "evidence": _jsonable(f.evidence or {}),
    }


def run_suite(root: Path, items: list[Item], config_overrides: dict | None = None, only=None, skip=None,
              progress: bool = True) -> dict:
    if config_overrides:
        for m in list(sys.modules.values()):
            if m and isinstance(getattr(m, "CONFIG", None), dict) and m.__name__ in config_overrides:
                m.CONFIG.update(config_overrides[m.__name__])
    checks = sorted(_CHECKS.values(), key=lambda c: c["order"])
    active = [c for c in checks if c["enabled"] and (not only or c["id"] in only) and c["id"] not in (skip or ())]
    stats = {c["id"]: dict(status="ok", n=0, seconds=0.0, items_checked=0, errors=0) for c in active}
    for c in checks:
        if c not in active:
            stats[c["id"]] = dict(status="skipped", n=0, seconds=0.0, items_checked=0, errors=0)
    findings: list[dict] = []
    load_failures: dict[str, dict] = {}
    item_checks = [c for c in active if c["scope"] == "item"]
    ds_checks = [c for c in active if c["scope"] == "dataset"]
    unclaimed = []

    def _run(c, arg, item_rel):
        t = time.time()
        try:
            out = c["fn"](arg)
            for f in (out or []):
                findings.append(_normalize(f, c, item_rel))
                stats[c["id"]]["n"] += 1
        except LoadError as e:
            load_failures.setdefault(e.rel, {})[e.loader_name] = e.msg
        except Exception:
            stats[c["id"]]["errors"] += 1
            stats[c["id"]]["status"] = "check-error"
            findings.append({"check": c["id"], "category": "check-error", "severity": "error", "item": item_rel,
                             "location": None, "value": None, "expected": None,
                             "message": "check raised an exception (bug in the check, not necessarily the data)",
                             "evidence": {"traceback": traceback.format_exc(limit=6)}})
        stats[c["id"]]["seconds"] += time.time() - t

    t0 = time.time()
    for n, it in enumerate(items, 1):
        if _LOADERS and not it.loaders():
            unclaimed.append(it.rel)
        for c in item_checks:
            if c["match"](it):
                stats[c["id"]]["items_checked"] += 1
                _run(c, it, it.rel)
        it.release()
        if progress and (n % 200 == 0 or n == len(items)) and len(items) > 200:
            print(f"  items {n}/{len(items)}  {time.time() - t0:.0f}s", file=sys.stderr)
    ds = Dataset(root, items, collect_config())
    for c in ds_checks:
        stats[c["id"]]["items_checked"] = len(items)
        _run(c, ds, None)
    for it in items:
        it.release()

    for f in findings:  # keep the check-error finding's item rel path stable
        if f["item"] and os.path.isabs(str(f["item"])):
            try:
                f["item"] = Path(f["item"]).resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                pass
    for c in active:
        stats[c["id"]]["seconds"] = round(stats[c["id"]]["seconds"], 3)
    return dict(findings=findings, stats=stats, load_failures=load_failures, unclaimed=unclaimed,
                seconds=round(time.time() - t0, 2))


# --------------------------------------------------------------------------- illustration
def _to_img_tag(obj) -> str | None:
    if obj is None:
        return None
    if isinstance(obj, str):
        if obj.lstrip().startswith("<"):
            return obj
        return f"<pre>{html.escape(obj)}</pre>"
    data = None
    if isinstance(obj, (bytes, bytearray)):
        data = bytes(obj)
    elif isinstance(obj, Path):
        data = obj.read_bytes()
    elif hasattr(obj, "savefig"):  # matplotlib Figure
        buf = io.BytesIO()
        obj.savefig(buf, format="png", dpi=110, bbox_inches="tight")
        data = buf.getvalue()
        try:
            import matplotlib.pyplot as plt
            plt.close(obj)
        except Exception:
            pass
    elif hasattr(obj, "save") and hasattr(obj, "size"):  # PIL Image
        buf = io.BytesIO()
        obj.save(buf, format="PNG")
        data = buf.getvalue()
    if data is None:
        return f"<pre>{html.escape(repr(obj))}</pre>"
    return f'<img alt="illustration" src="data:image/png;base64,{base64.b64encode(data).decode()}">'


def build_illustrations(root: Path, items: list[Item], findings: list[dict], max_per_check: int | None = None) -> dict:
    """Return {check_id: [(finding, html_snippet_or_error), ...]}."""
    if not _ILLUSTRATORS:
        return {}
    ds = Dataset(root, items, collect_config())
    by_check = defaultdict(list)
    for f in findings:
        by_check[f["check"]].append(f)
    out = {}
    for cid, ill in _ILLUSTRATORS.items():
        fs = by_check.get(cid, [])
        if not fs:
            continue
        # prefer the most severe, then spread over different items
        fs = sorted(fs, key=lambda f: _SEV_RANK.get(f["severity"], 9))
        chosen, seen = [], set()
        for f in fs:
            if f["item"] not in seen:
                chosen.append(f)
                seen.add(f["item"])
            if len(chosen) >= (max_per_check or ill["max_examples"]):
                break
        res = []
        for f in chosen:
            try:
                res.append((f, _to_img_tag(ill["fn"](f, ds))))
            except Exception as e:
                res.append((f, f"<pre>illustration failed: {html.escape(type(e).__name__ + ': ' + str(e))}</pre>"))
        out[cid] = res
    return out


# --------------------------------------------------------------------------- reporting
_CSS = """body{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;max-width:1100px;margin:2em auto;padding:0 1em;color:#222}
table{border-collapse:collapse;margin:.5em 0 1.5em;font-size:13px}td,th{border:1px solid #ddd;padding:3px 7px;text-align:left;vertical-align:top}
th{background:#f4f4f4}.error{color:#b00020;font-weight:600}.warning{color:#a65e00}.info{color:#555}
code,pre{font:12px ui-monospace,Menlo,monospace;background:#f6f6f6}pre{padding:6px;overflow:auto;max-height:300px}
img{max-width:100%;border:1px solid #ddd;margin:.3em 0}.ex{border-left:3px solid #ddd;padding-left:.8em;margin:1em 0}"""


def summarize(result: dict) -> dict:
    sev = Counter(f["severity"] for f in result["findings"])
    items_with = defaultdict(Counter)
    for f in result["findings"]:
        items_with[f["item"] or "(dataset)"][f["severity"]] += 1
    dep = defaultdict(Counter)
    for f in result["findings"]:
        d = (f.get("evidence") or {}).get("depends_on") or []
        for q in ([d] if isinstance(d, str) else d):
            dep[str(q)][f["severity"]] += 1
    return dict(severity_counts={s: sev.get(s, 0) for s in SEVERITIES}, items_with_findings=len([k for k in items_with if k != "(dataset)"]),
                depends_on={q: dict(c) for q, c in sorted(dep.items())},
                per_item={k: dict(v) for k, v in items_with.items()})


def write_outputs(out: Path, meta: dict, result: dict, illustrations: dict, prev: dict | None):
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "findings.jsonl", "w") as fh:
        for f in result["findings"]:
            fh.write(json.dumps(f, default=repr) + "\n")
    summ = summarize(result)
    checks_meta = [{k: c[k] for k in ("id", "description", "category", "severity", "scope", "enabled", "module")}
                   | result["stats"][c["id"]] for c in sorted(_CHECKS.values(), key=lambda c: c["order"])]
    summary = dict(meta=meta, summary={k: v for k, v in summ.items() if k != "per_item"}, checks=checks_meta,
                   load_failures=result["load_failures"], unclaimed_items=result["unclaimed"],
                   per_item=summ["per_item"], seconds=result["seconds"])
    if prev:
        pc = {c["id"]: c["n"] for c in prev.get("checks", [])}
        summary["compare"] = dict(previous=prev.get("meta", {}).get("suite_version"),
                                  delta={c["id"]: (c["n"] - pc[c["id"]] if c["id"] in pc else "new") for c in checks_meta},
                                  removed=sorted(set(pc) - {c["id"] for c in checks_meta}))
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=repr))
    (out / "report.html").write_text(_html(summary, result, illustrations))
    return summary


def _html(summary, result, illustrations) -> str:
    m, s = summary["meta"], summary["summary"]
    e = html.escape
    sc = s["severity_counts"]
    H = [f"<!doctype html><meta charset='utf-8'><title>QA/QC report: {e(m['suite'])}</title><style>{_CSS}</style>",
         f"<h1>QA/QC report: {e(m['suite'])} {e(str(m.get('suite_version', '')))}</h1>",
         f"<p>Data: <code>{e(m['data_dir'])}</code> — subset <b>{e(m['subset'])}</b>, {m['n_items']} items. "
         f"Run {e(m['run_at'])} in {summary['seconds']} s.</p>",
         f"<p><span class=error>{sc['error']} errors</span> · <span class=warning>{sc['warning']} warnings</span> · "
         f"<span class=info>{sc['info']} info</span> · {s['items_with_findings']} of {m['n_items']} items have findings.</p>"]
    if summary["load_failures"]:
        H.append(f"<p class=error>{len(summary['load_failures'])} item(s) failed to load with at least one loader "
                 "(see summary.json → load_failures; a structure check should also report these).</p>")
    if summary["unclaimed_items"]:
        H.append(f"<p class=warning>{len(summary['unclaimed_items'])} item(s) matched no loader: "
                 f"{e(', '.join(summary['unclaimed_items'][:15]))}{' …' if len(summary['unclaimed_items']) > 15 else ''}</p>")
    delta = summary.get("compare", {}).get("delta", {})
    if s.get("depends_on"):
        H.append("<p>Findings that rest on open assumptions (evidence.depends_on): " + ", ".join(
            f"{e(q)}: {sum(c.values())}" for q, c in s["depends_on"].items()) + "</p>")
    H.append("<h2>Checks</h2><table><tr><th>id</th><th>category</th><th>severity</th><th>scope</th><th>status</th>"
             "<th>items checked</th><th>findings</th>" + ("<th>Δ prev</th>" if delta else "") + "<th>description</th></tr>")
    for c in summary["checks"]:
        d = f"<td>{e(str(delta.get(c['id'], '')))}</td>" if delta else ""
        st = f"<span class=error>{c['status']}</span>" if c["status"] == "check-error" else c["status"]
        H.append(f"<tr><td><a href='#{e(c['id'])}'>{e(c['id'])}</a></td><td>{e(c['category'])}</td>"
                 f"<td class={c['severity']}>{c['severity']}</td><td>{c['scope']}</td><td>{st}</td>"
                 f"<td>{c['items_checked']}</td><td>{c['n']}</td>{d}<td>{e(c['description'])}</td></tr>")
    H.append("</table>")
    silent = [c["id"] for c in summary["checks"] if c["status"] == "ok" and c["n"] == 0]
    if silent:
        H.append(f"<p class=info>Checks with no findings: {e(', '.join(silent))}.</p>")
    by_check = defaultdict(list)
    for f in result["findings"]:
        by_check[f["check"]].append(f)
    H.append("<h2>Findings by check</h2>")
    for c in summary["checks"]:
        fs = by_check.get(c["id"])
        if not fs:
            continue
        H.append(f"<h3 id='{e(c['id'])}'>{e(c['id'])} — {e(c['description'])} ({len(fs)})</h3>")
        for f, snippet in illustrations.get(c["id"], []):
            H.append(f"<div class=ex><b class={f['severity']}>{e(f['severity'])}</b> <code>{e(str(f['item']))}</code> "
                     f"@ <code>{e(json.dumps(f['location'], default=repr))}</code>: {e(f['message'])}<br>{snippet or ''}</div>")
        H.append("<table><tr><th>sev</th><th>item</th><th>location</th><th>value</th><th>expected</th><th>message</th></tr>")
        for f in fs[:50]:
            H.append(f"<tr><td class={f['severity']}>{f['severity']}</td><td>{e(str(f['item']))}</td>"
                     f"<td>{e(json.dumps(f['location'], default=repr))[:200]}</td><td>{e(json.dumps(f['value'], default=repr))[:200]}</td>"
                     f"<td>{e(json.dumps(f['expected'], default=repr))[:200]}</td><td>{e(f['message'])[:500]}"
                     + (f"<pre>{e(f['evidence']['traceback'])}</pre>" if 'traceback' in f['evidence'] else "") + "</td></tr>")
        if len(fs) > 50:
            H.append(f"<tr><td colspan=6>… {len(fs) - 50} more in findings.jsonl</td></tr>")
        H.append("</table>")
    H.append("<h2>Configuration</h2><pre>" + e(json.dumps(m.get("config", {}), indent=2, default=repr)) + "</pre>")
    return "\n".join(H)


# --------------------------------------------------------------------------- CLI
def main(package: str, argv=None):
    ap = argparse.ArgumentParser(prog=f"{package.replace('_', '-')}",
                                 description=f"Run the {package} QA/QC suite over a data folder.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run checks and write findings.jsonl, summary.json, report.html")
    r.add_argument("data_dir")
    r.add_argument("--out", required=True, help="output directory")
    r.add_argument("--include", action="append", help="glob of items to include (repeatable)")
    r.add_argument("--exclude", action="append", help="glob of items to exclude (repeatable)")
    r.add_argument("--split", help="split manifest JSON (dev/holdout lists)")
    r.add_argument("--subset", choices=["all", "dev", "holdout"], default="all")
    r.add_argument("--max-items", type=int)
    r.add_argument("--only", help="comma-separated check ids")
    r.add_argument("--skip", help="comma-separated check ids")
    r.add_argument("--config", help="JSON file {module_name: {key: value}} overriding CONFIG")
    r.add_argument("--compare", help="previous summary.json to diff against")
    r.add_argument("--no-illustrations", action="store_true")
    r.add_argument("--fail-on", choices=["error", "warning", "never"], default="error")
    sub.add_parser("list", help="list checks")
    a = ap.parse_args(argv)

    mod = import_suite(package)
    if a.cmd == "list":
        for c in sorted(_CHECKS.values(), key=lambda c: c["order"]):
            print(f"{c['id']:<24} {c['severity']:<8} {c['scope']:<8} {'' if c['enabled'] else '(disabled) '}{c['description']}")
        return 0

    root = Path(a.data_dir).resolve()
    if not root.exists():
        ap.error(f"no such path: {root}")
    if root.is_file():  # single-file dataset
        single, root = root, root.parent
        a.include = [single.name]
    split = json.loads(Path(a.split).read_text()) if a.split else None
    if a.subset != "all" and not split:
        ap.error("--subset needs --split")
    items, unsplit = discover(root, a.include, a.exclude, split, a.subset, a.max_items)
    overrides = json.loads(Path(a.config).read_text()) if a.config else None
    result = run_suite(root, items, overrides, set(a.only.split(",")) if a.only else None,
                       set(a.skip.split(",")) if a.skip else None)
    ill = {} if a.no_illustrations else build_illustrations(root, items, result["findings"])
    meta = dict(suite=package, suite_version=getattr(mod, "__version__", None), framework=FRAMEWORK_VERSION,
                data_dir=str(root), subset=a.subset, split=a.split, n_items=len(items), items_not_in_split=unsplit,
                run_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), python=platform.python_version(),
                config=_jsonable(collect_config()), argv=sys.argv[1:])
    prev = json.loads(Path(a.compare).read_text()) if a.compare else None
    summary = write_outputs(Path(a.out), meta, result, ill, prev)
    sc = summary["summary"]["severity_counts"]
    errs = [c["id"] for c in summary["checks"] if c["status"] == "check-error"]
    print(f"{a.subset}: items={len(items)} error={sc['error']} warning={sc['warning']} info={sc['info']}"
          + (f" CHECK-ERRORS={errs}" if errs else "") + (f" unsplit={len(unsplit)}" if unsplit else ""))
    print(f"wrote {a.out}/findings.jsonl, summary.json, report.html")
    if a.fail_on == "never":
        return 0
    if errs or sc["error"] or (a.fail_on == "warning" and sc["warning"]):
        return 1
    return 0
