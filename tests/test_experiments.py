"""Synthetic end-to-end experiments; never invoke a real model."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from experiments import benchmark as b


@pytest.fixture
def prepared(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    rows = []
    for i in range(1, 13):
        p = f"Student {i:04d}"
        name = f"Student_{i:04d}.txt"
        (source / name).write_text(f"==== BEGIN {p} | submission | main.py ====\nprint({i})\n==== END {p} | submission | main.py ====\n")
        rows.append(dict(name="Student", surname=f"{i:04d}", full_name=p, associated_txt_files=name,
                         associated_document_files="", all_associated_files=name, status="matched", evidence="synthetic"))
    b.write_csv(source / "associations.csv", rows, rows[0].keys())
    b.write_csv(source / "students.csv", [{k: r[k] for k in ("name", "surname", "full_name")} for r in rows], ("name", "surname", "full_name"))
    (source / "task.txt").write_text("Print a number.")
    (source / "task_extracted.txt").write_text("Print a number.")
    b.write_json(source / "task_requirements.json", dict(schema_version=1, requirements=[dict(id="task-001", description="Print a number", source_reference="task.txt line 1")], notes=""))
    # Deliberately extra private and stale material must never be copied.
    (source / "pseudonym_map.csv").write_text("private-canary@example.invalid")
    (source / "Student 0001").mkdir()
    (source / "Student 0001" / "report.json").write_text("old report")
    matrix = tmp_path / "matrix.json"
    b.write_json(matrix, dict(baseline="small", repetitions=1, timeout_seconds=5, variants=[
        dict(id="small", model="fake-small", effort="low"), dict(id="large", model="fake-large", effort="high")]))
    return source, matrix


def freeze(tmp_path, prepared, count=2):
    source, matrix = prepared
    out = tmp_path / "experiment"
    b.prepare(argparse.Namespace(workspace=source, output=out, matrix=matrix, requirements=None, count=count, seed=7))
    return out


def fake_codex(tmp_path):
    executable = tmp_path / "fake-codex"
    executable.write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
if '--version' in sys.argv:
    print('fake-codex 1.0')
    raise SystemExit(0)
p = sys.argv[-1].removeprefix('Run submission assessment for ')
model = sys.argv[sys.argv.index('-m')+1]
# A fresh workspace must never contain a previous student's output.
assert not list(Path('.').glob('Student */report.json'))
assert Path('task_requirements.json').exists()
report = dict(pseudonym=p, assignment_submitted=True, all_tasks_implemented=True,
 task_details=[], looks_llm_generated='uncertain', llm_generation_indicators=[],
 code_copy_indications=[], notes='Evidence </script><script>alert(1)</script>')
Path(p).mkdir()
Path(p, 'report.json').write_text(json.dumps(report))
n = 200 if model == 'fake-large' else 100
print(json.dumps(dict(type='turn.completed', usage=dict(input_tokens=n, cached_input_tokens=20, output_tokens=n//2, reasoning_output_tokens=10))))
''')
    executable.chmod(0o755)
    return str(executable)


def execute(out, executable, retry=False):
    return b.run(argparse.Namespace(experiment=out, codex=executable, dry_run=False, retry_failed=retry))


def test_frozen_sample_is_reproducible_private_and_immutable(tmp_path, prepared):
    out = freeze(tmp_path, prepared, count=10)
    manifest = b.load_experiment(out)
    assert len(manifest["students"]) == 10
    assert manifest["students"] == sorted(manifest["students"])
    assert not (out / "snapshot" / "pseudonym_map.csv").exists()
    assert not list((out / "snapshot").glob("Student */report.json"))
    assert (out / "snapshot" / "process.sh").stat().st_mode & 0o111
    subprocess.run(["bash", "-n", str(out / "snapshot" / "process.sh")], check=True)
    for path in (out / "snapshot").rglob("*"):
        if path.is_file():
            assert "private-canary" not in path.read_text()
    second = tmp_path / "second"
    b.prepare(argparse.Namespace(workspace=prepared[0], output=second, matrix=prepared[1], requirements=None, count=10, seed=7))
    assert b.load_experiment(second) == manifest
    (out / "snapshot" / "task.txt").write_text("changed")
    with pytest.raises(ValueError, match="Frozen inputs changed"):
        b.load_experiment(out)


@pytest.mark.parametrize("filename", ["../outside.txt", "/etc/passwd", "Student_0001.pdf"])
def test_rejects_traversal_and_opaque_files(tmp_path, prepared, filename):
    source, matrix = prepared
    rows = b.csv_rows(source / "associations.csv")
    for row in rows:
        row["all_associated_files"] = filename
    b.write_csv(source / "associations.csv", rows, rows[0].keys())
    with pytest.raises(ValueError):
        freeze(tmp_path, prepared)
    assert not (tmp_path / "experiment").exists()


def test_rejects_symlink_and_short_cohort(tmp_path, prepared):
    with pytest.raises(ValueError, match="found 12"):
        freeze(tmp_path, prepared, 13)
    source, _ = prepared
    for p in source.glob("Student_*.txt"):
        p.unlink()
        p.symlink_to(source / "task.txt")
    with pytest.raises(ValueError, match="Symlink"):
        freeze(tmp_path, prepared)


def test_end_to_end_resume_export_ratings_and_ratios(tmp_path, prepared):
    out = freeze(tmp_path, prepared)
    executable = fake_codex(tmp_path)
    before = b.hashes(prepared[0])
    assert execute(out, executable) == 0
    assert execute(out, executable) == 0
    assert len(list((out / "runs").glob("*/attempt-*/result.json"))) == 4
    assert b.hashes(prepared[0]) == before
    summary = b.read_json(out / "analysis" / "summary.json")
    assert summary[1]["tokens_vs_baseline"] == 2
    assert summary[0]["mean_total_tokens"] == 150  # cache/reasoning not double counted
    assert summary[0]["paired_cases"] == 2
    b.export(argparse.Namespace(experiment=out))
    viewer = (out / "review" / "review.html").read_text()
    assert "fake-small" not in viewer and "fake-large" not in viewer
    assert "private-canary" not in viewer
    assert "</script><script>alert(1)</script>" not in viewer
    assert "\\u003c/script>" in viewer
    # Check JS syntax without installing a browser.
    js = viewer.split('<script>')[1].split('</script>')[0]
    script = tmp_path / "viewer.js"
    script.write_text(js)
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(script)], check=True)
    cases, mapping = b.blind_outputs(out, b.load_experiment(out))
    ratings = []
    for case in cases:
        for output in case["outputs"]:
            ratings.append(dict(experiment_id=b.load_experiment(out)["experiment_id"], reviewer_id="reviewer-01",
                                output_id=output["output_id"], **{s: 4 for s in b.SCORES}, comments="synthetic feedback"))
    scores = tmp_path / "scores.csv"
    b.write_csv(scores, ratings, b.RATING_FIELDS)
    b.analyze(argparse.Namespace(experiment=out, ratings=[scores]))
    assert all(r["mean_overall"] == 4 for r in b.read_json(out / "analysis" / "summary.json"))
    with pytest.raises(ValueError, match="Duplicate"):
        b.analyze(argparse.Namespace(experiment=out, ratings=[scores, scores]))
    ratings[0]["overall"] = "nan"
    b.write_csv(scores, ratings, b.RATING_FIELDS)
    with pytest.raises(ValueError, match="Scores"):
        b.analyze(argparse.Namespace(experiment=out, ratings=[scores]))


def test_failures_missing_usage_and_retry_cost_are_preserved(tmp_path, prepared):
    out = freeze(tmp_path, prepared)
    executable = Path(fake_codex(tmp_path))
    original = executable.read_text()
    executable.write_text(original.replace("report = dict", "\nif model == 'fake-large':\n    print('not json')\n    raise SystemExit(1)\nreport = dict"))
    assert execute(out, str(executable)) == 1
    assert execute(out, str(executable)) == 1
    summary = b.read_json(out / "analysis" / "summary.json")
    assert summary[1]["failed"] == 2
    assert summary[0]["paired_cases"] == 0
    assert summary[1]["measured_input_tokens"] is None
    assert summary[1]["input_tokens_coverage"] == "0/2"
    executable.write_text(original)
    assert execute(out, str(executable), retry=True) == 0
    summary = b.read_json(out / "analysis" / "summary.json")
    assert summary[1]["attempts"] == 4
    assert summary[1]["successful"] == 2
    assert summary[1]["input_tokens_coverage"] == "2/4"
    assert len(list((out / "runs").glob("*/attempt-*/result.json"))) == 6


def test_usage_multiple_turns_and_absent_metrics(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text('\n'.join(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=10, output_tokens=5))) for _ in range(2)))
    usage, turns, errors = b.parse_usage(path)
    assert usage == dict(input_tokens=20, output_tokens=10, cached_input_tokens=None, reasoning_output_tokens=None)
    assert turns == 2 and errors == 0


def test_mutated_report_and_inputs_fail(tmp_path, prepared):
    out = freeze(tmp_path, prepared)
    executable = Path(fake_codex(tmp_path))
    executable.write_text(executable.read_text() + "\nPath('task.txt').write_text('mutated')\n")
    assert execute(out, str(executable)) == 1
    assert all(b.read_json(p)["status"] == "invalid_report" for p in (out / "runs").glob("*/attempt-*/result.json"))
    b.load_experiment(out)  # original snapshot is intact


def test_config_and_dry_run(tmp_path, prepared, capsys):
    out = freeze(tmp_path, prepared)
    assert b.run(argparse.Namespace(experiment=out, codex="not-installed", dry_run=True, retry_failed=False)) == 0
    assert not (out / "runs").exists()
    assert '--json' in capsys.readouterr().out
    manifest = b.read_json(out / "manifest.json")
    manifest["config"]["variants"][0]["model"] = "changed"
    b.write_json(out / "manifest.json", manifest)
    with pytest.raises(ValueError, match="Manifest changed"):
        b.load_experiment(out)


def test_timeout_and_report_tampering(tmp_path, prepared):
    source, matrix = prepared
    config = b.read_json(matrix)
    config['timeout_seconds'] = 1
    b.write_json(matrix, config)
    out = freeze(tmp_path, prepared, count=1)
    executable = Path(fake_codex(tmp_path))
    original = executable.read_text()
    executable.write_text(original.replace("p = sys.argv", "import time\ntime.sleep(2)\np = sys.argv"))
    assert execute(out, str(executable)) == 1
    assert all(b.read_json(p)['status'] == 'timeout' for p in (out / 'runs').glob('*/attempt-*/result.json'))
    executable.write_text(original)
    assert execute(out, str(executable), retry=True) == 0
    job = b.jobs(b.load_experiment(out))[0]
    path = b.attempts(out, job)[-1].parent / 'workspace' / job['student'] / 'report.json'
    path.write_text('{}')
    with pytest.raises(ValueError, match='completed report changed'):
        b.latest(out, job)


def test_incomplete_ratings_do_not_bias_quality_means(tmp_path, prepared):
    out = freeze(tmp_path, prepared, count=1)
    assert execute(out, fake_codex(tmp_path)) == 0
    manifest = b.load_experiment(out)
    cases, _ = b.blind_outputs(out, manifest)
    ratings = [dict(experiment_id=manifest['experiment_id'], reviewer_id='reviewer-01',
                    output_id=cases[0]['outputs'][0]['output_id'], **{s: 5 for s in b.SCORES}, comments='')]
    scores = tmp_path / 'partial.csv'
    b.write_csv(scores, ratings, b.RATING_FIELDS)
    b.analyze(argparse.Namespace(experiment=out, ratings=[scores]))
    assert all(r['mean_overall'] is None for r in b.read_json(out / 'analysis' / 'summary.json'))
    assert len(b.csv_rows(out / 'analysis' / 'ratings_joined.csv')) == 1
    ratings[0]['experiment_id'] = 'another-experiment'
    b.write_csv(scores, ratings, b.RATING_FIELDS)
    with pytest.raises(ValueError, match='another experiment'):
        b.analyze(argparse.Namespace(experiment=out, ratings=[scores]))
