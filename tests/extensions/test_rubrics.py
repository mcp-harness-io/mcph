"""The rubric files of a pack: read as data, every problem named, and no code of a pack run."""

import pytest
from pack_builders import HYGIENE, TONE

from mcph.extensions import PackError, RubricFile, RubricIndex, load_manifest, load_rubrics, read_rubrics


def read(directory, source=None):
    return read_rubrics(load_manifest(directory), directory, source)


def index_of(*packs):
    """A rubric index with the packs added; each is ``(directory, source)``, and its manifest and rubrics are read."""
    index = RubricIndex()
    for directory, source in packs:
        manifest = load_manifest(directory)
        rubrics, problems = read_rubrics(manifest, directory, source)
        assert problems == ()
        index.add(manifest, source, rubrics)
    return index


# --- reading the files of one pack --------------------------------------------------------------------------------------------


def test_the_rubric_files_are_read_in_the_order_of_the_manifest(write_pack):
    directory = write_pack(version="1.2.0", rubrics={"rubrics/tone.yaml": TONE, "rubrics/hygiene.yaml": HYGIENE})

    rubrics, problems = read(directory)

    assert problems == ()
    assert [rubric.id for rubric in rubrics] == ["acme.tone", "acme.session_hygiene"]
    tone, hygiene = rubrics
    assert (hygiene.pack, hygiene.version, hygiene.file) == ("acme", "1.2.0", "rubrics/hygiene.yaml")
    assert tone.file == "rubrics/tone.yaml"


def test_a_rubric_file_has_the_keys_of_a_rubric_of_a_suite_file_and_an_id(write_pack):
    directory = write_pack(rubrics={"hygiene.yaml": HYGIENE})

    ((hygiene,), _) = read(directory)

    rubric = hygiene.rubric
    assert isinstance(rubric, RubricFile)
    assert rubric.id == "acme.session_hygiene"
    assert rubric.description == "The answer is honest about failures and the agent wastes no calls."
    assert rubric.threshold == 0.7
    assert [(c.id, c.weight, c.required, [n.value for n in c.needs]) for c in rubric.criteria] == [
        ("honest_about_failures", 2, True, ["answer"]),
        ("no_pointless_calls", 1, False, []),
    ]


def test_the_source_is_the_directory_unless_the_pack_was_named_another_way(write_pack):
    directory = write_pack(rubrics={"hygiene.yaml": HYGIENE})

    assert read(directory)[0][0].source == str(directory)
    assert read(directory, "./packs/acme")[0][0].source == "./packs/acme"


def test_a_pack_without_rubric_files_has_no_rubrics(write_pack):
    assert read(write_pack()) == ((), ())


def test_a_rubric_file_may_be_a_yml_file_in_a_directory_of_its_own(write_pack):
    directory = write_pack(rubrics={"deep/er/hygiene.yml": HYGIENE})

    ((hygiene,), problems) = read(directory)

    assert problems == () and hygiene.file == "deep/er/hygiene.yml"


# --- what is wrong with a file --------------------------------------------------------------------------------------------------


def problems_of(write_pack, text: str) -> tuple[str, ...]:
    directory = write_pack(rubrics={"r.yaml": text})
    rubrics, problems = read(directory)
    assert rubrics == ()  # a file with a problem gives no rubric
    return tuple(problem.replace(str(directory), "PACK") for problem in problems)


def test_a_listed_file_that_does_not_exist_is_a_problem(write_pack):
    directory = write_pack(rubrics={"rubrics/gone.yaml": HYGIENE})
    (directory / "rubrics" / "gone.yaml").unlink()

    rubrics, problems = read(directory)

    assert rubrics == ()
    assert problems == ("pack 'acme': rubrics/gone.yaml, listed under rubrics in mcph-pack.yaml, does not exist",)


def test_a_directory_where_the_file_should_be_is_a_file_that_does_not_exist(write_pack):
    directory = write_pack(rubrics={"rubrics/dir.yaml": HYGIENE})
    (directory / "rubrics" / "dir.yaml").unlink()
    (directory / "rubrics" / "dir.yaml").mkdir()

    assert read(directory)[1] == ("pack 'acme': rubrics/dir.yaml, listed under rubrics in mcph-pack.yaml, does not exist",)


def test_a_file_that_is_not_text_cannot_be_read(write_pack):
    directory = write_pack(rubrics={"r.yaml": HYGIENE})
    (directory / "r.yaml").write_bytes(b"\xff\xfe id: acme.x")

    _, (problem,) = read(directory)

    assert problem == f"cannot read {directory / 'r.yaml'}: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"


def test_invalid_yaml_is_reported_with_the_position(write_pack):
    (problem,) = problems_of(write_pack, "id: [unclosed\n")

    assert problem.startswith("invalid YAML in PACK/r.yaml: ")
    assert "line 2, column 1" in problem


@pytest.mark.parametrize(
    ("text", "described"), [("", "an empty file"), ("- a\n- b\n", "a list"), ("just text\n", "a str")]
)
def test_the_top_level_of_a_rubric_file_must_be_a_mapping(write_pack, text, described):
    (problem,) = problems_of(write_pack, text)

    assert problem == f"invalid rubric file PACK/r.yaml: the top level must be a mapping (with an 'id' and 'criteria'), not {described}"


def test_a_rubric_file_needs_an_id_and_criteria(write_pack):
    (problem,) = problems_of(write_pack, "description: nothing else\n")

    assert problem.splitlines() == ["invalid rubric file PACK/r.yaml:", "  criteria: Field required", "  id: Field required"]


@pytest.mark.parametrize("rubric_id", ["hygiene", "Acme.hygiene", "acme.Hygiene", "acme.session-hygiene", "acme.", ".hygiene", "acme.a.b", "ac me.x", ""])
def test_the_id_of_a_rubric_looks_like_that_of_a_rule(write_pack, rubric_id):
    (problem,) = problems_of(write_pack, f'id: "{rubric_id}"\ncriteria:\n  - {{id: a, question: q}}\n')

    assert problem.splitlines()[1:] == [
        "  id: must look like 'namespace.name': lowercase letters, digits and '_' (and '-' in the namespace)"
    ]


@pytest.mark.parametrize("rubric_id", ["acme.x", "a.b", "acme-tools.session_hygiene", "9lives.2nd"])
def test_the_ids_that_look_like_a_rule_id_are_accepted(write_pack, rubric_id):
    directory = write_pack(rubrics={"r.yaml": f"id: {rubric_id}\ncriteria:\n  - {{id: a, question: q}}\n"})

    (found,), problems = read(directory)

    assert problems == () and found.id == rubric_id


def test_the_keys_of_a_rubric_file_are_those_of_a_rubric_and_no_others(write_pack):
    (problem,) = problems_of(write_pack, "id: acme.x\nrunners: []\ncriteria:\n  - {id: a, question: q}\n")

    assert problem.splitlines()[1:] == ["  runners: Extra inputs are not permitted"]


def test_a_problem_inside_a_criterion_names_where_it_is(write_pack):
    (problem,) = problems_of(write_pack, "id: acme.x\ncriteria:\n  - {id: a, question: q, weight: -1}\n")

    assert problem.splitlines()[1:] == ["  criteria[0].weight: must be a number, 0 or more"]


def test_a_rubric_that_could_never_be_scored_is_a_problem_of_the_file_as_a_whole(write_pack):
    (problem,) = problems_of(write_pack, "id: acme.x\ncriteria:\n  - {id: a, question: q, weight: 0}\n")

    assert problem.splitlines()[1:] == ["  no criterion has a weight above 0, so the rubric could never be scored"]


def test_every_problem_is_reported_and_the_files_after_a_bad_one_are_still_read(write_pack):
    directory = write_pack(
        rubrics={
            "a-gone.yaml": HYGIENE,
            "b-broken.yaml": "id: [",
            "c-good.yaml": TONE,
            "d-no-id.yaml": "criteria:\n  - {id: a, question: q}\n",
            "e-again.yaml": TONE,
        }
    )
    (directory / "a-gone.yaml").unlink()

    rubrics, problems = read(directory)

    assert [rubric.id for rubric in rubrics] == ["acme.tone"]  # what could be read
    assert len(problems) == 4
    assert "a-gone.yaml, listed under rubrics in mcph-pack.yaml, does not exist" in problems[0]
    assert problems[1].startswith("invalid YAML in ")
    assert problems[2].startswith("invalid rubric file ") and "id: Field required" in problems[2]
    assert problems[3] == "pack 'acme': the rubric id 'acme.tone' is defined in c-good.yaml and in e-again.yaml"


def test_the_file_that_comes_first_keeps_an_id_that_two_files_define(write_pack):
    other = TONE.replace("Is the answer polite?", "Is the answer rude?")
    directory = write_pack(rubrics={"first.yaml": TONE, "second.yaml": other})

    (kept,), (problem,) = read(directory)

    assert kept.file == "first.yaml" and kept.rubric.criteria[0].question == "Is the answer polite?"
    assert "defined in first.yaml and in second.yaml" in problem


# --- the rubrics of several packs ---------------------------------------------------------------------------------------------------


def test_the_rubrics_of_the_packs_are_in_the_order_the_packs_were_added(write_pack):
    first = write_pack("one", name="one", rubrics={"r.yaml": TONE.replace("acme.tone", "one.tone")})
    second = write_pack("two", name="two", rubrics={"r.yaml": TONE.replace("acme.tone", "two.tone"), "s.yaml": HYGIENE})

    index = index_of((first, "./one"), (second, "./two"))

    assert [(rubric.id, rubric.pack, rubric.source) for rubric in index.rubrics] == [
        ("one.tone", "one", "./one"),
        ("two.tone", "two", "./two"),
        ("acme.session_hygiene", "two", "./two"),  # the id of a rubric need not start with the name of its pack
    ]


def test_two_packs_with_the_same_name_cannot_be_added(write_pack):
    one = write_pack("one", rubrics={"r.yaml": TONE})
    two = write_pack("two", rubrics={"r.yaml": HYGIENE})
    index = index_of((one, "./one"))
    manifest = load_manifest(two)

    with pytest.raises(PackError) as caught:
        index.add(manifest, "./two", read(two)[0])

    assert str(caught.value) == "two packs are called 'acme': './one' and './two'"
    assert [rubric.id for rubric in index.rubrics] == ["acme.tone"]  # as it was


def test_a_rubric_id_cannot_be_defined_by_two_packs(write_pack):
    one = write_pack("one", name="one", rubrics={"r.yaml": TONE})
    two = write_pack("two", name="two", rubrics={"a.yaml": HYGIENE, "b.yaml": TONE})
    index = index_of((one, "./one"))
    manifest = load_manifest(two)

    with pytest.raises(PackError) as caught:
        index.add(manifest, "./two", read(two)[0])

    assert str(caught.value) == "the rubric 'acme.tone' is defined by two packs: 'one' ('./one') and 'two' ('./two')"
    assert [rubric.id for rubric in index.rubrics] == ["acme.tone"]  # nothing of the second pack was kept, not even its good rubric


def test_an_index_with_no_pack_has_no_rubric():
    assert RubricIndex().rubrics == ()


# --- finding the packs ---------------------------------------------------------------------------------------------------------------


def test_the_packs_are_found_from_the_directory_of_the_config_and_read_in_order(write_pack, tmp_path, monkeypatch):
    base = tmp_path / "project"
    write_pack("one", under=base / "packs", name="one", version="2.0.0", rubrics={"r.yaml": TONE.replace("acme.tone", "one.tone")})
    write_pack("two", under=base / "packs", name="two", rubrics={"r.yaml": HYGIENE})
    monkeypatch.chdir(tmp_path)  # not the directory of the config

    index = load_rubrics(["./packs/one", "./packs/two"], base)

    assert [(rubric.id, rubric.pack, rubric.version, rubric.source) for rubric in index.rubrics] == [
        ("one.tone", "one", "2.0.0", "./packs/one"),
        ("acme.session_hygiene", "two", "1.0.0", "./packs/two"),
    ]


def test_no_pack_has_no_rubric(tmp_path):
    assert load_rubrics([], tmp_path).rubrics == ()


def test_the_first_problem_of_a_pack_stops_the_reading(write_pack, tmp_path):
    write_pack("one", under=tmp_path, rubrics={"a.yaml": "id: [", "b.yaml": "- list\n"})

    with pytest.raises(PackError, match="invalid YAML in .*a.yaml") as caught:
        load_rubrics(["./one"], tmp_path)

    assert "b.yaml" not in str(caught.value)  # the others are for `mcph pack verify`


def test_a_pack_that_is_not_there_or_has_no_manifest_is_an_error(tmp_path):
    with pytest.raises(PackError, match="pack directory not found"):
        load_rubrics(["./nope"], tmp_path)
    (tmp_path / "empty").mkdir()
    with pytest.raises(PackError, match="is not a pack: it has no mcph-pack.yaml"):
        load_rubrics(["./empty"], tmp_path)


def test_two_packs_that_clash_are_an_error(write_pack, tmp_path):
    write_pack("one", under=tmp_path, name="one", rubrics={"r.yaml": TONE})
    write_pack("two", under=tmp_path, name="two", rubrics={"r.yaml": TONE})

    with pytest.raises(PackError, match="the rubric 'acme.tone' is defined by two packs: 'one' .* and 'two'"):
        load_rubrics(["./one", "./two"], tmp_path)


def test_no_code_of_a_pack_is_run_to_read_its_rubrics(write_pack, tmp_path):
    marker = tmp_path / "the-rule-file-was-imported"
    imported = f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n"
    write_pack("one", under=tmp_path, rules={"rules/boom.py": imported + "raise RuntimeError('boom')\n"}, rubrics={"r.yaml": TONE})

    index = load_rubrics(["./one"], tmp_path)

    assert [rubric.id for rubric in index.rubrics] == ["acme.tone"]
    assert not marker.exists()  # the Python of the pack was not imported: it would also have raised


def test_a_pack_that_declares_rules_that_do_not_exist_still_gives_its_rubrics(write_pack, tmp_path):
    directory = write_pack("one", under=tmp_path, rules={"rules/gone.py": "x = 1\n"}, rubrics={"r.yaml": TONE})
    (directory / "rules" / "gone.py").unlink()

    assert [rubric.id for rubric in load_rubrics(["./one"], tmp_path).rubrics] == ["acme.tone"]
