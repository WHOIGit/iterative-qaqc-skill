#!/usr/bin/env python3
"""Guard raw data against modification. Standard library only.

  raw_guard.py snapshot <raw_dir> <out_dir> [--lock]   checksum every file in raw_dir (non-recursive by default)
  raw_guard.py verify   <raw_dir> <out_dir>            re-checksum and compare; exit 1 on any difference
  raw_guard.py unlock   <raw_dir> <out_dir>            restore the permissions recorded at snapshot time

Options: --recursive (include subfolders; out_dir is always skipped), --glob PATTERN (default '*').
Writes <out_dir>/raw_checksums.sha256 (shasum -c compatible) and <out_dir>/raw_permissions.json.
"""
import argparse, hashlib, json, os, stat, sys
from pathlib import Path


def files(raw: Path, out: Path, pattern: str, recursive: bool):
    it = raw.rglob(pattern) if recursive else raw.glob(pattern)
    out = out.resolve()
    for p in sorted(it):
        rp = p.resolve()
        if p.is_file() and out not in rp.parents and rp != out and not p.name.startswith("."):
            yield p


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["snapshot", "verify", "unlock"])
    ap.add_argument("raw_dir"); ap.add_argument("out_dir")
    ap.add_argument("--lock", action="store_true", help="snapshot: also remove write permission")
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--glob", default="*")
    a = ap.parse_args()
    raw, out = Path(a.raw_dir), Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sums, perms = out / "raw_checksums.sha256", out / "raw_permissions.json"

    if a.cmd == "snapshot":
        fs = list(files(raw, out, a.glob, a.recursive))
        lines = [f"{sha256(p)}  {p.relative_to(raw)}" for p in fs]
        sums.write_text("\n".join(lines) + "\n")
        perms.write_text(json.dumps({str(p.relative_to(raw)): stat.S_IMODE(p.stat().st_mode) for p in fs}, indent=1))
        if a.lock:
            for p in fs:
                os.chmod(p, stat.S_IMODE(p.stat().st_mode) & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        print(f"snapshot: {len(fs)} files -> {sums}" + (" (locked read-only)" if a.lock else ""))

    elif a.cmd == "verify":
        bad = 0
        for line in sums.read_text().splitlines():
            if not line.strip():
                continue
            h, name = line.split("  ", 1)
            p = raw / name
            ok = p.exists() and sha256(p) == h
            bad += not ok
            print(f"{name}: {'OK' if ok else 'CHANGED OR MISSING'}")
        print("ALL RAW FILES UNCHANGED" if not bad else f"{bad} RAW FILE(S) CHANGED")
        sys.exit(1 if bad else 0)

    else:
        for name, mode in json.loads(perms.read_text()).items():
            os.chmod(raw / name, mode)
        print("permissions restored")


if __name__ == "__main__":
    main()
