"""Course-owned final output entry point. Replace for other output formats."""
from slaif_defense_grading.courses import load_module
from slaif_defense_grading.finalize import finalize_outputs


def finalize(workspace, private_output, output, strict, setup_dir):
    return finalize_outputs(
        workspace, private_output, output, strict,
        validator=load_module(setup_dir / "report_validator.py").validate_report_text,
        pdf_renderer=load_module(setup_dir / "pdf_renderer.py"),
        html_template=setup_dir / "overview.html",
    )
