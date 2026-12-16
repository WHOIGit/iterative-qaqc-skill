#!/usr/bin/env python3
"""Deterministic file-level dev/holdout split for a data folder.

Groups files (optionally via a regex capture group on the relative path) so that
related files land on the same side, then assigns whole groups to the holdout
until roughly --frac of files are held out. Writes a JSON manifest.

Usage:
  holdout_split.py DATA_DIR --out split.json [--frac 0.2] [--seed 42]
                   [--glob '*.csv'] [--group-regex 'REGEX'] [--min-files 5]
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SKIP_NAMES = {".DS_Store", "Thumbs.db"}


def list_files(root: Path, glob: str | None):
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name in SKIP_NAMES or any(part.startswith(".") for part in p.relative_to(root).parts):
            continue
        rel = p.relative_to(root).as_posix()
        if glob and not (fnmatch.fnmatch(p.name, glob) or fnmatch.fnmatch(rel, glob)):
            continue
        files.append(rel)
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data_dir")
    ap.add_argument("--out", required=True)
    ap.add_argument("--frac", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--glob", default=None, help="only consider files matching this pattern (name or relative path)")
    ap.add_argument("--group-regex", default=None,
                    help="regex with one capture group applied to the relative path; files with the same captured key stay together")
    ap.add_argument("--min-files", type=int, default=5,
                    help="below this many files, no holdout is made (manifest records why)")
    a = ap.parse_args()

    root = Path(a.data_dir).resolve()
    if not root.is_dir():
        sys.exit(f"not a directory: {root}")
    files = list_files(root, a.glob)

    manifest = {
        "data_dir": str(root),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "unit": "file",
        "frac": a.frac,
        "seed": a.seed,
        "glob": a.glob,
        "group_regex": a.group_regex,
        "n_files": len(files),
    }

    if len(files) < a.min_files:
        manifest.update(dev=files, holdout=[], groups={},
                        note=f"only {len(files)} files (< {a.min_files}); no file-level holdout. "
                             "Consider a within-file split (by group column or time block) or rely on fault injection.")
    else:
        groups: dict[str, list[str]] = {}
        unmatched = []
        rx = re.compile(a.group_regex) if a.group_regex else None
        for f in files:
            key = f
            if rx:
                m = rx.search(f)
                if m and m.groups():
                    key = m.group(1)
                else:
                    unmatched.append(f)
            groups.setdefault(key, []).append(f)

        keys = sorted(groups)
        rng = random.Random(a.seed)
        rng.shuffle(keys)
        target = max(1, round(a.frac * len(files)))
        holdout, held_keys = [], []
        for k in keys:
            if len(holdout) >= target:
                break
            # don't let one huge group swallow everything if it would overshoot badly
            if holdout and len(holdout) + len(groups[k]) > target * 1.5:
                continue
            holdout.extend(groups[k])
            held_keys.append(k)
        if len(held_keys) == len(keys):  # never hold out everything
            last = held_keys.pop()
            holdout = [f for f in holdout if f not in groups[last]]
        hs = set(holdout)
        manifest.update(
            dev=[f for f in files if f not in hs],
            holdout=sorted(holdout),
            n_groups=len(groups),
            holdout_groups=sorted(held_keys),
            unmatched_by_group_regex=unmatched,
        )
        if len(groups) < 3:
            manifest["note"] = (f"only {len(groups)} group(s); holdout cannot represent between-group variation well")

    manifest["fingerprint"] = hashlib.sha256("\n".join(files).encode()).hexdigest()[:16]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(manifest, indent=2))
    print(f"files={len(files)} dev={len(manifest['dev'])} holdout={len(manifest['holdout'])}"
          + (f" groups={manifest.get('n_groups')}" if "n_groups" in manifest else ""))
    if manifest.get("note"):
        print("NOTE:", manifest["note"])
    if manifest.get("unmatched_by_group_regex"):
        print(f"WARNING: {len(manifest['unmatched_by_group_regex'])} files did not match --group-regex (each is its own group)")


if __name__ == "__main__":
    main()
