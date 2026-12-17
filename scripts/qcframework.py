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
# Shared stylesheet for the run report (below) and the final report (scripts/build_report.py).
# Light by default; dark via prefers-color-scheme, or forced with <html data-theme="light|dark">.
# Severity is never carried by colour alone: every badge has an icon and a label.
_LIGHT = ("--page:#f9f9f9;--surface:#fff;--surface-2:#f3f3f4;--ink:#191919;--ink-2:#666;--ink-3:#8a8a8a;"
          "--line:#e7e7e7;--line-2:#c2c2c2;--link:#1d6bc4;"
          "--crit:#dc3c3d;--crit-ink:#b3261e;--crit-bg:#fdecec;--crit-line:#f2b8b8;"
          "--warn:#fbb315;--warn-ink:#8a5a00;--warn-bg:#fff6dd;--warn-line:#f3d58a;"
          "--info:#257de0;--info-ink:#1d5fa8;--info-bg:#eaf3fd;--info-line:#b9d6f6;"
          "--good:#0aac23;--good-ink:#006c10;--good-bg:#e9f7ec;"
          "--q:#7b4fd6;--q-ink:#5b35b0;--q-bg:#f2edfc;--q-line:#d3c4f3;"
          "--code-bg:#f3f3f4;--figure-bg:#fff;--shadow:0 1px 2px rgba(0,0,0,.06);color-scheme:light")
_DARK = ("--page:#0b0b0b;--surface:#191919;--surface-2:#222;--ink:#efefef;--ink-2:#9c9c9c;--ink-3:#7a7a7a;"
         "--line:#303030;--line-2:#474747;--link:#6fb0f5;"
         "--crit:#dc3c3d;--crit-ink:#ff8a85;--crit-bg:#3a1617;--crit-line:#6b2a2b;"
         "--warn:#fbb315;--warn-ink:#fbc94f;--warn-bg:#352808;--warn-line:#6a5010;"
         "--info:#338ced;--info-ink:#8cc0f7;--info-bg:#10243a;--info-line:#24486f;"
         "--good:#53c556;--good-ink:#53c556;--good-bg:#12301a;"
         "--q:#a483f0;--q-ink:#c3abf7;--q-bg:#241a3a;--q-line:#46356e;"
         "--code-bg:#222;--figure-bg:#f4f4f4;--shadow:none;color-scheme:dark")
REPORT_CSS = (":root{" + _LIGHT + "}"
              "@media (prefers-color-scheme:dark){:root:not([data-theme=light]){" + _DARK + "}}"
              ":root[data-theme=dark]{" + _DARK + "}" + """
*{box-sizing:border-box}html{background:var(--page);color:var(--ink)}
body{font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:1040px;margin:0 auto;padding:1.5em 1.2em 4em}
h1{font-size:1.75em;margin:.2em 0 .15em;letter-spacing:-.01em}
h2{font-size:1.3em;margin:2.2em 0 .7em;padding-bottom:.3em;border-bottom:1px solid var(--line)}
h3{font-size:1.08em;margin:1.7em 0 .5em}h4{font-size:1em;margin:1.3em 0 .4em}p{margin:.5em 0}a{color:var(--link)}
.sub{color:var(--ink-2);font-size:.92em}
code{font:13px ui-monospace,Menlo,monospace;background:var(--code-bg);padding:1px 4px;border-radius:3px}
pre{font:12.5px/1.45 ui-monospace,Menlo,monospace;background:var(--code-bg);padding:10px 12px;border-radius:6px;overflow:auto;max-height:340px}
pre code{background:none;padding:0}
table{border-collapse:collapse;display:block;max-width:100%;overflow-x:auto;margin:.6em 0 1.2em;font-size:13.5px}
th,td{border-bottom:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top;background:var(--surface)}
th{font-weight:600;color:var(--ink-2);font-size:12px;text-transform:uppercase;letter-spacing:.03em;border-bottom:1px solid var(--line-2);white-space:nowrap}
td:first-child{white-space:nowrap}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
tr.muted td{color:var(--ink-3)}
blockquote{border-left:3px solid var(--line-2);margin:.8em 0;padding:.1em 1em;color:var(--ink-2)}
img{max-width:100%;height:auto;background:var(--figure-bg);border:1px solid var(--line);border-radius:8px;padding:8px;display:block;margin:.6em 0}
.frame{background:var(--figure-bg);border:1px solid var(--line);border-radius:8px;padding:8px;display:inline-block;max-width:100%;overflow:auto;margin:.4em 0}
.frame img{border:0;padding:0;margin:0;border-radius:0}
figcaption,p.caption{font-size:12.5px;color:var(--ink-2);margin-top:-.2em}
details{margin:.5em 0 1em}summary{cursor:pointer;color:var(--ink-2);font-size:13.5px}
.delta-up{color:var(--crit-ink)}.delta-down{color:var(--good-ink)}
.badge{display:inline-flex;align-items:center;gap:.3em;font-size:11.5px;font-weight:650;line-height:1;padding:3px 7px 3px 6px;border-radius:999px;white-space:nowrap;letter-spacing:.02em;text-transform:uppercase;vertical-align:1px}
.badge::before{font-size:11px}
.b-error{background:var(--crit);color:#fff}.b-error::before{content:"\\2715"}
.b-warning{background:var(--warn);color:#0b0b0b}.b-warning::before{content:"!"}
.b-info{background:var(--info-bg);color:var(--info-ink);box-shadow:inset 0 0 0 1px var(--info-line)}.b-info::before{content:"i";font-style:italic;font-family:Georgia,serif}
.b-ok{background:var(--good-bg);color:var(--good-ink)}.b-ok::before{content:"\\2713"}
.b-checkerr{background:var(--crit-bg);color:var(--crit-ink);box-shadow:inset 0 0 0 1px var(--crit-line)}.b-checkerr::before{content:"\\26A0"}
.b-gap{background:var(--info-bg);color:var(--info-ink);box-shadow:inset 0 0 0 1px var(--info-line)}.b-gap::before{content:"\\25CC"}
.b-skipped{background:var(--surface-2);color:var(--ink-2)}.b-skipped::before{content:"\\2013"}
.b-high{background:var(--q);color:#fff}.b-high::before{content:"\\25B2"}
.b-medium{background:var(--q-bg);color:var(--q-ink);box-shadow:inset 0 0 0 1px var(--q-line)}.b-medium::before{content:"\\25C6"}
.b-low{background:transparent;color:var(--ink-2);box-shadow:inset 0 0 0 1px var(--line-2)}.b-low::before{content:"\\25BD"}
.qref{display:inline-block;font:600 12px ui-monospace,Menlo,monospace;color:var(--q-ink);background:var(--q-bg);border:1px dashed var(--q-line);padding:0 5px;border-radius:4px;text-decoration:none;white-space:nowrap}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:1.2em 0}
.tile{background:var(--surface);border:1px solid var(--line);border-top:4px solid var(--line-2);border-radius:10px;padding:12px 14px;box-shadow:var(--shadow)}
.tile .label{font-size:12.5px;color:var(--ink-2)}.tile .value{font-size:30px;font-weight:650;line-height:1.15;margin:.15em 0 .05em}
.tile .note{font-size:12.5px;color:var(--ink-2)}
.t-error{border-top-color:var(--crit)}.t-error .value{color:var(--crit-ink)}
.t-warning{border-top-color:var(--warn)}.t-warning .value{color:var(--warn-ink)}
.t-question{border-top-color:var(--q)}.t-question .value{color:var(--q-ink)}
.t-info{border-top-color:var(--info)}.t-ok{border-top-color:var(--good)}
.tile.zero .value{color:var(--ink-3)}
.callout{border:1px solid var(--line);border-left:5px solid var(--line-2);background:var(--surface);border-radius:8px;padding:10px 14px;margin:.9em 0}
.callout>.title{font-weight:650;margin:0 0 .25em;display:flex;gap:.5em;align-items:center;flex-wrap:wrap}
.callout>:last-child{margin-bottom:0}.callout ol,.callout ul{margin:.3em 0 .1em;padding-left:1.3em}.callout li{margin:.25em 0}
.c-error{border-color:var(--crit-line);border-left-color:var(--crit);background:var(--crit-bg)}
.c-warning{border-color:var(--warn-line);border-left-color:var(--warn);background:var(--warn-bg)}
.c-info,.c-gap,.c-note{border-color:var(--info-line);border-left-color:var(--info);background:var(--info-bg)}
.c-question{border-color:var(--q-line);border-left-color:var(--q);background:var(--q-bg)}
.c-action{border-color:var(--line-2);border-left-color:var(--ink)}
.card{background:var(--surface);border:1px solid var(--line);border-left:5px solid var(--line-2);border-radius:8px;padding:2px 16px 10px;margin:.9em 0;box-shadow:var(--shadow)}
.card>h3,.card>h4{margin:.7em 0 .4em}.card>h3 .badge,.card>h4 .badge{vertical-align:.15em;margin-right:.2em}
.f-error{border-left-color:var(--crit)}.f-warning{border-left-color:var(--warn)}.f-info{border-left-color:var(--info)}.f-ok{border-left-color:var(--good)}
.card.dependent{border-style:dashed;border-left-style:solid}
.card .meta{font-size:12.5px;color:var(--ink-2);margin:0 0 .4em}
.card .action{margin:.6em 0 .2em;padding:7px 10px;border-radius:6px;background:var(--surface-2)}
.card .rests{font-size:13.5px;color:var(--q-ink)}
.question{border-color:var(--q-line)}.question.p-high{border-left-color:var(--q)}.question.p-medium{border-left-color:var(--q-line)}.question.p-low{border-color:var(--line)}
.question .qid{font:650 13px ui-monospace,Menlo,monospace;color:var(--q-ink)}
ul.fine{columns:2 260px;column-gap:2em;padding:0;list-style:none;color:var(--ink-2);font-size:14px}
ul.fine li{break-inside:avoid;margin:.2em 0}ul.fine li::before{content:"\\2713  ";color:var(--good-ink);font-weight:700}
@media print{.card,.tile,.callout{box-shadow:none;break-inside:avoid}details{display:block}}
""")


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
                                  previous_severity_counts=prev.get("summary", {}).get("severity_counts", {}),
                                  delta={c["id"]: (c["n"] - pc[c["id"]] if c["id"] in pc else "new") for c in checks_meta},
                                  removed=sorted(set(pc) - {c["id"] for c in checks_meta}))
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=repr))
    (out / "report.html").write_text(_html(summary, result, illustrations))
    return summary


_BADGE_LABEL = {"checkerr": "check error"}


def badge(kind: str, label: str | None = None) -> str:
    """HTML for a severity/priority badge (icon + label; see REPORT_CSS)."""
    return f"<span class='badge b-{kind}'>{html.escape(label or _BADGE_LABEL.get(kind, kind))}</span>"


def _tile(kind, label, value, note=""):
    zero = " zero" if value in (0, "0") else ""
    v = f"{value:,}" if isinstance(value, int) else html.escape(str(value))
    return (f"<div class='tile t-{kind}{zero}'><div class=label>{html.escape(label)}</div>"
            f"<div class=value>{v}</div><div class=note>{note}</div></div>")


def _html(summary, result, illustrations) -> str:
    m, s = summary["meta"], summary["summary"]
    e = html.escape
    sc = s["severity_counts"]
    n_items = m["n_items"]
    per_item = summary.get("per_item", {})
    items_sev = {sev: sum(1 for k, c in per_item.items() if k != "(dataset)" and c.get(sev)) for sev in SEVERITIES}
    deps = s.get("depends_on") or {}
    dep_by_sev = Counter()
    for c in deps.values():
        dep_by_sev.update(c)
    crash_by_sev = Counter(f["severity"] for f in result["findings"] if f.get("category") == "check-error")
    prev = summary.get("compare", {})
    prev_sc = prev.get("previous_severity_counts") or {}
    by_check = defaultdict(list)
    for f in result["findings"]:
        by_check[f["check"]].append(f)
    check_qs = {}
    for cid, fs in by_check.items():
        qs = set()
        for f in fs:
            d = (f.get("evidence") or {}).get("depends_on") or []
            qs.update([d] if isinstance(d, str) else map(str, d))
        check_qs[cid] = sorted(qs)

    def qchips(qs):
        return " ".join(f"<span class=qref>{e(q)}</span>" for q in qs)

    def note(sev):
        parts = [f"in {items_sev[sev]:,} item{'s' if items_sev[sev] != 1 else ''}"]
        if sev in prev_sc:
            d = sc[sev] - prev_sc[sev]
            if d:
                parts.append(f"<span class={'delta-up' if d > 0 else 'delta-down'}>{'▲' if d > 0 else '▼'} {abs(d):,} vs "
                             f"{e(str(prev.get('previous') or 'previous'))}</span>")
        if crash_by_sev.get(sev):
            parts.append(f"{crash_by_sev[sev]:,} from crashed checks")
        if dep_by_sev.get(sev):
            parts.append(f"{dep_by_sev[sev]:,} rest on open questions")
        return " · ".join(parts)

    title = f"QA/QC run: {m['suite']} {m.get('suite_version', '')}".strip()
    H = [f"<!doctype html><html lang=en><meta charset='utf-8'><meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<meta name=color-scheme content='light dark'><title>{e(title)}</title><style>{REPORT_CSS}</style>",
         f"<h1>{e(title)}</h1>",
         f"<p class=sub>Data <code>{e(m['data_dir'])}</code> · subset <b>{e(m['subset'])}</b> · {n_items:,} items · "
         f"run {e(m['run_at'])} · {summary['seconds']} s"
         + (f" · compared with {e(str(prev.get('previous') or 'previous run'))}" if prev else "") + "</p>",
         "<div class=tiles>",
         _tile("error", "Errors", sc["error"], note("error")),
         _tile("warning", "Warnings", sc["warning"], note("warning")),
         _tile("info", "Info", sc["info"], note("info")),
         _tile("ok", "Items without findings", n_items - s["items_with_findings"],
               f"of {n_items:,}" + (f" ({100 * (n_items - s['items_with_findings']) / n_items:.0f}%)" if n_items else "")),
         "</div>"]

    crashed = [c for c in summary["checks"] if c["status"] == "check-error"]
    if crashed:
        H.append(f"<div class='callout c-error'><p class=title>{badge('checkerr')} {len(crashed)} check(s) crashed. "
                 "Their results are incomplete, not clean.</p><p>"
                 + ", ".join(f"<a href='#{e(c['id'])}'>{e(c['id'])}</a> ({c.get('errors', 0)} item(s))" for c in crashed)
                 + ". Tracebacks are in the findings below and in findings.jsonl.</p></div>")
    if summary["load_failures"]:
        H.append(f"<div class='callout c-error'><p class=title>{badge('error', 'load failure')} "
                 f"{len(summary['load_failures'])} item(s) failed to load with at least one loader</p>"
                 "<p>See summary.json → load_failures. A structure check should also report these.</p></div>")
    if summary["unclaimed_items"]:
        u = summary["unclaimed_items"]
        H.append(f"<div class='callout c-warning'><p class=title>{badge('warning', 'unclaimed')} "
                 f"{len(u)} item(s) matched no loader and were not checked</p><p>"
                 + ", ".join(f"<code>{e(x)}</code>" for x in u[:15]) + (" …" if len(u) > 15 else "") + "</p></div>")
    if deps:
        H.append("<div class='callout c-question'><p class=title>Findings that rest on open assumptions</p><p>"
                 + " · ".join(f"<span class=qref>{e(q)}</span> {sum(c.values()):,} finding(s)" for q, c in deps.items())
                 + ". Their severity or existence changes if the assumption does (evidence.depends_on).</p></div>")

    delta = prev.get("delta", {})
    H.append("<h2>Checks</h2><table><tr><th>Check</th><th>Severity</th><th>Status</th><th class=num>Items</th>"
             "<th class=num>Findings</th>" + ("<th class=num>Δ prev</th>" if delta else "")
             + "<th>Category</th><th>Description</th></tr>")
    for c in summary["checks"]:
        cid, n = c["id"], c["n"]
        quiet = c["status"] == "ok" and n == 0
        idcell = (e(cid) if quiet else f"<a href='#{e(cid)}'>{e(cid)}</a>") + (" " + qchips(check_qs[cid]) if check_qs.get(cid) else "")
        sev = e(c["severity"]) if quiet else badge(c["severity"])
        st = {"check-error": badge("checkerr"), "skipped": badge("skipped")}.get(c["status"], e(c["status"]))
        num = f"<b>{n:,}</b>" if n and c["severity"] in ("error", "warning") else f"{n:,}"
        d = ""
        if delta:
            dv = delta.get(cid, "")
            cls = " delta-up" if isinstance(dv, int) and dv > 0 else " delta-down" if isinstance(dv, int) and dv < 0 else ""
            d = f"<td class='num{cls}'>{e(f'{dv:+,}' if isinstance(dv, int) and dv else str(dv))}</td>"
        H.append(f"<tr{' class=muted' if quiet else ''}><td>{idcell}</td><td>{sev}</td><td>{st}</td>"
                 f"<td class=num>{c['items_checked']:,}</td><td class=num>{num}</td>{d}"
                 f"<td>{e(c['category'])}</td><td>{e(c['description'])}</td></tr>")
    H.append("</table>")
    if prev.get("removed"):
        H.append(f"<p class=sub>Checks removed since the previous run: {e(', '.join(prev['removed']))}.</p>")

    H.append("<h2>Findings by check</h2>")
    shown = 0
    for c in summary["checks"]:
        fs = by_check.get(c["id"])
        if not fs:
            continue
        shown += 1
        fs = sorted(fs, key=lambda f: _SEV_RANK.get(f["severity"], 9))
        H.append(f"<h3 id='{e(c['id'])}'>{badge(c['severity'])} {e(c['id'])}: {e(c['description'])} "
                 f"<span class=sub>({len(fs):,})</span> {qchips(check_qs.get(c['id'], []))}</h3>")
        for f, snippet in illustrations.get(c["id"], []):
            loc = f" @ <code>{e(json.dumps(f['location'], default=repr))}</code>" if f.get("location") is not None else ""
            H.append(f"<div class='card f-{f['severity']}'><h4>{badge(f['severity'])} <code>{e(str(f['item']))}</code>{loc}</h4>"
                     f"<p>{e(f['message'])}</p>" + (f"<div class=frame>{snippet}</div>" if snippet else "") + "</div>")
        rows = ["<table><tr><th>Severity</th><th>Item</th><th>Location</th><th>Value</th><th>Expected</th><th>Message</th></tr>"]
        for f in fs[:50]:
            tb = (f.get("evidence") or {}).get("traceback")
            rows.append(f"<tr><td>{badge(f['severity'])}</td><td><code>{e(str(f['item']))}</code></td>"
                        f"<td>{e(json.dumps(f['location'], default=repr))[:200]}</td><td>{e(json.dumps(f['value'], default=repr))[:200]}</td>"
                        f"<td>{e(json.dumps(f['expected'], default=repr))[:200]}</td><td>{e(f['message'])[:500]}"
                        + (f"<pre>{e(tb)}</pre>" if tb else "") + "</td></tr>")
        if len(fs) > 50:
            rows.append(f"<tr><td colspan=6 class=sub>… {len(fs) - 50:,} more in findings.jsonl</td></tr>")
        rows.append("</table>")
        if len(fs) > 10 or illustrations.get(c["id"]):
            H.append(f"<details><summary>All {len(fs):,} findings"
                     + (" (first 50 shown; the rest are in findings.jsonl)" if len(fs) > 50 else "") + "</summary>")
            H.extend(rows)
            H.append("</details>")
        else:
            H.extend(rows)
    if not shown:
        H.append(f"<div class='callout c-info'><p class=title>{badge('ok', 'clean')} No findings.</p></div>")
    H.append("<details><summary>Configuration used for this run</summary><pre>"
             + e(json.dumps(m.get("config", {}), indent=2, default=repr)) + "</pre></details>")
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
