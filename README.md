# iterative-qaqc

A [Claude](https://claude.com) skill that builds, validates and iteratively refines an installable QA/QC check suite for any kind of data: tabular, images, audio, video, text, JSON/XML/logs, scientific arrays (NetCDF/HDF5/Zarr), geospatial, archives or mixed file collections.

Given a folder of data, Claude runs unattended from start to finish:

1. Inventories and explores the data, holding out part of it.
2. Writes executable checks tailored to what it finds (any logic, any Python dependency), packaged as a uv/pip-installable suite.
3. Runs the suite on the development split, the holdout and all data.
4. Has fresh-context subagents hunt for missed problems, false alarms and bugs, and inject faults to test the checks.
5. Improves the checks and repeats until few issues remain.

Instead of stopping to ask questions, it records each open question with the assumption it made, and tags the checks and findings that depend on it.

Raw data is never modified. A checksum snapshot is verified at the end of the run.

## Deliverables

- **A check package**: an installable Python package with a command-line tool. It writes `findings.jsonl`, `summary.json` and a self-contained HTML report with illustrations. It can compare runs.
- **A report** in three parts:
  - QA/QC findings: those established without human input, kept apart from those that depend on open questions.
  - What the suite tests and what it doesn't.
  - The prioritized list of open questions to follow up.

## Install

Claude Code (personal skill):

```bash
git clone https://github.com/WHOIGit/iterative-qaqc-skill.git ~/.claude/skills/iterative-qaqc
```

To keep the clone somewhere else, symlink it into place instead:

```bash
git clone https://github.com/WHOIGit/iterative-qaqc-skill.git ~/code/iterative-qaqc-skill
ln -s ~/code/iterative-qaqc-skill ~/.claude/skills/iterative-qaqc
```

Update with `git pull`.

For claude.ai, package the folder as a `.skill` file with skill-creator's `package_skill` and upload it under Settings → Capabilities → Skills.

## Requirements

- Python 3.10+. The bundled scripts use only the standard library.
- [uv](https://docs.astral.sh/uv/) is recommended for the generated suites. Without it, the skill falls back to `python3 -m venv`.
- `scripts/build_report.py` needs the `markdown` package (`uv run --with markdown ...`).

## Layout

| Path | Purpose |
|---|---|
| `SKILL.md` | Workflow, loop and stop criteria (what Claude reads first) |
| `references/check_catalog.md` | Quality dimensions and cues by data kind |
| `references/suite_authoring.md` | How to write loaders, checks, illustrators, config and fixtures |
| `references/vetting.md` | Fresh-context subagent roles (blind reviewer, verifier, code reviewer, installer/fault injector) |
| `references/final_report.md` | Report structure and visualization guide |
| `scripts/qcframework.py` | Check engine, vendored into each generated suite as `_framework.py` |
| `scripts/scaffold_suite.py` | Creates a new suite package |
| `scripts/inventory.py` | File inventory: type sniffing, encodings, duplicates |
| `scripts/holdout_split.py` | Deterministic grouped holdout split |
| `scripts/raw_guard.py` | Raw-data checksum snapshot and verify |
| `scripts/build_report.py` | Converts REPORT.md into self-contained HTML |

## License

MIT © Woods Hole Oceanographic Institution. See [LICENSE](LICENSE).
