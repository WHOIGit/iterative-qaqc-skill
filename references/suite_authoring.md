# Writing the check suite

The suite is an ordinary installable Python package (a uv project) created by `scripts/scaffold_suite.py`. It vendors `_framework.py` (a copy of `scripts/qcframework.py`), so it has no dependency on this skill once built. Everything below is about the package's own modules.

## Contents
1. Setup and dependencies
2. Loaders
3. Checks
4. Illustrators
5. Config
6. Running
7. Tests and fault fixtures
8. Patterns for awkward data
9. Quality bar for a check

## 1. Setup and dependencies

```bash
python3 <skill>/scripts/scaffold_suite.py <name> qaqc/<name> --description "QA/QC for <what>"
cd qaqc/<name>
uv sync                       # creates .venv; installs the package editable + dev group (pytest)
uv add <deps...>              # any library a check needs: pillow, numpy, pandas, xarray, h5py, pyarrow,
                              # librosa, pydicom, lxml, jsonschema, rasterio, shapely, pypdf, chardet, ...
uv run <name> list
```

If `uv` isn't installed: `python3 -m venv .venv && .venv/bin/pip install -e . pytest` and declare deps in `pyproject.toml` by hand. Don't install uv itself during the run; list it as an optional follow-up.

Use whatever library makes a check correct and simple; that's the point of the venv. Before adding an unfamiliar package, check provenance (publisher, repository, age, downloads); prefer well-known libraries. Keep heavy optional dependencies isolated in one module so the rest of the suite still imports if they're missing — or just declare them; a reliable install matters more than a small one.

Use the same venv for exploration scripts (`uv run --project qaqc/<name> python qaqc/explore/01_x.py`), so what you learned while exploring runs in the same environment as the checks.

## 2. Loaders

A loader turns an item (a file, or a directory if `dirs=True`) into an object. Lazy, cached per item, released after the item's checks run.

```python
from ._framework import loader

@loader("image", applies_to=["*.png", "*.jpg", "*.jpeg", "*.tif*"])
def load_image(path):
    from PIL import Image
    im = Image.open(path)
    im.load()                       # force decode so truncation errors surface here
    return im

@loader("zarr", applies_to="*.zarr", dirs=True)   # a directory that is one logical item
def load_zarr(path):
    import xarray as xr
    return xr.open_zarr(path)
```

- One loader per *representation*, not per check. Several loaders may apply to one item ("bytes", "text", "json").
- Match by content where extension is unreliable: `applies_to=lambda item: item.head(8).startswith(b"\x89HDF")`.
- A loader failure is recorded; checks calling `item.get("x")` are skipped for that item and the failure is listed in the report. Always also write an explicit **parse check** per loader so a failure becomes a proper finding with a useful message:

```python
@check("STRUCT-IMG-001", "Image decodes fully", category="structure", severity="error", applies_to=["*.png", "*.jp*g"])
def image_decodes(item):
    try:
        item.get("image")
    except LoadError as e:
        yield Finding("image does not decode", value=e.msg)
```

- Items no loader claims are reported as "unclaimed": that's how unexpected file types in future deliveries get noticed.
- For huge files, return a lazy handle (memory-mapped array, open dataset, file object + index) rather than reading everything.

## 3. Checks

```python
from ._framework import check, Finding, LoadError

@check("AUD-CLIP-001", "Audio not clipped (>0.1% samples at full scale)",
       category="validity", severity="warning", applies_to="*.wav")
def clipping(item):
    sig, sr = item.get("audio")
    frac = float((abs(sig) >= CONFIG["full_scale"]).mean())
    if frac > CONFIG["max_clip_frac"]:
        yield Finding("clipped samples", value=round(frac, 5), expected=f"<= {CONFIG['max_clip_frac']}",
                      location={"first_clip_s": float(first_idx / sr)}, evidence={"sample_rate": sr})
```

- `scope="item"` (default): `fn(item)`, run once per matching item. `item.rel`, `item.path`, `item.size`, `item.head(n)`, `item.sha256()`, `item.get(loader)`, `item.try_get(loader)`.
- `scope="dataset"`: `fn(ds)`, run once. Iterate `ds` (items), `ds.get(rel, loader)` (LRU-cached), `ds.with_loader(name)`. Use for cross-item checks: duplicates, schema drift between files, coverage, sequences, referential integrity, distribution shift. For large collections, compute per-item summaries in a cheap pass rather than holding everything.
- Return/yield `Finding`s. `location` can be anything JSON-able that pinpoints the problem (row, byte offset, JSON pointer, bounding box, time range, page number, variable name). `evidence` is a dict of supporting facts — whatever someone (or a model reasoning over findings later) needs to judge the finding without rerunning code.
- For contiguous runs (a 300-row flatline, a 2-minute silent segment) emit one finding for the run, not one per element.
- A check that raises becomes a `check-error` finding (severity error) with a traceback; the run continues. Treat any check-error as a bug to fix before the next iteration.
- IDs: `AREA-WHAT-NNN`, stable across iterations. If a check's meaning changes substantially, retire the id and make a new one.

## 4. Illustrators

Optional per check; the HTML report shows up to `max_examples` illustrated findings per check (most severe first, spread across items). Return a matplotlib Figure, PIL Image, PNG bytes, a Path to an image, or a text/HTML snippet.

```python
@illustrate("AUD-CLIP-001")
def show_clip(f, ds):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sig, sr = ds.get(f["item"], "audio")
    t0 = f["location"]["first_clip_s"]
    ...
    return fig
```

Good illustrations show the problem *in context* with the expectation marked: the time window around a spike with the threshold line; the image with the bad region boxed; the text snippet with the offending span highlighted; the table rows around the bad row; a map with the misplaced point and its neighbours. Keep them small. Render a few and look at them before calling them done.

## 5. Config

Put thresholds and vocabularies in a module-level `CONFIG` dict in the module that uses them, each with a comment saying where the value came from (`# instrument manual p.12`, `# CF conventions`, `# data's own README`, `# empirical: 99.9th pct of dev set, revisit`, `# assumption Q-004`). For a value that rests on an open question, use the question id, and have findings that depend on it carry `evidence={"depends_on": ["Q-004"]}`. Answering the question then means changing that value and rerunning. The run records all CONFIG values; users override with `--config overrides.json` (`{"<pkg>.<module>": {"key": value}}`).

## 6. Running

```bash
uv run <name> run DATA --out qaqc/runs/v1/dev     --split qaqc/split.json --subset dev
uv run <name> run DATA --out qaqc/runs/v1/holdout --split qaqc/split.json --subset holdout
uv run <name> run DATA --out qaqc/runs/v1/all
uv run <name> run DATA --out qaqc/runs/v2/all --compare qaqc/runs/v1/all/summary.json
```

Outputs per run: `findings.jsonl` (one JSON object per finding: check, category, severity, item, location, value, expected, message, evidence), `summary.json` (run metadata, config, per-check counts/timing/status, load failures, unclaimed items, per-item counts, deltas), `report.html` (self-contained, with illustrations). These are designed to be read by a model as well as a person: analyse them with small scripts (`jq`, Python) rather than reading the whole JSONL into context.

## 7. Tests and fault fixtures

`tests/faults/<case>/data/` holds a small dataset with known faults; `tests/faults/<case>/expect.json` says `{"must_fire": [...], "must_not_fire": [...]}`. Include at least one **clean** case (`must_fire: []`, `must_not_fire: [all ids]` or the ones most prone to false alarms). `uv run pytest` runs all of them. Fixtures must be small (KBs where possible), and synthetic by default: build them by imitating the real data's structure, not by copying it. Real data might be sensitive or not the user's to redistribute. If a fault can only be reproduced realistically from real data, keep that fixture outside the package (e.g. `qaqc/fault_injection/`) and add a question about whether it may be included.

## 8. Patterns for awkward data

- **One giant file** (a database dump, a big HDF5, a single long log): items are still files, but checks iterate internal units (tables, groups, variables, sessions). Within-file holdout: record the rule in `split.json` (e.g. `{"unit": "group", "holdout_groups": [...]}`) and have checks read `CONFIG["holdout_groups"]` via `--config`, or export holdout units to a separate scratch folder for evaluation.
- **Paired/sidecar files** (image + JSON label, data + .meta, shapefile parts): make a dataset-scope check for pairing, and in item checks use `ds`-free logic: `item.path.with_suffix(".json")`.
- **Directory-as-item** (Zarr, DICOM series, BagIt bags, git repos, software build outputs): `@loader(..., dirs=True)` with an `applies_to` that recognises the directory.
- **Non-file sources** (database, API): write a loader that takes a small connection/manifest file in the data folder (e.g. `source.toml`) and returns a handle; checks query through it. Keep credentials out of the package.
- **Streams/long time series**: chunked reading inside the loader; checks operate on chunks and emit run-level findings.
- **Text/documents**: loaders for extracted text, structure (pages, headings), and metadata separately.

## 9. Quality bar for a check

A check is done when:
- it fires on a fault fixture that represents what it's meant to catch, and not on a clean fixture;
- its findings name where and what, and carry enough evidence to judge them without rerunning code;
- its thresholds are in CONFIG with sources, not tuned to this batch's min/max;
- it handles the item types it claims (or narrows `applies_to`) without crashing, and runs in reasonable time on the full data;
- its description says what's wrong in plain words, so a person scanning the report understands it.
