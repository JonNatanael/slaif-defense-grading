from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

FINAL_REPORT_HTML = "final_report.html"

# ==== BEGIN Student 0001 | submission | main.py ====
_SECTION_RE = re.compile(r"^==== BEGIN [^|]*\s*\|[^|]*\|\s*(?P<file>.+?)\s*====\s*$")
_SECTION_END_RE = re.compile(r"^==== END .*====\s*$")


def load_code_files(output_txt: Path) -> List[Dict[str, object]]:
    """Extract individual submission files from a named concatenated student output.

    The concatenated text uses '==== BEGIN <pseudonym> | submission | <file> ===='
    markers; line 1 of a file is the first line after its BEGIN marker.
    """
    files: List[Dict[str, object]] = []
    try:
        lines = output_txt.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return files
    current: Optional[Dict[str, object]] = None
    for line in lines:
        begin = _SECTION_RE.match(line)
        if begin is not None:
            if current is not None:
                files.append(current)
            current = {"file": begin.group("file"), "lines": []}
            continue
        if current is not None:
            if _SECTION_END_RE.match(line):
                files.append(current)
                current = None
            else:
                current["lines"].append(line)
    if current is not None:
        files.append(current)
    return files


def _read_index_rows(output: Path) -> List[Dict[str, str]]:
    with (output / "final_index.csv").open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _read_overview_rows(output: Path) -> List[Dict[str, str]]:
    try:
        with (output / "final_report.csv").open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _read_missing_reasons(output: Path) -> Dict[str, str]:
    try:
        with (output / "missing_reports.csv").open("r", encoding="utf-8-sig", newline="") as f:
            return {row["pseudonym"]: row.get("reason", "") for row in csv.DictReader(f)}
    except OSError:
        return {}


def _load_named_report(output: Path, rel_path: str) -> Tuple[Optional[Dict[str, object]], str]:
    if not rel_path:
        return None, "No report"
    path = output / rel_path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "No report"
    if not isinstance(data, dict):
        return None, "No report"
    return data, ""


def build_html_data(output: Path) -> List[Dict[str, object]]:
    """Assemble viewer data solely from the final (private, named) outputs."""
    index_rows = _read_index_rows(output)
    overview_rows = _read_overview_rows(output)
    missing_reasons = _read_missing_reasons(output)
    students: List[Dict[str, object]] = []
    for i, row in enumerate(index_rows):
        pseudonym = row.get("pseudonym", "")
        overview = overview_rows[i] if i < len(overview_rows) else {}
        report, _ = _load_named_report(output, row.get("report_json_file", ""))
        code_files: List[Dict[str, object]] = []
        student_output_file = row.get("student_output_file", "")
        if student_output_file:
            code_files = load_code_files(output / student_output_file)
        students.append(
            {
                "id": row.get("full_name", "").strip() or pseudonym or f"student_{i}",
                "name": row.get("full_name", ""),
                "pseudonym": pseudonym,
                "status": row.get("report_status", "missing"),
                "missingReason": missing_reasons.get(pseudonym, ""),
                "reportPdf": row.get("report_pdf_file", ""),
                "reportJson": row.get("report_json_file", ""),
                "studentOutputFile": student_output_file,
                "overview": {
                    "all_tasks_implemented": overview.get("all_tasks_implemented", "Unknown"),
                    "copying_indications": overview.get("copying_indications", "Unknown"),
                    "llm_indications": overview.get("llm_indications", "Unknown"),
                    "notes": overview.get("notes", ""),
                },
                "report": report,
                "code": code_files,
            }
        )
    return students





def render_final_report_html(output: Path, template_path: Optional[Path] = None) -> Path:
    """Render the self-contained local HTML viewer from the final outputs.

    Built post festum: it reads only files already written under `output`
    (final_index.csv, final_report.csv, missing_reports.csv, the named
    instructor reports and the named student outputs).
    """
    students = build_html_data(output)
    payload = json.dumps({"students": students}, ensure_ascii=False).replace("</", "<\\/")
    template_path = template_path or Path(__file__).resolve().parent.parent / "courses" / "RRZ" / "overview.html"
    html = template_path.read_text(encoding="utf-8").replace("__DATA__", payload)
    output_path = output / FINAL_REPORT_HTML
    output_path.write_text(html, encoding="utf-8", newline="\n")
    return output_path
