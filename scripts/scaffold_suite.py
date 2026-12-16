#!/usr/bin/env python3
"""Create an installable QA/QC check-suite package (uv project) that uses qcframework.

  scaffold_suite.py NAME DEST [--description TEXT] [--python 3.11] [--force]

Creates DEST/ with:
  pyproject.toml            name NAME, console script NAME -> <pkg>.cli:main, no deps yet
  README.md                 stub, to be filled in
  src/<pkg>/__init__.py     __version__
  src/<pkg>/_framework.py   copy of qcframework.py (do not edit; re-copy to upgrade)
  src/<pkg>/cli.py
  src/<pkg>/loaders.py      example loader (raw bytes) — replace/extend
  src/<pkg>/checks_basic.py integrity checks that apply to any file
  tests/test_suite.py       pytest: suite imports, ids unique, fault fixtures caught
  tests/faults/             put fault-injection fixtures here (see references/vetting.md)
Then: cd DEST && uv sync   (or python -m venv .venv && .venv/bin/pip install -e .)
Standard library only.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

PYPROJECT = """[project]
name = "{name}"
version = "0.1.0"
description = "{description}"
readme = "README.md"
requires-python = ">={python}"
dependencies = []

[project.scripts]
{name} = "{pkg}.cli:main"

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/{pkg}"]
"""

INIT = '''"""{description}"""
__version__ = "0.1.0"
'''

CLI = '''import sys
from ._framework import main as _main


def main(argv=None):
    sys.exit(_main("{pkg}", argv))


if __name__ == "__main__":
    main()
'''

LOADERS = '''"""Loaders turn an item (file or directory) into an object checks can inspect.

Each loader is lazy and cached per item; a failure is recorded and surfaces to the
calling check as LoadError. Register one loader per representation you need, e.g.
"text", "json", "image", "table", "netcdf", "audio". Narrow `applies_to` so a loader
only claims items it should be able to read; an item no loader claims is reported.
"""
from pathlib import Path
from ._framework import loader


@loader("bytes", applies_to="*")
def load_bytes(path: Path) -> bytes:
    return path.read_bytes()
'''

BASIC = '''"""Integrity checks that make sense for any file. Keep, tune, or delete as appropriate."""
from collections import defaultdict
from ._framework import check, Finding

CONFIG = {{
    "min_bytes": 1,          # empty files are almost always a problem
}}


@check("INTEG-EMPTY-001", "File is not empty", category="integrity", severity="error")
def not_empty(item):
    if not item.is_dir and item.size < CONFIG["min_bytes"]:
        yield Finding("file is empty or below minimum size", value=item.size, expected=f">= {{CONFIG['min_bytes']}} bytes")


@check("INTEG-DUP-001", "No byte-identical duplicate files", category="uniqueness", severity="warning", scope="dataset")
def duplicate_files(ds):
    by_hash = defaultdict(list)
    for it in ds:
        if not it.is_dir:
            by_hash[(it.size, it.sha256())].append(it.rel)
    for (size, h), rels in by_hash.items():
        if len(rels) > 1 and size > 0:
            for r in rels[1:]:
                yield Finding("byte-identical to another file", item=r, value=h[:16], expected="unique content",
                              evidence={"duplicate_of": rels[0], "all": rels})
'''

TESTS = '''"""Regression tests for the suite. Run: uv run pytest"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from {pkg} import _framework as fw

FAULTS = Path(__file__).parent / "faults"


def test_suite_imports_and_ids_unique():
    fw.import_suite("{pkg}")
    assert fw._CHECKS, "no checks registered"
    for cid in fw._CHECKS:
        assert cid == cid.strip() and " " not in cid


def _cases():
    # tests/faults/<case>/expect.json: {{"must_fire": ["CHECK-ID", ...], "must_not_fire": [...]}}
    # tests/faults/<case>/data/ : the fixture data
    if not FAULTS.exists():
        return []
    return sorted(p for p in FAULTS.iterdir() if (p / "expect.json").exists())


@pytest.mark.parametrize("case", _cases(), ids=lambda p: p.name)
def test_fault_fixture(case, tmp_path):
    exp = json.loads((case / "expect.json").read_text())
    out = tmp_path / "out"
    subprocess.run([sys.executable, "-m", "{pkg}.cli", "run", str(case / "data"), "--out", str(out),
                    "--fail-on", "never", "--no-illustrations"], check=True)
    fired = {{json.loads(l)["check"] for l in (out / "findings.jsonl").read_text().splitlines() if l.strip()}}
    assert "check-error" not in {{json.loads(l)["category"] for l in (out / "findings.jsonl").read_text().splitlines() if l.strip()}}
    missing = set(exp.get("must_fire", [])) - fired
    unwanted = set(exp.get("must_not_fire", [])) & fired
    assert not missing, f"faults not detected: {{missing}}"
    assert not unwanted, f"false alarms: {{unwanted}}"
'''

README = """# {name}

{description}

QA/QC check suite generated with the iterative-qaqc skill.

## Install

```bash
uv tool install /path/to/{name}        # or: pip install /path/to/{name}
```

## Run

```bash
{name} run DATA_DIR --out qc-out        # writes findings.jsonl, summary.json, report.html
{name} list                             # list checks
```

Exit status: 0 = no errors, 1 = error findings or a check crashed (`--fail-on warning|never` to change).

## Checks

(TODO: table of id, severity, what it detects, why, config keys and where their values came from.)

## Known limitations and unconfirmed assumptions

(TODO)
"""


def render(t: str, fmt: dict) -> str:
    for k, v in fmt.items():
        t = t.replace("{" + k + "}", v)
    return t.replace("{{", "{").replace("}}", "}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="distribution / command name, e.g. ctd-qaqc")
    ap.add_argument("dest")
    ap.add_argument("--description", default="QA/QC checks")
    ap.add_argument("--python", default="3.10")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]*", a.name):
        sys.exit("name must be lowercase letters, digits and hyphens, starting with a letter")
    pkg = a.name.replace("-", "_")
    dest = Path(a.dest)
    if dest.exists() and any(dest.iterdir()) and not a.force:
        sys.exit(f"{dest} exists and is not empty (use --force to overwrite scaffold files)")
    src = dest / "src" / pkg
    src.mkdir(parents=True, exist_ok=True)
    (dest / "tests" / "faults").mkdir(parents=True, exist_ok=True)
    fmt = dict(name=a.name, pkg=pkg, description=a.description.replace('"', "'"), python=a.python)
    files = {
        dest / "pyproject.toml": PYPROJECT, dest / "README.md": README, src / "__init__.py": INIT,
        src / "cli.py": CLI, src / "loaders.py": LOADERS, src / "checks_basic.py": BASIC,
        dest / "tests" / "test_suite.py": TESTS,
    }
    for p, t in files.items():
        if p.exists() and not a.force:
            continue
        p.write_text(render(t, fmt))
    shutil.copy2(HERE / "qcframework.py", src / "_framework.py")
    (dest / ".gitignore").write_text(".venv/\n__pycache__/\n*.egg-info/\ndist/\nqc-out/\n")
    print(f"scaffolded {a.name} at {dest} (package {pkg})")
    print(f"next: cd {dest} && uv sync && uv run {a.name} list")


if __name__ == "__main__":
    main()
