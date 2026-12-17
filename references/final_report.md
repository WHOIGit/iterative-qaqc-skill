# Final report

The user wasn't consulted during the run, so this report is where they catch up. Write it for someone reviewing a finished piece of work with a cup of coffee. They should be able to tell what's established, what the suite will and won't catch on future data, and which questions are worth their time to answer.

Two reports exist and serve different readers:

- **Run report** (`report.html` from every suite run): mechanical, per-check tables and auto-illustrations. It's what users get each time they run the installed suite on new data.
- **Final report** (`qaqc/report/REPORT.md` → `report.html`): written by you, reasoning over the findings of the final suite on all the data. This is the deliverable this document describes.

## Building it

1. Run the final suite on all the data into `qaqc/runs/final/all/`.
2. Analyse `findings.jsonl` with scripts: group by check, item, location patterns, co-occurrence, `depends_on`; count per item group and time period; find the worst items. Don't read the whole file into context.
3. Cluster findings into **issues** a person cares about. Several checks may describe one underlying problem (a unit change shows up as range, distribution-shift and consistency findings). One check may reveal several distinct problems. Organise the findings section by issue, not by check.
4. Split issues into **established** (they hold whatever the open questions' answers are) and **depends on open questions** (their existence, extent or severity hinges on an assumption).
5. Make figures in `qaqc/report/figures/` with a script, `qaqc/report/make_figures.py`, run in the suite's venv so it's reproducible. Reuse illustrators where they fit. Give high-priority questions a figure too when one helps the user answer quickly. If a dataviz skill is available, load it before plotting.
6. **Look at every figure** (open the PNG), and check each caption against what it actually shows. Fix or drop anything misleading.
7. Write `REPORT.md`, then run `uv run --with markdown python <skill>/scripts/build_report.py qaqc/report/REPORT.md qaqc/report/report.html`. Fix any warnings about missing or unreferenced images. Use the markup conventions below so the actionable parts stand out; open the HTML and check that every badge, card and Q-link rendered (a stray `[ERROR]` in the output means a typo in the token).
8. If an Artifact/publishing tool is available and the data isn't sensitive, publish `report.html` (it's self-contained) and give the link; otherwise give the file path.

## Structure

The three core parts are the findings, the suite, and the open questions. Keep them in this order, with these headings, so users know where to look.

```
# QA/QC report: <dataset>
<date> · suite <name> v<version> · data <path>, <N items, size>
Produced without user input; assumptions are listed in Part 3 and in the suite's README.

## Summary
!!! tiles
    - error: <n> | Errors, established | <issues · records affected>
    - warning: <n> | Warnings | <how many rest on open questions>
    - question: <n> | Open questions | <n high · n medium · n low>
    - ok: <n> | Dimensions found fine | of <n> checked

!!! action "Do these first"
    1. **<Most important fix>** (issue 1). <One line on why.>
    2. **Answer Q-001**: <the question>. <How many findings change.>

Three to five sentences: what the data is (as inferred, with confidence), overall verdict for the
assumed use, the biggest established problems. Share of items affected.

## Part 1. Findings

### 1a. Established findings
Problems that hold regardless of the open questions.
#### [ERROR] 1. <Plain-language issue name>: <how many / how much>
What's wrong; where (pattern: which files, periods, groups); likely cause if the evidence supports one
("likely", with the evidence); impact on the assumed use.
Detected by: CHECK-IDs. Example(s): exact locations.
![caption that states what the figure shows](figures/issue1.png)
**Action:** <suggested action for the data owner>.
... ordered by severity × extent.

### 1b. Findings that depend on open questions
Same format, plus a paragraph starting "Rests on Q-nnn." (this marks the card as provisional):
"Rests on Q-nnn. Under the current assumption (...) this is <X>; if instead (...), it would be <Y>."

### 1c. Checked and found fine
A short list, every item starting with [OK]. The absence of problems is also a finding.
- [OK] <dimension>: <what was checked and found fine>

## Part 2. The check suite

### What it tests
A table of checks: id, what it detects (plain words), severity, applies to, key config values and
where they came from (spec / docs / data's own logic / empirical / assumption Q-nnn).
Group the table by quality dimension (integrity, format, completeness, validity, consistency, ...).

### What it doesn't test
!!! gap "What it doesn't test"
    Be specific and honest. This section matters as much as the one before it.
- Quality dimensions from the catalog that weren't covered, and why (not applicable / not
  possible without information the user has / not attempted).
- Problems a careful reviewer could still miss: the blind reviewers' last unflagged findings,
  injected faults that weren't caught, known false-alarm-prone checks.
- Kinds of variation in future data the suite isn't built for (new file types, schema
  versions, sources, scales), and what it will do with them (unclaimed items, load failures).
- Checks that only make sense once a question is answered (disabled or set to info until then).

### How it was validated
An iteration table:
| version | checks | holdout misses (blind reviewer) | false-alarm rate (verifier) | injected faults caught | check errors | changes |
Then the holdout design (unit, size, what each reviewer saw); the final round's vetting results
(code review, clean-room install, fault injection); whether vetting was independent (subagents) or not.

### Install and run
uv tool install / pip install, the run command, outputs, exit codes, how to override config.

## Part 3. Open questions
One line, before the cards: the user can answer any subset; each answer is a config change and a rerun.

### [HIGH] Q-001 <The question?>
- **Context:** ...  - **Assumed:** ...  - **If not:** ...  - **Affects:** checks, config key, n findings

One card per entry in questions.md, ordered by priority (high → low), each with: the question; why
it matters (which findings and checks change); context and evidence (with a figure where it helps);
the assumption the suite currently makes; and how to apply a different answer (the config key or
check to change, then rerun).

### Optional follow-ups
After the question cards, under their own heading so they don't land inside the last card:
actions that needed permission (external lookups, downloads, installing tools) and ideas that
weren't attempted.

## Appendix: process
A pointer to qaqc/log.md, and two or three of the most instructive corrections made along the way.
```

## Markup conventions

`build_report.py` turns these into styled elements, in light and dark mode. The run report from
the suite uses the same stylesheet and needs nothing from you.

| Write in REPORT.md | You get |
|---|---|
| `[ERROR]` `[WARNING]` `[INFO]` `[OK]` `[GAP]` | Severity badge (icon + label) |
| `[HIGH]` `[MEDIUM]` `[LOW]` | Priority badge |
| `### [ERROR] Title` (any heading level, any badge) | The heading and its section become a card, coloured by the badge. The card runs to the next heading of the same or higher level, or to a `---` line, whichever comes first |
| `### [HIGH] Q-004 Question?` | Question card with anchor `#q-004` |
| `Q-004` anywhere else | Link to that question's card (a plain chip if there's no card) |
| `**Action:** ...` inside a card | Highlighted action line |
| A paragraph starting `Rests on` or `Depends on` inside a card | Card drawn as provisional (dashed border) |
| A list where every item starts with `[OK]` | Check-marked "found fine" list |
| `!!! action "Title"` + indented body | Callout box; also `error`, `warning`, `info`, `gap`, `question`, `note` |
| `!!! tiles` + indented list `- kind: value \| label \| note` | Row of count tiles; kind is `error`, `warning`, `info`, `ok` or `question` |
| The first paragraph after the `#` title | Subtitle |

Anything that follows the last card of a section but isn't part of it needs its own heading or a `---` line before it; otherwise it lands inside the card. Tokens inside backticks or code blocks stay literal. Matplotlib figures keep a light background
inside a frame, so they read in dark mode without changes.

## Visualizations by data kind (pick what shows the issue)

- Tabular / records: bar of findings per check × group; heatmap of missingness (rows × columns, sampled); scatter of related fields with the violating points highlighted; small table excerpt around a bad row.
- Time series / signals: the window around a spike/flatline/gap with thresholds drawn; coverage timeline per source (where data exists vs. gaps); before/after a step change.
- Images / video frames: thumbnail grid of flagged items with the reason as caption; the bad region boxed; histogram of an image statistic with flagged ones marked.
- Audio: waveform + spectrogram around the issue.
- Text / documents: highlighted snippet (render as HTML or a monospace figure); length/encoding distribution.
- Hierarchical / scientific arrays: variable × file presence matrix; slice/map with flagged cells; attribute drift table.
- Spatial: map with flagged points and their neighbours/track; distance-to-expected plot.
- Collections: items per category/period with expected counts; duplicate clusters; schema-variant matrix.

Keep figures few and pointed; one per issue (and per high-priority question) is usually enough. Every figure should let a reader *see* the problem without reading code.
