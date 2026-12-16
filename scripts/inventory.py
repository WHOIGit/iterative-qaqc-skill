#!/usr/bin/env python3
"""First-look inventory of an arbitrary data folder. Standard library only; reads only
file heads (plus full hashes if --hash). Makes no assumption about data type.

  inventory.py DATA_DIR [--out inventory.json] [--hash] [--sample 3]

Reports: counts/sizes by extension and by sniffed type, extension/content mismatches,
empty files, hidden files, symlinks, directory depth and fan-out, filename token patterns
(e.g. st{A}_{date}.csv), text encoding guesses, line-ending mix, and byte-identical
duplicates (--hash). Prints a readable summary and writes full JSON.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

MAGIC = [  # (offset, bytes, type)
    (0, b"\x89PNG\r\n\x1a\n", "png"), (0, b"\xff\xd8\xff", "jpeg"), (0, b"GIF8", "gif"),
    (0, b"II*\x00", "tiff"), (0, b"MM\x00*", "tiff"), (0, b"BM", "bmp"), (0, b"RIFF", "riff(wav/avi/webp)"),
    (0, b"%PDF", "pdf"), (0, b"PK\x03\x04", "zip(docx/xlsx/jar/...)"), (0, b"\x1f\x8b", "gzip"),
    (0, b"BZh", "bzip2"), (0, b"\xfd7zXZ\x00", "xz"), (0, b"7z\xbc\xaf\x27\x1c", "7z"), (0, b"(\xb5/\xfd", "zstd"),
    (0, b"\x89HDF\r\n\x1a\n", "hdf5/netcdf4"), (0, b"CDF\x01", "netcdf3"), (0, b"CDF\x02", "netcdf3-64"),
    (0, b"PAR1", "parquet"), (0, b"ARROW1", "arrow"), (0, b"SQLite format 3\x00", "sqlite"),
    (0, b"\xd0\xcf\x11\xe0", "ole2(xls/doc/msg)"), (0, b"fLaC", "flac"), (0, b"OggS", "ogg"), (0, b"ID3", "mp3"),
    (4, b"ftyp", "mp4/mov/heic"), (0, b"\x1aE\xdf\xa3", "matroska/webm"), (128, b"DICM", "dicom"),
    (0, b"SIMPLE  =", "fits"), (0, b"\x93NUMPY", "npy"), (0, b"\x80", "pickle?"), (0, b"\x7fELF", "elf-binary"),
    (0, b"GRIB", "grib"), (0, b"Obj\x01", "avro"), (0, b"ORC", "orc"), (0, b"{\\rtf", "rtf"),
]


def sniff(head: bytes) -> str:
    for off, sig, t in MAGIC:
        if head[off:off + len(sig)] == sig:
            return t
    if not head:
        return "empty"
    sample = head[:4096]
    if b"\x00" in sample and not (sample.startswith(b"\xff\xfe") or sample.startswith(b"\xfe\xff")):
        return "binary(unknown)"
    try:
        txt = sample.decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError as e:
        if e.start > len(sample) - 4:  # multibyte char cut at buffer end
            txt, enc = sample[:e.start].decode("utf-8", "replace"), "utf-8"
        else:
            txt, enc = sample.decode("latin-1"), "non-utf8(latin-1?)"
    s = txt.lstrip("﻿ \t\r\n")
    kind = "text"
    if s[:1] in "{[":
        kind = "json?"
    elif s.startswith("<?xml") or s.startswith("<"):
        kind = "xml/html?"
    elif s.startswith("---") or re.match(r"^[A-Za-z_][\w-]*:\s", s):
        kind = "yaml/keyvalue?"
    else:
        lines = [l for l in s.splitlines()[:20] if l.strip()]
        for d, name in ((",", "csv?"), ("\t", "tsv?"), (";", "ssv?"), ("|", "psv?")):
            counts = [l.count(d) for l in lines]
            if len(lines) >= 2 and counts[0] > 0 and len(set(counts)) <= 2:
                kind = name
                break
    return f"{kind}[{enc}]"


def name_pattern(name: str) -> str:
    stem = re.sub(r"\d{4}-\d{2}-\d{2}", "{date}", name)
    stem = re.sub(r"\d{8}T?\d{0,6}", "{datetime}", stem)
    stem = re.sub(r"\d+", "{n}", stem)
    return stem


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data_dir")
    ap.add_argument("--out")
    ap.add_argument("--hash", action="store_true", help="hash full contents to find duplicates (reads every byte)")
    ap.add_argument("--sample", type=int, default=3, help="example paths to list per group")
    a = ap.parse_args()
    root = Path(a.data_dir).resolve()

    files, hidden, symlinks, broken = [], [], [], []
    dir_fanout = {}
    for dp, dns, fns in os.walk(root):
        dir_fanout[Path(dp).relative_to(root).as_posix() or "."] = (len(dns), len(fns))
        for fn in fns:
            p = Path(dp) / fn
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                symlinks.append(rel)
                if not p.exists():
                    broken.append(rel)
                    continue
            if any(part.startswith(".") for part in Path(rel).parts):
                hidden.append(rel)
                continue
            files.append(p)

    by_ext, by_type, mismatch, sizes, encs, eol = defaultdict(list), defaultdict(list), [], [], Counter(), Counter()
    patterns = defaultdict(list)
    hashes = defaultdict(list)
    recs = []
    ext_expect = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".tif": "tiff", ".tiff": "tiff",
                  ".pdf": "pdf", ".zip": "zip", ".gz": "gzip", ".nc": "netcdf", ".h5": "hdf5", ".hdf5": "hdf5",
                  ".parquet": "parquet", ".sqlite": "sqlite", ".db": "sqlite", ".xlsx": "zip", ".docx": "zip",
                  ".json": "json", ".csv": "csv", ".tsv": "tsv", ".xml": "xml", ".wav": "riff", ".dcm": "dicom",
                  ".npy": "npy", ".fits": "fits", ".flac": "flac", ".mp4": "mp4", ".mov": "mp4"}
    for p in files:
        rel = p.relative_to(root).as_posix()
        size = p.stat().st_size
        with open(p, "rb") as f:
            head = f.read(4096)
        t = sniff(head)
        ext = p.suffix.lower() or "(none)"
        by_ext[ext].append(rel)
        by_type[t].append(rel)
        sizes.append(size)
        if "[" in t:
            encs[t.split("[")[1].rstrip("]")] += 1
            crlf, lf = head.count(b"\r\n"), head.count(b"\n")
            eol["crlf" if crlf and crlf == lf else "lf" if lf and not crlf else "mixed" if crlf else "none"] += 1
        exp = ext_expect.get(ext)
        if exp and t != "empty" and exp.split("/")[0] not in t:
            mismatch.append((rel, ext, t))
        patterns[(str(Path(rel).parent), name_pattern(p.name))].append(rel)
        if a.hash:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            hashes[h.hexdigest()].append(rel)
        recs.append(dict(path=rel, size=size, ext=ext, sniffed=t))

    dups = [v for v in hashes.values() if len(v) > 1]
    out = dict(root=str(root), n_files=len(files), total_bytes=sum(sizes),
               size_stats=dict(min=min(sizes), median=statistics.median(sizes), max=max(sizes)) if sizes else {},
               by_extension={k: len(v) for k, v in sorted(by_ext.items(), key=lambda kv: -len(kv[1]))},
               by_sniffed_type={k: len(v) for k, v in sorted(by_type.items(), key=lambda kv: -len(kv[1]))},
               extension_content_mismatch=mismatch, empty_files=by_type.get("empty", []),
               hidden=hidden, symlinks=symlinks, broken_symlinks=broken, text_encodings=dict(encs), line_endings=dict(eol),
               name_patterns=[dict(dir=d, pattern=pat, n=len(v), examples=v[:a.sample])
                              for (d, pat), v in sorted(patterns.items(), key=lambda kv: -len(kv[1]))],
               max_depth=max((len(Path(r["path"]).parts) for r in recs), default=0),
               directories=len(dir_fanout), duplicate_groups=dups if a.hash else "not computed (use --hash)",
               files=recs)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=2))

    print(f"{root}\n  {len(files)} files, {sum(sizes):,} bytes, {len(dir_fanout)} dirs, max depth {out['max_depth']}")
    if sizes:
        print(f"  size min/median/max: {min(sizes):,} / {int(statistics.median(sizes)):,} / {max(sizes):,}")
    print("  by extension:", ", ".join(f"{k}:{v}" for k, v in list(out["by_extension"].items())[:15]))
    print("  by content:  ", ", ".join(f"{k}:{v}" for k, v in list(out["by_sniffed_type"].items())[:15]))
    if encs:
        print("  text encodings:", dict(encs), " line endings:", dict(eol))
    print(f"  name patterns ({len(out['name_patterns'])}):")
    for np_ in out["name_patterns"][:12]:
        print(f"    {np_['n']:>6}  {np_['dir']}/{np_['pattern']}   e.g. {np_['examples'][0]}")
    for label, v in (("ext/content mismatches", mismatch), ("empty files", out["empty_files"]), ("hidden", hidden),
                     ("symlinks", symlinks), ("broken symlinks", broken)):
        if v:
            print(f"  {label}: {len(v)}  e.g. {v[:a.sample]}")
    if a.hash:
        print(f"  duplicate groups: {len(dups)}" + (f"  e.g. {dups[:2]}" if dups else ""))


if __name__ == "__main__":
    main()
