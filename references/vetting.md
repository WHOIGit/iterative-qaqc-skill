# Independent vetting with fresh-context subagents

You wrote the checks and you explored the data, so you're anchored: you'll tend to see the problems you already know about and judge your own checks generously. Fresh-context subagents (the Agent tool with a general-purpose agent — **not** a fork, which inherits your context) give an unanchored read. Give each one the data and the code, never your conclusions, issue list or expectations, except where a role below says otherwise.

Run the roles in parallel (one message, several Agent calls). Each writes its report to `qaqc/vetting/vN/<role>.md`, and returns a short summary. Treat their output as claims to verify, not verdicts: check a sample of what they report before acting on it, and record in `log.md` what you accepted, rejected and why.

If no subagent tool is available, do the roles yourself in separate passes, as adversarially as you can, and say in the final report that vetting was not independent.

## Which roles when

| Role | Every iteration | Final round |
|---|---|---|
| A. Blind data reviewer (holdout) | yes | yes, on data no reviewer has seen if any remains |
| B. Finding verifier | yes (sampled findings) | yes |
| C. Code reviewer | from iteration 2, or when the suite changed a lot | yes |
| D. Clean-room installer & fault injector | optional | **yes, required** |

The final suite is "vetted" only when the last round of C and D passes with nothing important left open, and A finds no unflagged issue of error severity in the holdout.

## Shared context to give every role

- Path to the data folder (and for A, the list of files to look at).
- The user's description of the data and the QA/QC use case, in the user's words, plus any domain facts stated in the user's request or the data's own documentation (not your interpretations or assumptions). If the use case wasn't stated, say so rather than passing on your assumed one.
- What to write and where.
- "Do not modify anything in the data folder. Work on copies in <scratch dir>."

## A. Blind data reviewer

> You're reviewing a dataset for quality problems. You have not seen any prior analysis of it. Data: `<path>`; look only at these files: `<holdout list file>`. What it is, according to its owner: "<user's description>". What QA/QC is for: "<use case>". Known domain facts: <facts>.
> Find concrete quality problems: anything that is wrong, inconsistent, implausible, missing, duplicated, corrupt, mislabeled, or that would mislead someone using it for the stated purpose. Use whatever tools help (a Python venv is at `<path>/.venv` with <libraries>; you may `uv run --with <pkg>` for others). Look at raw content, not only summaries; make a few plots if they help, and look at them.
> For each problem: a short id, description, exact locations (file + whatever pinpoints it), how many instances, evidence, your confidence (high/medium/low), and whether it might be a real feature rather than an error. Also list what you checked and found fine. Write to `<out>.md`. Do not read anything under `<qaqc dir>`.

Then compare their list with the suite's findings on the same files (`runs/vN/holdout/findings.jsonl`):
- in A's list, not flagged by the suite → **miss** (or A is wrong: verify);
- flagged by the suite, not in A's list → A missed it, or suite false alarm (role B decides);
- both → agreement.

Use a *new* reviewer each iteration (fresh context). The holdout is no longer pristine after you've looked at it in gap analysis; if data allows, give later reviewers a different slice (e.g. a reserved part of the holdout, or a random dev sample) and say in the log which slice each saw.

## B. Finding verifier

> Here are findings produced by an automated QA/QC tool on a dataset at `<path>`: `<sample.jsonl>` (each has item, location, value, expected, message, evidence). For each one, look at the actual data at that location and decide: TRUE PROBLEM, FALSE ALARM, or CAN'T TELL (with what information would settle it). Give a one-line reason citing what you saw. Don't trust the message; check the data. Data description: "<user's description>". Write a table to `<out>.md`, then per-check counts.

Sample: all findings for checks with ≤10; otherwise a stratified random sample of ~10 per check (use a fixed seed, record it). Include a few items with **no** findings and ask whether anything is wrong with them (cheap miss detection).

False-alarm rate per check = FALSE ALARM / (TRUE + FALSE) on the sample. A CAN'T TELL that needs knowledge only the user has becomes an entry in `questions.md`, with the verifier's note on what would settle it. Keep the finding at warning/info, tagged `depends_on`.

## C. Code reviewer

> Review this QA/QC check package for defects: `<package path>` (start with README.md and src/). It will be run on future deliveries of data like `<data path>` (described as "<description>"), possibly with different sizes, file counts, and minor format variations. Look for: checks that are wrong (logic errors, off-by-one, unit mistakes, NaN/empty handling, wrong comparisons); brittleness (crashes or silent skips on plausible variations: missing optional fields, different encodings, empty files, very large files, extra columns/keys/attributes, different ordering); overfitting (hard-coded file names, dates, row counts, or thresholds that look tuned to this particular data without a stated source); checks whose findings lack location or evidence; misleading descriptions or severities; performance traps; dependency problems (unpinned/abandoned/unnecessary packages); anything that modifies input data. You may run it: `uv run --project <pkg> <name> run <data> --out <scratch>`. Report each issue as `file:line — severity (critical/major/minor) — problem — suggested fix`. Write to `<out>.md`. Don't edit the package.

## D. Clean-room installer and fault injector

> Install and stress-test a QA/QC package as a new user would. Package source: `<package path>` (or built wheel: `<dist/*.whl>`). In a fresh temporary directory: create a new venv with uv (`uv venv`), install the package from that path (not editable), and run `<name> list`, then `<name> run <data path> --out <tmp>/out`. Record every install or run problem. Then run its tests (`uv run --project <package path> pytest`).
> Next, independently design faults that could plausibly occur in data described as "<description>" (think about how such data is produced, transferred, and edited: corruption, truncation, encoding changes, unit or scale changes, duplicated or missing parts, shifted/swapped fields, stale metadata, timestamps, sentinel values, mislabeled items, format version changes — whatever fits this kind of data). Copy a few real files from `<data path>` into `<tmp>/faults/`, inject one fault per copy, record exactly what you changed, and run the tool on the faulted copies and on unmodified copies. For each fault: detected (which check id) / not detected / tool crashed. Also report false alarms on the unmodified copies. Write to `<out>.md` with a table and the injection scripts. Don't modify `<data path>` or the package.

Faults D designs that the suite misses become new checks or tightened ones; good ones (small, representative) become fixtures in `tests/faults/`.

## Recording

`qaqc/vetting/vN/summary.md`: one table per role — what was claimed, verified?, action taken (new check / fixed check / rejected because … / question Q-nnn). The iteration table in the final report draws from these.
