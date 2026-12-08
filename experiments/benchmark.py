#!/usr/bin/env python3
"""Local, reproducible UZ model experiments; no private roster access."""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import html
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from slaif_defense_grading.process_script import ProcessStudent, render_process_script
from slaif_defense_grading.similarity import generate_candidate_artifact, parse_concatenated_submission
from slaif_defense_grading.task_requirements import validate_task_requirements_file
from slaif_defense_grading.report_validation import validate_report_data

PSEUDONYM = re.compile(r"Student [0-9]{4,}")
METRICS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
SCORES = ("correctness", "evidence", "calibration", "usefulness", "overall")
RATING_FIELDS = ("experiment_id", "reviewer_id", "output_id", *SCORES, "comments")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def hashes(directory):
    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("Symlinks are not allowed in experiment artifacts")
        if path.is_file():
            result[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def safe_file(root, relative):
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("Unsafe workspace file path")
    path = root / rel
    if any(p.is_symlink() for p in [path, *path.parents] if p != root.parent):
        raise ValueError("Symlink inputs are not supported")
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Missing or unsafe workspace file")
    return path


def csv_rows(path):
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows, fields):
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def config_load(path):
    config = read_json(path)
    variants = config.get("variants", [])
    if len(variants) < 2:
        raise ValueError("Configure at least two variants")
    ids = set()
    for v in variants:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", v.get("id", "")) or v["id"] in ids:
            raise ValueError("Variant IDs must be unique simple filenames")
        ids.add(v["id"])
        if not isinstance(v.get("model"), str) or not v["model"].strip() or v["model"].startswith("REPLACE"):
            raise ValueError("Set an explicit model ID for each variant")
        if v.get("effort") not in ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
            raise ValueError("Each variant needs an explicit supported reasoning effort")
        if v.get("profile") is not None and not isinstance(v["profile"], str):
            raise ValueError("profile must be a string or null")
    if config.get("baseline") not in ids:
        raise ValueError("baseline must name a variant")
    for key, default in (("repetitions", 1), ("timeout_seconds", 1800)):
        value = config.setdefault(key, default)
        if type(value) is not int or value < 1:
            raise ValueError(f"{key} must be a positive integer")
    return config


def prepare(args):
    source, output = args.workspace.resolve(), args.output.resolve()
    if output.exists() or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("Use a new output directory separate from the source workspace")
    config = config_load(args.matrix)
    rows = csv_rows(safe_file(source, "associations.csv"))
    roster = csv_rows(safe_file(source, "students.csv"))
    if any(not PSEUDONYM.fullmatch(r.get("full_name", "")) for r in rows + roster):
        raise ValueError("Input must be an already pseudonymized workspace")
    if len({r["full_name"] for r in rows}) != len(rows):
        raise ValueError("Duplicate associations")
    eligible = [r for r in rows if r["status"] == "matched" and r["all_associated_files"]]
    if args.count < 1 or len(eligible) < args.count:
        raise ValueError(f"Need {args.count} matched submissions; found {len(eligible)}")
    selected_names = set(random.Random(args.seed).sample([r["full_name"] for r in eligible], args.count))
    selected = [r for r in rows if r["full_name"] in selected_names]
    requirements = args.requirements or source / "task_requirements.json"
    if validate_task_requirements_file(requirements):
        raise ValueError("Supply a valid, instructor-reviewed task_requirements.json via --requirements")
    # Copy only trusted course instructions/helpers and explicit pseudonymized data.
    # No previous reports, logs, project configuration, private maps, or opaque submissions.
    copies = {}
    for row in selected:
        files = row["all_associated_files"].split(";")
        if row.get("associated_document_files") or any(not re.fullmatch(r"Student_[0-9]{4,}\.txt", f) for f in files):
            raise ValueError("Only locally prepared pseudonymized text submissions are supported")
        for name in files:
            copies[name] = safe_file(source, name)
    tasks = [p for p in source.glob("task.*") if p.is_file()]
    if len(tasks) != 1:
        raise ValueError("Expected exactly one canonical instructor task.* file")
    for name in (tasks[0].name, "task_extracted.txt"):
        copies[name] = safe_file(source, name)
    output.mkdir(parents=True, mode=0o700)
    snapshot = output / "snapshot"
    snapshot.mkdir()
    for name, path in copies.items():
        shutil.copyfile(path, snapshot / name)
    for name in ("AGENTS.md", "report_template.json", "report_validator.py"):
        shutil.copyfile(ROOT / "courses" / "UZ" / name, snapshot / name)
    shutil.copyfile(ROOT / "slaif_defense_grading" / "task_requirements.py", snapshot / "task_requirements_validator.py")
    shutil.copyfile(requirements, snapshot / "task_requirements.json")
    normalized = []
    for row in selected:
        p = row["full_name"]
        normalized.append(dict(name="Student", surname=p.split()[1], full_name=p,
                               associated_txt_files=row["all_associated_files"], associated_document_files="",
                               all_associated_files=row["all_associated_files"], status="matched",
                               evidence=f"Generated pseudonymized submission package for {p}."))
    write_csv(snapshot / "associations.csv", normalized, normalized[0].keys())
    write_csv(snapshot / "students.csv", [{k: r[k] for k in ("name", "surname", "full_name")} for r in normalized], ("name", "surname", "full_name"))
    sources = []
    for name in copies:
        if name.startswith("Student_"):
            sources.extend(parse_concatenated_submission((snapshot / name).read_text(encoding="utf-8")))
    if any(s.pseudonym not in selected_names for s in sources):
        raise ValueError("Submission region belongs to a student outside the selected cohort")
    write_json(snapshot / "comparison_candidates.json", generate_candidate_artifact(sources, (snapshot / "task_extracted.txt").read_text(encoding="utf-8")))
    render_process_script(ROOT / "templates" / "process.sh.tpl", snapshot / "process.sh",
                          [ProcessStudent(r["full_name"], "resolved") for r in selected])
    manifest = dict(schema_version=1, course="UZ", seed=args.seed,
                    students=[r["full_name"] for r in selected], config=config,
                    files=hashes(snapshot), comparison_scope="selected cohort only")
    manifest["experiment_id"] = digest(manifest)[:20]
    write_json(output / "manifest.json", manifest)
    (output / "students.txt").write_text("\n".join(manifest["students"]) + "\n", encoding="utf-8")
    print(f"Frozen {args.count} UZ submissions; experiment {manifest['experiment_id']}")


def load_experiment(directory):
    manifest = read_json(directory / "manifest.json")
    if manifest["experiment_id"] != digest({k: v for k, v in manifest.items() if k != "experiment_id"})[:20]:
        raise ValueError("Manifest changed; create a new experiment")
    if hashes(directory / "snapshot") != manifest["files"]:
        raise ValueError("Frozen inputs changed; create a new experiment")
    return manifest


@contextmanager
def locked(directory):
    with (directory / ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another experiment command is active") from None
        yield


def jobs(manifest):
    rng = random.Random(manifest["seed"])
    result = []
    for repeat in range(1, manifest["config"]["repetitions"] + 1):
        students = manifest["students"].copy()
        rng.shuffle(students)
        for student in students:
            variants = manifest["config"]["variants"].copy()
            rng.shuffle(variants)
            for variant in variants:
                case = f"{student.replace(' ', '_')}-r{repeat}"
                result.append(dict(job_id=f"{case}--{variant['id']}", case_id=case,
                                   student=student, repeat=repeat, variant=variant))
    return result


def parse_usage(path):
    totals = {key: 0 for key in METRICS}
    present = {key: True for key in METRICS}
    completed, errors = 0, 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError()
        except (ValueError, TypeError):
            errors += 1
            continue
        if event.get("type") == "turn.completed":
            completed += 1
            usage = event.get("usage") or {}
            if not isinstance(usage, dict):
                usage = {}
            for key in METRICS:
                value = usage.get(key)
                if type(value) is int and value >= 0:
                    totals[key] += value
                else:
                    present[key] = False
    return {key: totals[key] if completed and present[key] else None for key in METRICS}, completed, errors


def command(executable, variant, student):
    cmd = [executable]
    if variant.get("profile"):
        cmd += ["-p", variant["profile"]]
    cmd += ["-m", variant["model"], "-c", 'model_reasoning_effort=' + json.dumps(variant["effort"]),
            "--ask-for-approval", "never", "-s", "workspace-write", "exec", "--skip-git-repo-check",
            "--ephemeral", "--json", f"Run submission assessment for {student}"]
    return cmd


def attempts(directory, job):
    return sorted((directory / "runs" / job["job_id"]).glob("attempt-*/result.json"))


def latest(directory, job):
    paths = attempts(directory, job)
    if not paths:
        return None
    result = read_json(paths[-1])
    if result["status"] == "success":
        report = paths[-1].parent / "workspace" / job["student"] / "report.json"
        if not report.is_file() or hashlib.sha256(report.read_bytes()).hexdigest() != result["report_sha256"]:
            raise ValueError("A completed report changed; do not modify recorded outputs")
    return result


def run(args):
    directory = args.experiment.resolve()
    manifest = load_experiment(directory)
    with locked(directory):
        if not args.dry_run:
            version = subprocess.run([args.codex, "--version"], capture_output=True, text=True, timeout=15, check=True)
            runtime = dict(codex_version=version.stdout.strip(),
                           executable=shutil.which(args.codex) or args.codex,
                           runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
            runtime_path = directory / "runtime.json"
            if runtime_path.exists() and read_json(runtime_path) != runtime:
                raise ValueError("Codex version/executable or runner changed; use a new experiment")
            write_json(runtime_path, runtime)
        for job in jobs(manifest):
            previous = latest(directory, job)
            if previous and (previous["status"] == "success" or not args.retry_failed):
                continue
            if args.dry_run:
                print(json.dumps(command(args.codex, job["variant"], job["student"])))
                continue
            parent = directory / "runs" / job["job_id"]
            parent.mkdir(parents=True, exist_ok=True)
            number = len(list(parent.glob("attempt-*"))) + 1
            attempt = parent / f"attempt-{number:04d}"
            attempt.mkdir()
            workspace = attempt / "workspace"
            shutil.copytree(directory / "snapshot", workspace)
            result = dict(job_id=job["job_id"], variant=job["variant"]["id"], student=job["student"],
                          repeat=job["repeat"], status="interrupted", attempt=number,
                          started_at=datetime.now(timezone.utc).isoformat())
            write_json(attempt / "result.json", result)
            print(f"Running {job['job_id']} (attempt {number})", flush=True)
            started = time.monotonic()
            proc = None
            interrupted = False
            try:
                with (attempt / "events.jsonl").open("wb") as stdout, (attempt / "stderr.txt").open("wb") as stderr:
                    proc = subprocess.Popen(command(args.codex, job["variant"], job["student"]), cwd=workspace,
                                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
                    result["exit_code"] = proc.wait(timeout=manifest["config"]["timeout_seconds"])
                    result["status"] = "completed" if result["exit_code"] == 0 else "failed"
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                if proc is not None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                interrupted = isinstance(exc, KeyboardInterrupt)
                result["status"] = "interrupted" if interrupted else "timeout"
            except OSError as exc:
                result.update(status="failed", error=str(exc))
            result["wall_seconds"] = round(time.monotonic() - started, 6)
            result["usage"], result["completed_turns"], result["invalid_event_lines"] = parse_usage(attempt / "events.jsonl")
            report = workspace / job["student"] / "report.json"
            result["validation_errors"] = []
            try:
                if report.is_symlink():
                    raise ValueError("Report must not be a symlink")
                data = read_json(report)
                result["validation_errors"] = validate_report_data(data, job["student"])
            except (OSError, ValueError) as exc:
                result["validation_errors"] = [str(exc)]
            # Detect input mutation and unexpected outputs to keep attempts comparable.
            try:
                actual = hashes(workspace)
                unexpected = set(actual) - set(manifest["files"]) - {f"{job['student']}/report.json"}
                changed = any(actual.get(k) != v for k, v in manifest["files"].items())
                if changed or unexpected:
                    result["validation_errors"].append("Agent modified frozen inputs or wrote unexpected files")
            except ValueError as exc:
                result["validation_errors"].append(str(exc))
            if result["status"] == "completed":
                result["status"] = "invalid_report" if result["validation_errors"] else "success"
            if result["status"] == "success":
                result["report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
            write_json(attempt / "result.json", result)
            if interrupted:
                raise KeyboardInterrupt
        if args.dry_run:
            return 0
        analyze(argparse.Namespace(experiment=directory, ratings=[]), already_locked=True)
        return int(any(not (r := latest(directory, j)) or r["status"] != "success" for j in jobs(manifest)))


def blind_outputs(directory, manifest):
    cases = {}
    mapping = {}
    for job in jobs(manifest):
        cases.setdefault(job["case_id"], []).append(job)
    public = []
    for case, entries in sorted(cases.items()):
        random.Random(digest([manifest["experiment_id"], case])).shuffle(entries)
        outputs = []
        for i, job in enumerate(entries):
            result = latest(directory, job)
            report = None
            if result and result["status"] == "success":
                report = read_json(attempts(directory, job)[-1].parent / "workspace" / job["student"] / "report.json")
            output_id = digest([manifest["experiment_id"], job["job_id"], result.get("report_sha256") if result else None])[:24]
            mapping[output_id] = job
            outputs.append(dict(output_id=output_id, label=f"Output {i + 1}", report=report,
                                status="available" if report else "unavailable"))
        public.append(dict(case_id=case, student=entries[0]["student"], outputs=outputs))
    return public, mapping


def export(args):
    directory = args.experiment.resolve()
    with locked(directory):
        manifest = load_experiment(directory)
        cases, mapping = blind_outputs(directory, manifest)
        out = directory / "review"
        out.mkdir(exist_ok=True)
        snapshot = directory / "snapshot"
        sources = {r["full_name"]: {f: (snapshot / f).read_text(encoding="utf-8") for f in r["all_associated_files"].split(";")}
                   for r in csv_rows(snapshot / "associations.csv")}
        payload = dict(experiment_id=manifest["experiment_id"], cases=cases, sources=sources,
                       assignment=(snapshot / "task_extracted.txt").read_text(encoding="utf-8"),
                       requirements=read_json(snapshot / "task_requirements.json"), scores=SCORES)
        template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
        # JSON in a script block must escape '<', including attacker-supplied </script>.
        embedded = json.dumps(payload, ensure_ascii=True).replace("<", "\\u003c").replace("&", "\\u0026")
        (out / "review.html").write_text(template.replace("__EXPERIMENT_DATA__", embedded), encoding="utf-8")
        shutil.copyfile(Path(__file__).with_name("REVIEW_GUIDE.md"), out / "REVIEW_GUIDE.md")
        write_json(directory / "review_key.json", {key: value["job_id"] for key, value in mapping.items()})
        print(f"Reviewer package: {out} (keep review_key.json and runs local)")


def read_ratings(paths, manifest, mapping):
    ratings, seen = [], set()
    for path in paths:
        for row in csv_rows(path):
            if row.get("experiment_id") != manifest["experiment_id"] or row.get("output_id") not in mapping:
                raise ValueError("Ratings belong to another experiment or an older output")
            reviewer = row.get("reviewer_id", "").strip()
            if not reviewer:
                raise ValueError("Every rating needs a reviewer_id")
            key = (reviewer, row["output_id"])
            if key in seen:
                raise ValueError("Duplicate reviewer/output rating; supply only the latest export per reviewer")
            seen.add(key)
            for field in SCORES:
                try:
                    value = float(row[field])
                except (KeyError, ValueError):
                    raise ValueError(f"Missing or invalid score: {field}") from None
                if not math.isfinite(value) or value not in (1, 2, 3, 4, 5):
                    raise ValueError("Scores must be integers 1–5")
                row[field] = value
            row.update(variant=mapping[row["output_id"]]["variant"]["id"],
                       case_id=mapping[row["output_id"]]["case_id"])
            ratings.append(row)
    return ratings


def mean(values):
    return statistics.mean(values) if values else None


def analyze(args, already_locked=False):
    if not already_locked:
        with locked(args.experiment.resolve()):
            return analyze(args, already_locked=True)
    directory = args.experiment.resolve()
    manifest = load_experiment(directory)
    planned = jobs(manifest)
    cases, mapping = blind_outputs(directory, manifest)
    available = {o["output_id"] for case in cases for o in case["outputs"] if o["report"] is not None}
    mapping = {key: value for key, value in mapping.items() if key in available}
    ratings = read_ratings(args.ratings, manifest, mapping)
    all_attempts, results = [], {}
    for job in planned:
        result = latest(directory, job)
        results[job["job_id"]] = result
        for path in attempts(directory, job):
            r = read_json(path)
            all_attempts.append(dict(job_id=job["job_id"], variant=job["variant"]["id"], student=job["student"],
                                     repeat=job["repeat"], attempt=r["attempt"], status=r["status"],
                                     wall_seconds=r.get("wall_seconds"), **{k: r.get("usage", {}).get(k) for k in METRICS}))
    # Common successful cases across ALL variants avoid comparing easier surviving subsets.
    case_groups = {}
    for job in planned:
        case_groups.setdefault(job["case_id"], []).append(results[job["job_id"]])
    paired = {case for case, rs in case_groups.items() if all(r and r["status"] == "success" for r in rs)}
    token_paired = {case for case in paired if all(r.get("usage", {}).get("input_tokens") is not None and r.get("usage", {}).get("output_tokens") is not None for r in case_groups[case])}
    variants = manifest["config"]["variants"]
    complete_raters = {}
    for r in ratings:
        complete_raters.setdefault((r["reviewer_id"], r["case_id"]), set()).add(r["variant"])
    balanced_ratings = [r for r in ratings if len(complete_raters[(r["reviewer_id"], r["case_id"])]) == len(variants)]
    summary = []
    for v in variants:
        js = [j for j in planned if j["variant"]["id"] == v["id"]]
        rs = [results[j["job_id"]] for j in js if results[j["job_id"]]]
        ats = [r for r in all_attempts if r["variant"] == v["id"]]
        time_values = [results[j["job_id"]]["wall_seconds"] for j in js if j["case_id"] in paired]
        token_values = [sum(results[j["job_id"]]["usage"][k] for k in ("input_tokens", "output_tokens")) for j in js if j["case_id"] in token_paired]
        row = dict(variant=v["id"], model=v["model"], effort=v["effort"], planned=len(js),
                   successful=sum(r["status"] == "success" for r in rs), pending=len(js)-len(rs),
                   failed=sum(r["status"] != "success" for r in rs), attempts=len(ats),
                   measured_attempts=sum(r["wall_seconds"] is not None for r in ats),
                   measured_wall_seconds=sum(r["wall_seconds"] or 0 for r in ats),
                   paired_cases=len(paired), mean_wall_seconds=mean(time_values),
                   median_wall_seconds=statistics.median(time_values) if time_values else None,
                   token_paired_cases=len(token_paired), mean_total_tokens=mean(token_values))
        for key in METRICS:
            observed = [a[key] for a in ats if a[key] is not None]
            row[f"measured_{key}"] = sum(observed) if observed else None
            row[f"{key}_coverage"] = f"{len(observed)}/{len(ats)}"
        vr = [r for r in balanced_ratings if r["variant"] == v["id"]]
        row["quality_ratings"] = len(vr)
        for field in SCORES:
            row[f"mean_{field}"] = mean([r[field] for r in vr])
        summary.append(row)
    base = next(r for r in summary if r["variant"] == manifest["config"]["baseline"])
    for row in summary:
        for source, target in (("mean_wall_seconds", "time_vs_baseline"), ("mean_total_tokens", "tokens_vs_baseline")):
            row[target] = row[source] / base[source] if row[source] is not None and base[source] else None
    out = directory / "analysis"
    out.mkdir(exist_ok=True)
    write_json(out / "summary.json", summary)
    write_csv(out / "summary.csv", summary, summary[0].keys())
    write_csv(out / "attempts.csv", all_attempts, ("job_id", "variant", "student", "repeat", "attempt", "status", "wall_seconds", *METRICS))
    write_csv(out / "ratings_joined.csv", ratings, (*RATING_FIELDS, "variant", "case_id"))
    def fmt(x):
        return "—" if x is None else f"{x:,.2f}" if isinstance(x, float) else str(x)
    headings = ["Variant", "Model", "Effort", "OK / planned", "Failed / pending", "Attempts", "All measured seconds", "Mean seconds", "Time ×", "Mean tokens", "Tokens ×", "Quality / 5", "Ratings"]
    table_rows = [[r["variant"], r["model"], r["effort"], f"{r['successful']} / {r['planned']}",
                   f"{r['failed']} / {r['pending']}", r["attempts"], r["measured_wall_seconds"],
                   r["mean_wall_seconds"], r["time_vs_baseline"], r["mean_total_tokens"], r["tokens_vs_baseline"], r["mean_overall"], r["quality_ratings"]] for r in summary]
    note = (f"Baseline: {base['variant']}. Paired successful cases: {len(paired)}; paired cases with token telemetry: {len(token_paired)}. "
            "Means and ratios use these common cases only. All measured seconds and token totals include failed attempts and retries; "
            "interrupted attempts may have incomplete telemetry. Tokens = input + output; cached input is already part of input, "
            "and reasoning output is already part of output. Missing metrics are unknown, not zero. "
            "Quality means include only reviewer/case blocks rated for every variant. Configuration order is the display order, "
            "not a measured model-size ranking. Assignment analysis and local preparation are excluded. "
            "This pilot is descriptive; workload, caching, provider load, model variability and small sample size limit conclusions.")
    md = "# UZ experiment comparison\n\n" + note + "\n\n"
    md += "| " + " | ".join(headings) + " |\n| " + " | ".join("---" for _ in headings) + " |\n"
    for row in table_rows:
        md += "| " + " | ".join(fmt(x).replace("|", "\\|").replace("\n", " ") for x in row) + " |\n"
    (out / "summary.md").write_text(md, encoding="utf-8")
    markup = '<!doctype html><meta charset="utf-8"><title>UZ experiment comparison</title><style>body{font:16px system-ui;margin:40px;color:#183047;background:#f4f7fb}table{border-collapse:collapse;background:white;width:100%}td,th{padding:12px;border-bottom:1px solid #dce5ef;text-align:right}th{background:#183047;color:white}td:first-child,th:first-child{text-align:left}p{line-height:1.6;max-width:1000px}.table{overflow:auto}</style><h1>UZ experiment comparison</h1><p>' + html.escape(note) + '</p><div class="table"><table><thead><tr>'
    markup += ''.join('<th>'+html.escape(h)+'</th>' for h in headings) + '</tr></thead><tbody>'
    markup += ''.join('<tr>'+''.join('<td>'+html.escape(fmt(x))+'</td>' for x in row)+'</tr>' for row in table_rows)
    (out / "summary.html").write_text(markup + '</tbody></table></div>', encoding="utf-8")
    print(f"Analysis: {out / 'summary.html'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare", help="freeze a sample from an explicitly supplied pseudonymized UZ workspace")
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--matrix", type=Path, required=True)
    p.add_argument("--requirements", type=Path)
    p.add_argument("--count", type=int, default=10)
    p.add_argument("--seed", type=int, default=20261208)
    p.set_defaults(handler=prepare)
    for name, handler in (("run", run), ("export", export), ("analyze", analyze)):
        p = sub.add_parser(name)
        p.add_argument("--experiment", type=Path, required=True)
        p.set_defaults(handler=handler)
        if name == "run":
            p.add_argument("--codex", default="codex")
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--retry-failed", action="store_true")
        if name == "analyze":
            p.add_argument("--ratings", type=Path, nargs="*", default=[])
    args = parser.parse_args(argv)
    try:
        return args.handler(args) or 0
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted; finished attempts are preserved.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
