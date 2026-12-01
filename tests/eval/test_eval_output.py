"""Writing the files of ``mcph eval``."""

import pytest

from mcph.eval import EvalError, write_file


def test_a_file_is_written(tmp_path):
    path = tmp_path / "report.json"

    write_file(path, '{"a": 1}\n')

    assert path.read_text() == '{"a": 1}\n'


def test_the_directories_the_file_needs_are_made(tmp_path):
    path = tmp_path / "out" / "deeper" / "report.xml"

    write_file(path, "<x/>")

    assert path.read_text() == "<x/>"


def test_a_file_that_is_there_is_replaced(tmp_path):
    path = tmp_path / "report.json"
    path.write_text("old and much longer than the new text")

    write_file(path, "new")

    assert path.read_text() == "new"


def test_text_is_written_as_utf_8(tmp_path):
    path = tmp_path / "report.xml"

    write_file(path, "zażółć ☃")

    assert path.read_bytes() == "zażółć ☃".encode()


def test_a_file_under_a_mcph_directory_gets_the_gitignore_of_that_directory(tmp_path):
    path = tmp_path / ".mcph" / "runs" / "today.json"

    write_file(path, "{}")

    assert (tmp_path / ".mcph" / ".gitignore").read_text() == "*\n"
    assert path.read_text() == "{}"


def test_a_gitignore_that_is_there_is_left_alone(tmp_path):
    marker = tmp_path / ".mcph" / ".gitignore"
    marker.parent.mkdir()
    marker.write_text("mine\n")

    write_file(tmp_path / ".mcph" / "today.json", "{}")

    assert marker.read_text() == "mine\n"


def test_a_file_elsewhere_gets_no_gitignore(tmp_path):
    write_file(tmp_path / "out" / "report.json", "{}")

    assert sorted(p.name for p in tmp_path.rglob("*")) == ["out", "report.json"]


def test_a_path_that_is_a_directory_is_an_error_that_names_it(tmp_path):
    with pytest.raises(EvalError) as caught:
        write_file(tmp_path, "{}")

    assert str(caught.value).startswith(f"cannot write {tmp_path}: ")


def test_a_directory_that_cannot_be_made_is_an_error_that_names_the_file(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a directory should be")
    path = blocker / "report.json"

    with pytest.raises(EvalError) as caught:
        write_file(path, "{}")

    assert str(caught.value).startswith(f"cannot write {path}: ")
