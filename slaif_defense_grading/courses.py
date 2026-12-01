"""Trusted, instructor-maintained course setups (never loaded from agent output)."""
from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import re
import shutil

COURSES_ROOT = Path(__file__).resolve().parent.parent / "courses"
SETUP_FILES = ("course.json", "AGENTS.md", "report_template.json", "report_validator.py",
               "finalize.py")


def load_module(path):
    spec = importlib.util.spec_from_file_location("course_extension", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class CourseSetup:
    path: Path
    config: dict

    @classmethod
    def read(cls, path):
        config = json.loads((path / "course.json").read_text(encoding="utf-8"))
        if config.get("version") != 1 or config.get("finalizer") != "finalize.py":
            raise ValueError("unsupported course setup version or finalizer")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", config.get("course", "")):
            raise ValueError("invalid course identifier")
        inputs = config["inputs"]
        if inputs.get("container") != "zip":
            raise ValueError("local preprocessing currently requires ZIP containers")
        for key in ("text_suffixes", "text_filenames"):
            values = inputs.get(key)
            if not isinstance(values, list) or not all(isinstance(v, str) and v == v.lower() for v in values):
                raise ValueError(f"inputs.{key} must be a list of lowercase strings")
        if inputs.get("roster_required_columns") != ["name", "surname"]:
            raise ValueError("roster_required_columns must be name, surname")
        # Never route opaque formats through the text redaction pipeline.
        from .models import DOCUMENT_SUFFIXES
        if DOCUMENT_SUFFIXES.intersection(inputs["text_suffixes"]):
            raise ValueError("opaque documents cannot be declared as text inputs")
        assets = config.get("assets", [])
        if not isinstance(assets, list) or not all(isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", n) and n not in {".", ".."} for n in assets):
            raise ValueError("assets must be plain filenames")
        for name in (*SETUP_FILES, *assets):
            if not (path / name).is_file() or (path / name).is_symlink():
                raise ValueError(f"missing or symlinked course file: {name}")
        json.loads((path / "report_template.json").read_text(encoding="utf-8"))
        return cls(path, config)

    def snapshot(self, private_output, workspace):
        target = private_output / "course_setup"
        target.mkdir(exist_ok=True)
        for name in (*SETUP_FILES, *self.config.get("assets", [])):
            shutil.copy2(self.path / name, target / name)
        shutil.copy2(self.path / "course.json", workspace / "course.json")


def get_course(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("course must be a directory name under courses/")
    return CourseSetup.read(COURSES_ROOT / name)


def finalize_course(workspace, private_output, output, strict=False):
    path = private_output / "course_setup"
    if not path.exists():
        if (workspace / "course.json").exists():
            raise ValueError("prepared course workspace is missing its private course_setup snapshot")
        # Workspaces prepared before course setups were introduced.
        from .finalize import finalize_outputs
        return finalize_outputs(workspace, private_output, output, strict)
    setup = CourseSetup.read(path)
    return load_module(path / "finalize.py").finalize(
        workspace=workspace, private_output=private_output, output=output,
        strict=strict, setup_dir=setup.path,
    )
