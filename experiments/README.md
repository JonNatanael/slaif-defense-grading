# UZ grading-process experiments

This directory holds experiment scripts, review guidelines, and the offline
comparison viewer. Generated snapshots, reports, telemetry and reviewer scores
belong in ignored `experiments/artifacts/`. The main application CLI remains
`prepare` / `finalize`; this is a separate local experiment tool.

The initial pilot uses **UZ assignment 2, ten fixed submissions, Qwen
`qwen38-27b-fp8`, and low / medium / xhigh effort** via the local `qwen` Codex
profile. These are the Qwen levels documented in this repository. Backend
support and actual reasoning-budget behavior must be checked against the
configured server: accepting an effort value alone does not establish that it
changes inference. This pilot compares effort within one model; larger-model
comparisons can be added in a new matrix.

## Ready-to-run pilot

Run from the repository root with Python 3.10+ and the authenticated Codex CLI.
The benchmark itself uses the standard library and existing repository modules.
Configure/start the Qwen server used by your local profile first.

```bash
# Prepare once from the existing pseudonymized assignment-2 workspace.
python experiments/benchmark.py prepare \
  --workspace data_UZ/assignment_2/.slaif-defense-grading/runs/20261102T054157Z/agent-workspace \
  --matrix experiments/matrix.qwen.json \
  --output experiments/artifacts/uz-assignment2-qwen

# Preview the exact 30 commands, then run them sequentially.
python experiments/benchmark.py run \
  --experiment experiments/artifacts/uz-assignment2-qwen --dry-run
python experiments/benchmark.py run \
  --experiment experiments/artifacts/uz-assignment2-qwen

# Build the offline external-review package.
python experiments/benchmark.py export \
  --experiment experiments/artifacts/uz-assignment2-qwen

# Import the reviewer's CSV and regenerate comparison tables.
python experiments/benchmark.py analyze \
  --experiment experiments/artifacts/uz-assignment2-qwen \
  --ratings /explicit/path/to/quality-scores.csv
```

If the pilot has already been prepared, skip `prepare`; it refuses to overwrite
an existing experiment. `run` automatically writes the initial usage/time
analysis when all scheduled attempts have been processed, even if some failed.
It returns nonzero if any planned assessment remains unsuccessful. You can also
run `analyze` at any time without ratings to inspect partial progress.

Send only `artifacts/uz-assignment2-qwen/review/` to the designated reviewer.
It contains a self-contained `review.html` and `REVIEW_GUIDE.md`; opening it needs
no server, package installation, CDN, or internet access. Inspect its contents
before sharing: pseudonymization does not make student work public data.
Keep `runs/`, `review_key.json`, manifests, and telemetry local. This tool does
not send messages or publish the package.

## Freezing the sample

`prepare` accepts an **explicit, already pseudonymized UZ workspace** produced
by the repository's normal local preprocessing. It never reads a private roster
or identity map. For another assignment, use the normal `slaif-defense-grading.py
prepare --course UZ ...` first; see the root quickstart for its explicit inputs.

The default sample is ten matched submissions, sampled without replacement with
seed `20261208`. The manifest preserves their original pseudonyms and association
order. `--count` and `--seed` are available for other pilots. Fewer matched
submissions cause an error rather than silently shrinking the experiment.
The fixed list is written to `students.txt`. Sample selection is reproducible;
model generation is not deterministic.

The snapshot copies only selected pseudonymized text packages, the canonical
instructor assignment, extracted assignment text, and frozen requirements. UZ
instructions, schema and validators come from this repository. Old reports,
private maps, logs, project configuration and opaque student documents are
excluded. Symlinks and unsafe paths are rejected. Only current canonical
`Student_0001.txt` packages are supported. Existing preprocessing remains
responsible for redacting identities from submission contents.

A valid `task_requirements.json` is required. Review this common assignment
analysis before freezing it. To supply an independently reviewed version, use
`--requirements /explicit/path/task_requirements.json`. Every variant receives
the identical analysis; its creation time/tokens are excluded from this
assessment-only experiment. Validation checks structure, not factual accuracy.

Comparison candidates are recomputed locally **within the selected sample**.
The pilot does not measure copying-indication recall against the full cohort.
The snapshot's executable `process.sh` is rendered from the existing template;
use the benchmark's `run` command for measured experiments, because invoking
`process.sh` directly does not provide the experiment telemetry or isolation.

## Conditions and experiment design

`matrix.qwen.json` is the configured initial pilot. `matrix.example.json` shows
a 2-model × 2-effort design with intentionally invalid placeholder model IDs.
Copy it to ignored `matrix.local.json`, replace IDs, and select profiles actually
available on your machine. Profile names and model IDs are explicit per variant.
The experiment freezes the matrix; changes require a **new output directory**.

- Use the same assignment, sample seed, count, prompts and reviewed requirements.
- Put conditions in the desired table order, e.g. smaller to larger models, and
  set `baseline` to the reference variant. No parameter counts are inferred from
  model names. Ratios may decrease as well as increase.
- Prefer the same effort when comparing models, and the same model when comparing
  efforts. Cross provider differences confound model size with serving setup.
- Set `repetitions` to 3 or more for a subsequent variability study. Start with
  one repetition for this pilot: 10 × 3 = **30 agent calls**.
- `timeout_seconds` applies to each call. The Qwen matrix allows one hour/call.
- Calls are sequential. Student order and condition order within each student
  are shuffled with the frozen seed. Each call gets a fresh copy of the complete
  sample and cannot see earlier reports. Do not run competing benchmark jobs on
  the same inference server if comparing elapsed times.
- Keep provider, hardware, context limits, tool availability and local Codex
  configuration stable. The matrix pins requested model/effort, not provider
  implementation or weight revision. Record serving changes with your study notes.
- Effort `none`, if explicitly added, is sent literally as a disabled-reasoning
  request; unlike the main CLI's `none`, it does **not** mean "use profile default".
  Only include it if the backend supports it. Unsupported levels fail visibly.

The runner uses argument lists (no shell interpolation), `codex exec --json`,
`workspace-write`, no approval prompts, detached stdin, and ephemeral sessions.
See the [Codex non-interactive JSONL contract](https://learn.chatgpt.com/docs/non-interactive-mode).
The workspace contains only pseudonymized inputs; sandbox settings do not replace
OS-level isolation from other files on the host. Run with the same restricted
account/environment you use for the normal grading workflow.

## Resume, failures, and provenance

Successful runs are reused on restart after verifying report hashes. Failed,
timed-out, invalid or interrupted attempts are preserved and skipped by default.
To retry them explicitly:

```bash
python experiments/benchmark.py run \
  --experiment experiments/artifacts/uz-assignment2-qwen --retry-failed
```

Every retry starts from clean inputs and adds an attempt directory. It never
rewrites a previous attempt. Timeout/keyboard interruption kills the process
group. A hard crash may leave an interrupted record with unknown timing/usage.
A file lock prevents concurrent run/export/analysis against one experiment.
Frozen-input hashes and manifest hashes reject changed inputs/configuration.
`runtime.json` records the Codex version, executable path and runner hash; resume
refuses a changed runtime. Profile contents and server state still need to remain
stable under instructor control.
Unexpected agent writes or modified input files invalidate that attempt.

Each attempt retains `events.jsonl`, `stderr.txt`, `result.json`, and its workspace.
Logs can contain prompt/source material and remain local. Disk use grows with
conditions and repetitions because workspaces are intentionally independent.
Export for review after settling retries. Output IDs include the report hash, so
ratings for replaced reports are rejected; re-export and review the new output.

## Analysis and human-quality comparison

`analysis/summary.html` is a readable, horizontally scrollable table.
`summary.md`, `summary.csv`, and `summary.json` contain the same summary;
`attempts.csv` contains per-attempt timings and usage, and `ratings_joined.csv`
connects reviewer scores to conditions.

The table shows successes, failures, pending cases, attempt counts, total measured
seconds, mean paired elapsed time, token means, and multipliers versus baseline.
CSV/JSON also include median elapsed time, input/cached-input/output/reasoning
counts and telemetry coverage, plus each quality dimension.

- Elapsed time uses a monotonic clock around the agent process, including tool
  calls and provider waiting/retries; it excludes copying, local validation,
  preprocessing, and assignment analysis. It is not pure model inference time.
- Usage sums `turn.completed.usage` events. Missing telemetry is unknown, never
  zero. Failed/aborted turns may not report consumed tokens, so observed totals
  can undercount actual usage. Cached input is a subset of input and reasoning
  output is a subset of output; neither is added again to total tokens.
- Attempt totals include failures and retries. Mean/median latency and time
  ratios use only student/repetition cases successful under **every** condition.
  Token means/ratios use the subset with input/output telemetry under every
  condition. Coverage and sample counts are explicit; no common cases means
  no ratio. This avoids comparing different surviving student subsets.
- Quality is rated on correctness, evidence, calibration, usefulness and overall
  quality (1–5). It grades the **report**, not the student. The offline viewer
  exports complete ratings and supports browser autosave plus backup/restore.
- Multiple reviewers can submit separate CSV files after `--ratings`. Duplicate
  reviewer/output rows, unknown/stale IDs, missing reviewer codes and out-of-range
  scores are rejected. Supply only the latest full export per reviewer.
- Quality means use only reviewer/case blocks rated across every condition.
  Incomplete ratings remain in `ratings_joined.csv` but do not skew comparisons.
  No ratings means blank quality cells, not zero-quality reports.

This is a descriptive pilot, not a significance test or an automatic grading or
misconduct detector. Caching, serving load, sample composition, repeated-measures
dependence and stochastic generation limit conclusions. Inspect per-student
quality differences and failures before trading quality for speed. For a larger
study, preregister conditions and use multiple independent human evaluators.

## Tests

```bash
pytest
```

`tests/test_experiments.py` uses synthetic submissions and a fake Codex executable;
no test contacts a model endpoint or reads real student data. Node, when present,
is used to syntax-check the viewer JavaScript.
