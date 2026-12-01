from __future__ import annotations

import argparse
import textwrap
from pathlib import Path
from typing import Optional, Sequence

from .io_utils import eprint
from .courses import get_course, finalize_course
from .prepare import prepare_workspace


REPO_ROOT = Path(__file__).resolve().parent.parent


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slaif-defense-grading.py",
        description=(
            "Local prepare/finalize workflow for AI-assisted oral-defense questions. "
            "Use prepare before running the agent, then finalize after reports are generated."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", metavar="command")

    prepare_parser = subparsers.add_parser(
        "prepare",
        help="create a pseudonymized agent workspace from local instructor data",
        description=textwrap.dedent(
            """\
            Create a pseudonymized workspace for later AI-assisted oral-defense question preparation.

            Real roster data is read locally from --students-csv. The generated workspace
            receives only pseudonyms, a canonical task.* assignment file, a workspace
            AGENTS.md, a report template, a standalone report_validator.py helper,
            a locally extracted task_extracted.txt text version of the assignment,
            pseudonymized submission text files, associations.csv, and a locally
            rendered process.sh. The one-time task_requirements.json requirements
            analysis is generated at most once by process.sh's assignment-analysis
            command. The private pseudonym map,
            student-output copies, and preprocessing report are written under
            --private-output, outside the workspace.
            """
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_prepare_arguments(prepare_parser)

    finalize_parser = subparsers.add_parser(
        "finalize",
        help="collect pseudonymized agent outputs into private named instructor outputs",
        description=textwrap.dedent(
            """\
            Create private named final outputs after the agent has run in the pseudonymized
            workspace. This command reads the workspace and private prepare outputs, maps
            pseudonyms back to real local roster rows, and writes instructor-facing files
            under --output. It does not modify the pseudonymized workspace. By default,
            partial results are allowed and missing reports are recorded; --strict requires
            every expected report to be present and valid.
            """
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_finalize_arguments(finalize_parser)
    return parser


# DEFAULT_CODEX_PROFILE = "qwen-neumann"
DEFAULT_CODEX_PROFILE = "early-beta"
DEFAULT_CODEX_REASONING_EFFORT = "medium"

# Central validation point for reasoning effort values, shared by the CLI and
# the activate_assignment.sh wrapper (which passes its optional third argument
# straight through to --codex-reasoning-effort instead of keeping its own list).
CODEX_REASONING_EFFORTS = ("none", "low", "medium", "high", "xhigh")


def add_prepare_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--course", default="RRZ", help="Setup directory under courses/ (default: RRZ).")
    parser.add_argument(
        "--codex-profile",
        default=DEFAULT_CODEX_PROFILE,
        help=(
            "Codex profile (a $CODEX_HOME/<profile>.config.toml file) rendered into process.sh as "
            f"'-p <profile>'. Default: {DEFAULT_CODEX_PROFILE} (local Qwen on Neumann). "
            "Use 'none' to omit the flag and let Codex pick its own default model."
        ),
    )
    parser.add_argument(
        "--codex-reasoning-effort",
        default=DEFAULT_CODEX_REASONING_EFFORT,
        choices=list(CODEX_REASONING_EFFORTS),
        help=(
            "Reasoning effort rendered into process.sh as '-c model_reasoning_effort=<effort>'. "
            "The qwen-neumann model supports low/medium/xhigh; higher values are slower per student. "
            f"Default: {DEFAULT_CODEX_REASONING_EFFORT}. Use 'none' to omit the flag and fall back to "
            "the profile/CLI default."
        ),
    )
    parser.add_argument(
        "--input-file",
        "-i",
        nargs="+",
        required=True,
        help=(
            "Path(s) to one or more Moodle/Canvas master ZIP exports. Later ZIPs override "
            "earlier submissions for duplicate LMS student folders."
        ),
    )
    parser.add_argument("--students-csv", required=True, help="Private local roster CSV with at least name,surname.")
    parser.add_argument(
        "--student-order-file",
        help=(
            "Optional private, headerless text file with one student_id per line. Listed students are "
            "pseudonymized and processed first in file order; unlisted students retain CSV order afterward."
        ),
    )
    parser.add_argument(
        "--task-file",
        required=True,
        help=(
            "Instructor assignment file. It is copied into the generated workspace under a "
            "canonical task.* name such as task.tex or task.pdf."
        ),
    )
    parser.add_argument("--workspace", required=True, help="Agent-facing output workspace with pseudonymized data only.")
    parser.add_argument(
        "--private-output",
        required=True,
        help="Private output directory for pseudonym_map.csv and preprocessing_report.md. Must be outside --workspace.",
    )
    parser.add_argument(
        "--include-opaque-documents",
        action="store_true",
        help=(
            "Opt in to copying opaque documents such as PDF/DOCX/DOC/ODT/RTF under pseudonymized filenames. "
            "This weakens the privacy guarantee because internal content and metadata are not redacted."
        ),
    )


def add_finalize_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", required=True, help="Prepared pseudonymized workspace after the agent has run.")
    parser.add_argument("--private-output", required=True, help="Private output directory created by prepare.")
    parser.add_argument("--output", required=True, help="Private final output directory for named instructor outputs.")
    parser.add_argument("--strict", action="store_true", help="Fail if any expected report.json is missing or invalid.")


def build_prepare_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slaif-defense-grading.py prepare",
        description="Create a pseudonymized workspace from local instructor data.",
    )
    add_prepare_arguments(parser)
    return parser


def build_finalize_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slaif-defense-grading.py finalize",
        description="Create private named final outputs from a completed pseudonymized workspace.",
    )
    add_finalize_arguments(parser)
    return parser


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    return build_arg_parser().parse_args(argv)


def run_prepare(args: argparse.Namespace) -> int:
    input_zips = [Path(raw).expanduser().resolve() for raw in args.input_file]
    students_csv = Path(args.students_csv).expanduser().resolve()
    student_order_file = Path(args.student_order_file).expanduser().resolve() if args.student_order_file else None
    task_file = Path(args.task_file).expanduser().resolve()
    workspace = Path(args.workspace).expanduser().resolve()
    private_output = Path(args.private_output).expanduser().resolve()
    template_path = REPO_ROOT / "templates" / "process.sh.tpl"
    codex_profile = args.codex_profile.strip()
    if codex_profile.casefold() in {"", "none"}:
        codex_profile = None
    reasoning_effort = args.codex_reasoning_effort.strip()
    if reasoning_effort.casefold() in {"", "none"}:
        reasoning_effort = None

    try:
        course_setup = get_course(args.course)
        result = prepare_workspace(
            input_zips=input_zips,
            students_csv=students_csv,
            student_order_file=student_order_file,
            task_file=task_file,
            workspace=workspace,
            private_output=private_output,
            template_path=template_path,
            workspace_agents_template=course_setup.path / "AGENTS.md",
            report_template=course_setup.path / "report_template.json",
            course_setup=course_setup,
            include_opaque_documents=args.include_opaque_documents,
            codex_profile=codex_profile,
            reasoning_effort=reasoning_effort,
        )
    except Exception as exc:  # noqa: BLE001
        eprint(f"ERROR: prepare failed: {exc}")
        return 2

    eprint(
        "[slaif-defense-grading] Prepared pseudonymized workspace "
        f"({result.matched_count}/{result.roster_count} students matched): {workspace}"
    )
    eprint(f"[slaif-defense-grading] Private outputs: {private_output}")
    return 0


def run_finalize(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).expanduser().resolve()
    private_output = Path(args.private_output).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()

    try:
        result = finalize_course(
            workspace=workspace,
            private_output=private_output,
            output=output,
            strict=args.strict,
        )
    except Exception as exc:  # noqa: BLE001
        eprint(f"ERROR: finalize failed: {exc}")
        return 2

    eprint(
        "[slaif-defense-grading] Finalized private outputs "
        f"({result.found_reports}/{result.roster_count} reports found, "
        f"{result.copied_student_outputs} student outputs copied): {output}"
    )
    if result.final_report_pdf:
        eprint(f"[slaif-defense-grading] Final report (single-table overview): {output / result.final_report_pdf}")
    if result.final_report_html:
        eprint(f"[slaif-defense-grading] Final report (local HTML viewer): {output / result.final_report_html}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    if argv is None:
        import sys

        argv = sys.argv[1:]

    argv = list(argv)
    if not argv:
        build_arg_parser().print_help()
        return 0

    if argv[0] == "prepare":
        return run_prepare(build_prepare_parser().parse_args(argv[1:]))

    if argv[0] == "finalize":
        return run_finalize(build_finalize_parser().parse_args(argv[1:]))

    if argv[0] in {"-h", "--help"}:
        build_arg_parser().print_help()
        return 0

    build_arg_parser().parse_args(argv)
    return 2
