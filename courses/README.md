# Customizing a course

Choose `--course RRZ` or `--course UZ` on `prepare`. Both start with the same
Python/source-work analysis and outputs, but their setup files are independent.
Omitting the option selects RRZ for compatibility. `finalize` automatically uses
the setup saved by `prepare`; it does not need a course argument.

To add a course, copy `RRZ/` to a new directory, change `course` in `course.json`,
and use that directory name with `--course`.

- `course.json` is the input contract (formally described by `course.schema.json`): version 1, ZIP submission containers,
  supported text suffixes and exact filenames, roster columns, and assignment
  handling. The suffix/name lists control which submission files are read.
  Unknown file types are omitted. ZIPs can contain direct student folders,
  LMS folders, and nested submission ZIPs. Missing submissions remain recorded.
- `AGENTS.md` defines the analysis and oral-verification questions. Keep the
  `Analyze assignment requirements` and `Run submission assessment for Student NNNN`
  commands compatible with the shared `templates/process.sh.tpl` runner.
- `report_template.json` defines the per-student output. Update the standalone
  `report_validator.py` alongside it, including its neutral unresolved report
  and CLI commands. The runner and finalizer must enforce the same contract.
- `overview.html` is the current viewer template. `__DATA__` is replaced with
  escaped JSON by the shared HTML renderer. `pdf_renderer.py` defines PDF layouts.
- `finalize.py` exposes `finalize(workspace, private_output, output, strict,
  setup_dir)`. The supplied implementation calls the shared source-work finalizer.
  Replace this entry point for a different report schema or visualization (PDFs,
  static pages, or files for a server). Return a `FinalizeResult` from
  `slaif_defense_grading.finalize`; leave unused HTML/PDF result paths empty.
  List additional template/module filenames in `assets` in `course.json`.

`prepare` saves the setup files in private `course_setup/`. Finalization executes
that trusted local Python code, never code from the agent workspace. Only the
input contract, instructions, report template, and standalone validator are
copied to the agent workspace. Keep setups free of identities, secrets, and data.
Do not edit a saved setup while a run is active.

For written PDF submissions, changing the filename contract is **not** sufficient:
PDF/DOCX content and metadata are not redacted by the text pipeline. They remain
excluded by default. The existing `--include-opaque-documents` is an explicit
instructor opt-in with weaker privacy guarantees. A privacy-preserving PDF course
needs a local extraction/redaction adapter and synthetic leak tests before use.
The current preprocessing still uses ZIP containers and text-based similarity;
new input containers or comparison algorithms require changes to the shared
preprocessor. Course instructions can disregard irrelevant similarity evidence.

Test with synthetic rosters and submissions: prepare, inspect the pseudonymized
workspace, generate representative reports, and finalize with `--strict`. Run
`pytest` before using a new setup on private instructor inputs.
