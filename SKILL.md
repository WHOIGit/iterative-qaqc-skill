---
name: iterative-qaqc
description: Build, validate and iteratively refine an installable, reusable QA/QC check suite for any kind of data — tabular, images, audio, video, text/documents, JSON/XML/logs, scientific arrays (NetCDF/HDF5/Zarr), geospatial, archives, mixed file collections, or anything else. Runs unattended from start to finish. It explores the data (holding out part of it), finds quality problems, writes executable checks tailored to what it finds (any logic, any Python dependency, in a uv venv), runs them on all data and the holdout, has fresh-context subagents independently hunt for misses, false alarms and bugs, improves the checks, and repeats until few issues remain. Instead of stopping to ask, it records every open question with the assumption it made. Delivers a pip/uv-installable check package plus one report covering the findings, what the suite does and doesn't test, and the questions for the user to follow up. Use whenever someone wants QA/QC, quality control, data validation, quality checks, quality flags, sanity checks, a data audit, or "tests for this data", or hands over a folder and asks what's wrong with it, even if they just say "check this data" or "is this data any good". Prefer this skill over general dataset review or curation skills for anything about data quality.
---

# Iterative QA/QC

Goal: in one unattended run, produce (1) an installable suite of executable checks that will catch problems in *future* data of this kind, and (2) a report the user reviews afterwards. The report has three parts: the problems in *this* data that could be established without the user's input, what the suite tests and doesn't test, and the questions only the user can answer. A one-time list of problems isn't the goal. Checks tuned to what you've seen tend to overfit (hard-coded names, thresholds fitted to the observed range, rules that only describe this batch's quirks), so the loop is built around holding data out and getting independent eyes on it.

**Assume nothing about the data's type, format or domain.** It may be tables, images, audio, documents, nested JSON, binary instrument formats, a database dump, a tree of mixed files, or something you've never seen. Discover what it is from the data and whatever documentation exists. Checks can be anything that can be coded, not just range checks: decoding, schema/spec validation, cross-file consistency, sequence logic, perceptual hashing, signal analysis, text statistics, model-based detectors, reference lookups.

## Work without interrupting the user

The user should be able to start this, walk away, and come back to a finished suite and report. So **don't stop to ask questions** during the run, even when something is unclear. Instead:

1. **Record the question** in `qaqc/questions.md` (format below) the moment it comes up.
2. **Make the most defensible assumption** and keep going. Prefer assumptions that are standard for the format or domain, stated in the data's own documentation, or conservative for QA: when unsure whether something is an error or a real feature, **flag it at `warning` or `info` rather than suppress it**. A flag the user can dismiss is better than a silent miss.
3. **Make the assumption easy to change.** Put it in a `CONFIG` value, an enabled/disabled check, or a severity, tagged with the question id (`# assumption Q-004`). Findings that depend on it carry `evidence={"depends_on": ["Q-004"]}`. That way, answering a question means editing a config value and rerunning, not rewriting code.
4. **Keep the two apart in the report.** Findings that stand on their own go in one place; findings that depend on an open assumption go in another.

Typical sources of questions: what a field, variable, label or code means, or its units; whether a pattern is an error or a real feature (a spike, a gap, duplicates, a sentinel, a black frame, an empty document); thresholds that need domain knowledge; what the QA/QC is for (publication, archive, ML training, real-time alerting, regulatory), which changes severities; which standards apply; how new data will differ from this batch.

**Actions that need the user's permission aren't taken during the run.** Record them as questions or optional follow-ups instead. This covers sending data or identifiers to an external service, large downloads, installing system tools (uv itself, compilers), and anything that would modify the data. This skill flags problems and never fixes them. Installing Python packages into the suite's own venv doesn't need permission; that's how checks get their dependencies.

**Exceptions.** If the user asked to be consulted along the way, do that. If the run truly can't continue (the data path doesn't exist, nothing in it can be read, or the data is clearly not what the user described), stop early. Write up what you learned and the blocking question, and tell the user.

### `questions.md` format

One entry per question, numbered `Q-001`, `Q-002`, ... in the order they arise; ids never change. Merge duplicates. Mark a question *resolved by evidence* if the data or its documentation later answers it, and keep the entry with that note.

```markdown
## Q-004: Is -999 in `depth` a missing-value code, or a real (erroneous) reading?
- **Priority:** high (changes 2 checks and ~1,200 findings)
- **Context:** 1,184 rows across 37 files have depth = -999 exactly; no other negative depths. Examples: a.csv row 12, b.csv row 340. [figure: report/figures/q004.png]
- **Assumed:** missing-value code. Excluded from the range check (VAL-DEPTH-001); counted by MISS-SENT-002 at info.
- **If the answer differs:** set `CONFIG["depth_sentinels"] = []` in `checks_values.py`; those rows become VAL-DEPTH-001 errors.
- **Depends on it:** checks VAL-DEPTH-001, MISS-SENT-002; issues I-007.
```

Priority: **high** if the answer would change error-level findings or the verdict; **medium** if it changes warnings, coverage or thresholds; **low** if it's a refinement or a nice-to-know.

## The loop

1. Intake: inventory, context, assumptions
2. Guard the raw data; split off a holdout
3. Explore the dev set → issue log
4. Scaffold the suite package; write checks v1
5. Run on dev, holdout and all
6. Gap analysis, with fresh-context subagents
7. Revise → vN+1; repeat 5–7 until the stop criteria hold
8. Final vetting round (subagents) → deliver package + report

## Workspace

Create `qaqc/` next to the data folder (or in the working directory if that isn't writable), unless the user or a calling skill names another location (e.g. dataset-curation uses `analysis/qaqc/`). Paths below are relative to whichever is used. Never write inside the data folder. If the caller passes context it learned about the data, treat items marked inferred as hypotheses to test, and reuse an existing raw checksum snapshot rather than making a second one.

```
qaqc/
├── log.md                  running log: context, decisions, assumptions, per-iteration results
├── questions.md            open questions for the user, with the assumption made for each
├── issues.md               issue log: id, description, where, how many, status, covering check ids, question ids
├── raw_checksums.sha256    from raw_guard.py
├── inventory.json          from inventory.py
├── split.json              holdout manifest
├── explore/                exploration scripts + figures
├── <suite-name>/           the installable check package (uv project)
├── snapshots/vN/           copy of the package's src/ at each iteration
├── runs/vN/{dev,holdout,all}/   findings.jsonl, summary.json, report.html
├── vetting/vN/             subagent reports + summary.md
└── report/                 REPORT.md, report.html, figures/, make_figures.py
```

Write `log.md` as you go. The reasoning, and especially where you were wrong and how you found out, is what gets lost otherwise.

## 1. Intake

Run the stdlib inventory first. It identifies files by their content (magic bytes) rather than trusting extensions:

```bash
python3 <skill>/scripts/inventory.py <data_dir> --out qaqc/inventory.json --hash
```

Then read any documentation, READMEs, manifests, data dictionaries, or sidecar metadata. Establish:

- **What the data is**: from the user's request, the docs, and the content. If the user didn't say, write your inference and your confidence in the log; a shaky inference also becomes a question.
- **The unit of observation** and the **item**: usually a file, but sometimes a directory (Zarr store, DICOM series, bag), or units inside one big file (tables in a database, groups in HDF5, sessions in a log).
- **What QA/QC is for.** If the user didn't say, assume general-purpose quality review: `error` = wrong or unusable, `warning` = suspicious, `info` = noteworthy. Record the use case as a question, because severities may change with it.
- **Applicable standards and conventions** (format specs, community conventions, schemas). Apply those that the data clearly follows or that its docs claim. Record others that might apply as questions.
- **Tooling**: check `uv --version`. If it's missing, use `python3 -m venv` and record "install uv?" as a low-priority follow-up.

## 2. Guard and split

Snapshot checksums so you can prove the raw data was never modified:

```bash
python3 <skill>/scripts/raw_guard.py snapshot <data_dir> qaqc --recursive
```

Hold out data *before* looking closely at it:

```bash
python3 <skill>/scripts/holdout_split.py <data_dir> --out qaqc/split.json --frac 0.2 --seed 42 [--group-regex REGEX] [--glob PATTERN]
```

- Group related items so they land on the same side (same source, subject, instrument, day, directory). Use `--group-regex` with one capture group on the relative path, e.g. `'^([^/]+)/'` for top-level directories. Splitting correlated items across sides makes the holdout look better than reality.
- Consider holding out **whole groups that differ** (a different site, year, instrument, author). New deliveries often differ that way, and that's what the suite must survive.
- One or a few big files: split *within* the data, by internal group or contiguous block (not random rows or records for sequential data). Write the rule into `split.json` by hand. See `references/suite_authoring.md` §8.
- If the right grouping is unclear, choose the one that seems most likely to separate independent units, and record it in the log.
- If a holdout isn't meaningful (tiny data), say so in the log and lean harder on fault injection and blind review.

Don't open holdout items during exploration beyond what the inventory showed. That discipline is the point.

## 3. Explore the dev set

Read `references/check_catalog.md` (universal quality dimensions, cues per kind of data, lessons on not fooling yourself). Scaffold the suite package now (step 4's command), so exploration scripts run in its venv and any library you need is added once with `uv add`.

Explore with numbered, rerunnable scripts in `qaqc/explore/`. Look at raw content, not only summaries: render images, plot signals, print bytes around anomalies, diff schemas across files. Record each issue in `issues.md`: id, description, where (examples), how many, suspected cause, severity, and status. Status is *confirmed* (established from the data or its documentation) or *depends on Q-nnn*. Note which catalog dimensions you considered and dropped, and why.

Try to settle each uncertainty from evidence before turning it into a question: documentation, internal consistency, redundant fields, the format spec, how the pattern is distributed. A question the data itself can answer shouldn't reach the user.

## 4. Write the suite (v1)

```bash
python3 <skill>/scripts/scaffold_suite.py <name> qaqc/<name> --description "QA/QC for <what>"
cd qaqc/<name> && uv sync && uv add <libraries the checks need>
```

Read `references/suite_authoring.md` before writing the first check. In short: **loaders** turn items into objects (lazy, one per representation); **checks** are decorated functions over one item or the whole dataset that yield `Finding`s with location and evidence; **illustrators** draw example findings for reports; thresholds and assumptions live in `CONFIG` with their sources; and fault fixtures in `tests/faults/` prove checks fire.

Principles:
- **Tailor to what you found**, using the most direct method: decode the format, validate against the spec, compare redundant information, model the expected structure. Range checks are just one tool.
- **Generalize.** Expectations come from specs, docs, domain knowledge or the data's own internal logic, not from the min/max of what you've seen. Don't hard-code names, dates or counts from this batch. Mark empirical thresholds as empirical in CONFIG, and tag assumptions with their question ids.
- **One concern per check**, with a stable id, a plain-language description, and a severity for the use case (`error`: wrong or unusable; `warning`: suspicious; `info`: noteworthy).
- **Findings are self-explanatory**: item, location, observed value, expectation, evidence, and `depends_on` question ids where relevant. Findings will later be reasoned over by a model and read by people; neither should need to rerun code to judge one.
- **Every issue** in `issues.md` maps to at least one check; record the mapping.
- **Write a parse check for every loader**, so unreadable items become findings and unclaimed items (no loader) get noticed.
- Add a clean fixture and one fixture per major issue type to `tests/faults/`.

Snapshot: `cp -r qaqc/<name>/src qaqc/snapshots/v1/`; set the version in `__init__.py` and `pyproject.toml` to `0.1.0`.

## 5. Run

```bash
cd qaqc/<name>
uv run <name> run <data_dir> --out ../runs/v1/dev     --split ../split.json --subset dev
uv run <name> run <data_dir> --out ../runs/v1/holdout --split ../split.json --subset holdout
uv run <name> run <data_dir> --out ../runs/v1/all
uv run pytest
```

From v2 on, add `--compare ../runs/v<N-1>/<subset>/summary.json`. Analyse `findings.jsonl` with small scripts; don't read huge files into context. Any `check-error` is a bug to fix first. Note runtimes if they matter for how the suite will be used.

## 6. Gap analysis

Read `references/vetting.md`. Each iteration, launch fresh-context subagents in parallel (general-purpose, not forks, because they must not inherit your context):
- **A. Blind data reviewer** on the holdout. It sees the data and the user's description, not your issues or checks.
- **B. Finding verifier** on a stratified sample of findings.
- **C. Code reviewer**, from iteration 2 on.

Meanwhile, do your own pass:

- **Misses**: problems visible in the data that no check flags. Compare A's list with the holdout findings, and look at holdout items yourself now. A miss found only in the holdout is evidence the suite doesn't generalize; record that explicitly.
- **False alarms**: turn B's verdicts into a false-alarm rate per check. Checks with high rates erode trust and get ignored.
- **Brittleness**: crashes, silent skips, unclaimed items, order dependence, and checks that never fire anywhere (do they work at all? prove it with a fixture).
- **Fault injection**: copy items into a scratch folder (never the data folder), inject faults plausible for this kind of data, and confirm they're caught. Keep small, good ones as fixtures.
- **Coverage**: every issue maps to a check, and every check maps to an issue or a catalog reason.

Verify subagent claims before acting on them. Record per iteration in `log.md` and `vetting/vN/summary.md`: misses, false-alarm rates, faults caught and missed, check errors, actions taken. When a finding can't be classified as a real problem or a real feature, or a reviewer's "can't tell" needs knowledge only the user has, it becomes a question in `questions.md`. Keep the finding (as warning or info) and tag it `depends_on`.

## 7. Revise and repeat

Edit the package, bump the version, snapshot to `snapshots/vN+1/`, rerun step 5 with `--compare`, and repeat step 6 with *new* subagents. When fixing false alarms, prefer smarter logic over wider thresholds. If you change a lot in response to holdout findings, the holdout is partly "seen": say so in the log, and if the data allows, give later blind reviewers a slice no one has looked at.

**Stop when all of these hold**:
- the latest blind review finds no unflagged error-severity problems;
- no check's verified false-alarm rate is above about 20%, unless it depends on an open question (then record that in the question);
- all fixtures and injected faults pass;
- there are no check errors or unclaimed items.

Also stop if two iterations in a row make no real progress, or if what remains depends only on open questions. Say which in the log; the remaining gaps go into the report. Typically 2–4 iterations. More than about 5 usually means the remaining uncertainty belongs in `questions.md`, not in more iterations.

## 8. Final vetting and delivery

1. **Final vetting round** (`references/vetting.md`). C (code review) and D are required. D is a clean-room install from the package path or a built wheel (`uv build`) into a fresh venv, plus independent fault injection. Run A and B again on the final version. Fix what's real, rerun, and repeat the round if you changed checks materially. If no subagent tool exists, do these passes yourself and say in the report that vetting wasn't independent.
2. **Finish the package**: README (install, run, a check table with what/why/severity/config and where each value came from, dependencies, limitations, assumptions with their question ids), version, `uv lock`, `uv build` to produce `dist/*.whl`, tests passing.
3. **Finalize `questions.md`.** Dedupe, mark questions resolved by evidence, set priorities, order by priority, and make sure every entry has context, the assumption made, its effect, and how to apply a different answer.
4. **Report**: read `references/final_report.md`. Run the final suite on all data, reason over the findings, cluster them into issues, and make figures that show examples. Look at every figure. Write `report/REPORT.md` with its three core parts (findings, the suite, open questions), then build the self-contained `report/report.html` with `scripts/build_report.py`. Publish it as an artifact if a publishing tool is available and the data isn't sensitive.
5. **Verify the raw data is untouched**: `python3 <skill>/scripts/raw_guard.py verify <data_dir> qaqc --recursive`.
6. **Tell the user**, in this order:
   - the report link or path;
   - the 3–6 most important findings, with counts;
   - how to install and run the suite (`uv tool install qaqc/<name>` or `pip install qaqc/<name>/dist/<wheel>`);
   - the number of open questions by priority, and the top few;
   - that answering a question means a config change and a rerun, which they can ask for in a follow-up.

## Bundled resources

- `scripts/inventory.py`: stdlib inventory of any folder: content sniffing, extension/content mismatch, name patterns, encodings, duplicates.
- `scripts/raw_guard.py`: snapshot/verify SHA-256 of raw files (optional lock/unlock of permissions).
- `scripts/holdout_split.py`: deterministic grouped dev/holdout split → `split.json`.
- `scripts/scaffold_suite.py`: creates the installable uv package with the framework vendored.
- `scripts/qcframework.py`: the dependency-free engine (loaders, checks, illustrators, CLI, JSONL/summary/HTML outputs). Vendored into each suite as `_framework.py`.
- `scripts/build_report.py`: REPORT.md → self-contained HTML with inlined figures.
- `references/check_catalog.md`: quality dimensions, cues per kind of data, lessons.
- `references/suite_authoring.md`: how to write loaders, checks, illustrators, config, fixtures; patterns for awkward data.
- `references/vetting.md`: subagent roles and prompts, when to use each, how to record results.
- `references/final_report.md`: report structure (findings, suite, questions) and visualization guidance.
