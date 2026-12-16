# Idea catalog for QA/QC checks

A prompt for thinking, not a checklist to complete. Data can be anything; checks can be anything that can be coded. Use Part 1 (dimensions that apply to every kind of data) to structure exploration, Part 2 for cues specific to what you found, Part 3 for lessons on not fooling yourself. Record in the log which ideas you considered and why you dropped any.

## Contents
- Part 1. Universal quality dimensions
- Part 2. Cues by kind of data
- Part 3. Hard-won lessons

---

## Part 1. Universal quality dimensions

For each, ask: what would "wrong" look like *for this data*, and how would code detect it?

1. **Integrity** — Is each item intact? Opens/decodes fully, not truncated, checksums match manifests, archives extract, no zero-byte or placeholder files, no partial writes (size multiples, end markers, footers).
2. **Format conformance** — Does it follow the format/spec/schema it claims? Extension matches content; version of format; required structure present (schema, keys, headers, attributes, chunks, tags); validates against a schema/standard if one exists (JSON Schema, XSD, CF, DICOM IOD, BagIt, OpenAPI, FHIR...).
3. **Completeness** — Is everything that should be there, there? Missing items (expected set from a manifest, a naming sequence, a design, a period), missing parts within items (fields, channels, pages, frames, variables), missing values and what "missing" means (not collected vs. zero vs. unknown vs. withheld). Look for the rule that explains missingness.
4. **Validity** — Are values allowed? Types, enumerations/controlled vocabularies, formats (IDs, dates, emails, codes), physical or logical limits, sentinels (-999, 9999, 1e-10, 0, "NA", fill values, black frames, silence) and whether anything treats them as real values.
5. **Accuracy / plausibility** — Are values believable? Against domain knowledge, reference data, external authorities (read-only, cached), redundant measurements, physical laws, rate limits, neighbours in space/time/sequence.
6. **Consistency** — Do parts agree? Within an item (totals vs parts, derived vs inputs, metadata vs content, header vs body), across items (schema, units, encodings, conventions, naming, versions), across sidecars/pairs (labels vs data, manifest vs contents).
7. **Uniqueness** — Duplicates: byte-identical, same content in different encoding, near-duplicates (perceptual hashes, fuzzy text, same record with different id), key collisions, reused identifiers.
8. **Temporal** — Timestamps parse, have timezone, monotonic where expected, no impossible/default dates (1970-01-01, 1900, 2000-01-01, future), sampling regular where expected, gaps/bursts, clock drift, DST artifacts, file mtime vs internal time.
9. **Provenance and metadata** — Who/what/when/how recorded; versions of instruments, software, models, calibrations; licences; required metadata present and consistent with data; lineage between derived and raw.
10. **Distribution and drift** — Robust outliers within comparable groups; shifts between batches/sources/periods; unexpected zero variance; unexpected discreteness or rounding; class imbalance; mode changes that signal a process change.
11. **Referential integrity** — References resolve: foreign keys, file links, URLs, cross-references, label ids, external identifiers.
12. **Sensitive content** — PII/PHI/secrets where they shouldn't be (flag without printing values), embedded credentials, unredacted fields, EXIF GPS in images. Whether it matters is a question for the user; meanwhile, flag at info.
13. **Fitness for use** — Given the stated use (publication, ML training, real-time ops, archive, regulatory submission), what would break it? Leakage between train/test, label noise, coverage gaps, resolution too coarse, latency.

## Part 2. Cues by kind of data

Many datasets mix kinds; use every section that applies.

**Tabular / records (CSV, Excel, Parquet, SQL dumps, fixed-width)** — delimiter/quoting/ragged rows; repeated headers mid-file; header drift between files; mixed types in a column; numbers as text with locale separators; leading-zero ids lost; Excel artifacts (dates turned into numbers, gene names into dates, `#REF!`, merged cells, hidden sheets); coded scales and off-scale values; key uniqueness; totals vs components; precision changes.

**Time series / signals / sensor logs** — spikes, flatlines/stuck values, step changes, rate-of-change limits, saturation/clipping, dropouts, sampling jitter, duplicated or reversed timestamps, aliasing, drift vs reference, gaps between files that should be contiguous, overlap between files that should be disjoint.

**Images / video** — decodes; dimensions, channels, bit depth, colour space consistent; corrupt/partially-grey images; blank/black/white/saturated frames; blur/focus measures; exposure histogram; duplicates and near-duplicates (perceptual hash); orientation/EXIF rotation; aspect ratio; annotations/labels outside image bounds or on wrong image; frame rate, dropped/duplicated frames, A/V sync.

**Audio** — decodes; sample rate/bit depth/channels consistent; clipping; silence/DC offset; channel swap or mono-in-stereo; duration vs metadata; hum (50/60 Hz); truncation.

**Text / documents (TXT, PDF, DOCX, HTML, OCR output)** — encoding errors/mojibake; mixed line endings; OCR garbage rate; empty or near-empty pages; language detection vs expected; boilerplate/duplicate documents; broken links; required sections present; metadata (author/date) sane; extractable text vs scanned images; PII.

**Semi-structured (JSON, XML, YAML, logs)** — parses; schema conformance; key name drift (camelCase vs snake_case), unexpected nulls vs absent keys; type drift for the same key; nesting depth; id uniqueness; log lines that don't match the log format; severity distribution; stack traces.

**Scientific arrays (NetCDF, HDF5, Zarr, FITS, GRIB, NPY)** — required variables/dimensions/attributes; conventions (CF, ACDD, FITS keywords); fill/missing values and `valid_range`; coordinate monotonicity and spacing; units attributes and magnitude checks; chunking/compression readability; variables present in some files only; NaN fraction per variable; consistency of grids across files.

**Geospatial (vector, raster, GPS tracks)** — CRS present and expected; coordinates in range; lat/lon swapped or sign-flipped (test whether flipping lands somewhere plausible and consistent with neighbours); null-island (0,0); geometry validity (self-intersections, empty geometries); points in the wrong medium (land/water); implausible speeds between fixes; raster nodata, extent, resolution alignment.

**Collections / file trees / archives** — naming convention adherence and the metadata encoded in names (vs content); expected items per group/period; orphan sidecars; unexpected file types; nested archives; symlinks; very deep paths; case-collision names; checksums vs manifest (BagIt, MD5SUMS).

**Code, configs and model artifacts** — parse/compile; required keys; version pins; secrets; model files load and have expected shapes/classes; labels/vocab files match model outputs.

**ML datasets (any modality + labels)** — label validity and balance; label noise (disagreement between annotators, model-vs-label disagreement); train/val/test leakage (duplicates or same entity across splits); coverage of important subgroups; annotation geometry sanity.

**Graphs / networks** — dangling edges; self-loops and multi-edges where not allowed; disconnected components; degree outliers; id consistency between node and edge lists.

**Surveys / forms / human-entered data** — skip-logic violations; straight-lining; impossible combinations; free text in coded fields; test entries ("asdf", "test"); duplicate submissions; completion times.

**Lab / analytical / clinical** — blanks, replicates (RPD), standards recovery; detection/quantification limits and how below-LOD is encoded; holding times; reference ranges; units (mg/dL vs mmol/L); date-of-birth/age consistency.

**Financial / transactional / inventory** — balances reconcile; totals = line items; currency codes; sign conventions; duplicate transactions; posting dates vs value dates.

## Part 3. Hard-won lessons

- **Distrust your own checks.** When a check reports a large or round number of violations, first suspect the check: sentinels counted as data, the wrong subset, a different definition, a parsing quirk. Inspect 5–10 instances by hand before believing any big count.
- **Test hypotheses before stating them.** "Blank means not recorded", "these two fields share units", "duplicates are harmless" are claims. Check each with a quick computation before it shapes a check or goes into the report.
- **Find the rule behind the pattern.** If missingness, sentinels or odd values follow a rule (a start date, an instrument period, a site), a check can encode the rule and flag only violations of it.
- **Distinguish not-collected, zero, unknown and withheld.** They're different facts; a check that conflates them is wrong.
- **Positional and implicit joins are fragile.** If two files only line up by order, verify alignment by content and flag the fragility.
- **Look at the data, not only statistics.** A plot or the raw bytes around an extreme often reveals what summaries hide (clipping, unit changes, shifted columns, black frames, mojibake).
- **Render and look at every figure**, and check its caption against what it shows.
- **Flag, don't fix.** The data owner decides corrections; checks report, with evidence and a likely cause when the evidence supports one ("likely sign flip: flipping lands on the track").
- **External lookups send data elsewhere**, so they aren't made during an unattended run. Propose them as optional follow-ups (read-only and cached, telling the user what would be sent where).
