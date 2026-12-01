import json
from pathlib import Path
import shutil

import pytest

from slaif_defense_grading import courses
from slaif_defense_grading.courses import CourseSetup, get_course, finalize_course
from test_prepare import run_prepare


@pytest.mark.parametrize("name", ["RRZ", "UZ"])
def test_course_prepare_finalize_snapshot(tmp_path, name):
    workspace, private, result = run_prepare(tmp_path, extra_args=("--course", name))
    assert result.returncode == 0, result.stderr
    saved = private / "course_setup"
    assert json.loads((workspace / "course.json").read_text())["course"] == name
    assert (workspace / "AGENTS.md").read_bytes() == (saved / "AGENTS.md").read_bytes()
    assert not (workspace / "finalize.py").exists()
    # The private snapshot controls finalization, even if the workspace's copy is edited.
    (workspace / "course.json").write_text('{}')
    template = saved / "overview.html"
    template.write_text(template.read_text().replace('</body>', '<!-- course snapshot -->\n</body>'))
    before = {p.relative_to(workspace): p.read_bytes() for p in workspace.rglob('*') if p.is_file()}
    output = tmp_path / 'final'
    finalize_course(workspace, private, output)
    assert '<!-- course snapshot -->' in (output / 'final_report.html').read_text()
    assert before == {p.relative_to(workspace): p.read_bytes() for p in workspace.rglob('*') if p.is_file()}


def test_custom_input_contract_controls_text_selection(tmp_path, monkeypatch):
    root = tmp_path / 'setups'
    root.mkdir()
    shutil.copytree(get_course('UZ').path, root / 'CUSTOM')
    path = root / 'CUSTOM' / 'course.json'
    config = json.loads(path.read_text())
    config['course'] = 'CUSTOM'
    config['inputs']['text_suffixes'] = ['.md']
    path.write_text(json.dumps(config))
    monkeypatch.setattr(courses, 'COURSES_ROOT', root)
    # Exercise the actual preprocessor in-process so it sees the custom registry.
    from slaif_defense_grading.prepare import prepare_workspace
    source = tmp_path / 'inputs'
    source.mkdir()
    _, _, result = run_prepare(source)
    assert result.returncode == 0
    setup = get_course('CUSTOM')
    workspace = tmp_path / 'custom-workspace'
    prepare_workspace(
        input_zips=[source / 'moodle_export.zip'], students_csv=source / 'students.csv',
        task_file=source / 'assignment.tex', workspace=workspace,
        private_output=tmp_path / 'custom-private',
        template_path=Path(__file__).resolve().parents[1] / 'templates/process.sh.tpl',
        workspace_agents_template=setup.path / 'AGENTS.md',
        report_template=setup.path / 'report_template.json', course_setup=setup,
    )
    submission = (workspace / 'Student_0001.txt').read_text()
    assert 'notes.md' in submission
    assert 'main.py' not in submission


def test_course_rejects_bad_contract_and_paths(tmp_path):
    with pytest.raises(ValueError):
        get_course('../RRZ')
    shutil.copytree(get_course('RRZ').path, tmp_path / 'setup')
    path = tmp_path / 'setup/course.json'
    data = json.loads(path.read_text())
    data['inputs']['text_suffixes'].append('.pdf')
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='opaque'):
        CourseSetup.read(path.parent)


def test_custom_finalizer_needs_no_html_or_pdf(tmp_path):
    private = tmp_path / 'private'
    private.mkdir()
    shutil.copytree(get_course('UZ').path, private / 'course_setup')
    setup = private / 'course_setup'
    path = setup / 'course.json'
    config = json.loads(path.read_text())
    config['assets'] = []
    path.write_text(json.dumps(config))
    (setup / 'overview.html').unlink()
    (setup / 'pdf_renderer.py').unlink()
    (setup / 'finalize.py').write_text('def finalize(**kwargs):\n    return "custom output"\n')
    assert finalize_course(tmp_path / 'workspace', private, tmp_path / 'out') == 'custom output'


def test_missing_snapshot_does_not_fall_back_for_course_workspace(tmp_path):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    (workspace / 'course.json').write_text('{}')
    with pytest.raises(ValueError, match='missing its private'):
        finalize_course(workspace, tmp_path / 'private', tmp_path / 'out')


def test_opaque_document_cannot_be_selected_as_text_by_filename(tmp_path):
    from slaif_defense_grading.io_utils import list_readable_files
    (tmp_path / 'report.pdf').write_text('Synthetic opaque contents')
    assert list_readable_files(tmp_path, [], ['report.pdf']) == []
