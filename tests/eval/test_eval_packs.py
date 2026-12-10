"""The rubrics of the packs that a task names: found in the packs under `extends`, and no code of a pack is run."""

import pytest
import yaml
from pack_builders import HYGIENE, TONE, write_pack

from mcph.config import Config, load_config
from mcph.eval import EvalError, ResolvedRubric, Task, rubric_hash
from mcph.eval.packs import pack_eval_checks, pack_rubrics



def config_with(tmp_path, *extends: str) -> Config:
    """``mcph.yaml`` in ``project/`` that extends these packs; relative ones are taken from that directory."""
    path = tmp_path / "project" / "mcph.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(yaml.safe_dump({"servers": [{"name": "orders", "transport": "stdio", "command": "x"}], "extends": list(extends)}))
    return load_config(path)


def pack(tmp_path, name: str = "acme", **files):
    return write_pack(tmp_path / "project" / "packs" / name, name=name, version="1.2.0", **files)


NAMES_ONE = [Task(id="a", rubrics=["acme.session_hygiene"])]


def test_the_rubrics_of_the_packs_under_extends_are_found_by_id_with_the_pack_they_are_of(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE, "tone.yaml": TONE})

    found = pack_rubrics(config_with(tmp_path, "./packs/acme"), NAMES_ONE)

    assert list(found) == ["acme.session_hygiene", "acme.tone"]  # every rubric of the packs: the task picks
    hygiene = found["acme.session_hygiene"]
    assert isinstance(hygiene, ResolvedRubric)
    assert hygiene.rubric.threshold == 0.7 and [c.id for c in hygiene.rubric.criteria] == ["honest_about_failures", "no_pointless_calls"]
    assert hygiene.origin.hash == rubric_hash(hygiene.rubric)
    assert (hygiene.origin.pack, hygiene.origin.pack_version) == ("acme", "1.2.0")


def test_the_rubrics_of_every_pack_are_found(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE})
    pack(tmp_path, "other", rubrics={"tone.yaml": TONE.replace("acme.tone", "other.tone")})

    found = pack_rubrics(config_with(tmp_path, "./packs/acme", "./packs/other"), NAMES_ONE)

    assert {rubric_id: resolved.origin.pack for rubric_id, resolved in found.items()} == {
        "acme.session_hygiene": "acme",
        "other.tone": "other",
    }


def test_any_of_the_tasks_that_names_a_rubric_of_a_pack_is_enough_to_read_the_packs(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE})
    tasks = [Task(id="plain"), Task(id="local", rubrics=["mine"]), *NAMES_ONE]

    assert list(pack_rubrics(config_with(tmp_path, "./packs/acme"), tasks)) == ["acme.session_hygiene"]


def test_the_tasks_may_be_any_iterable(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE})

    assert list(pack_rubrics(config_with(tmp_path, "./packs/acme"), (task for task in NAMES_ONE))) == ["acme.session_hygiene"]


def test_nothing_is_read_when_no_task_names_a_rubric_of_a_pack(tmp_path):
    config = config_with(tmp_path, "./packs/that-is-not-there")  # reading it would be an error
    tasks = [Task(id="plain"), Task(id="local", rubrics=["mine"])]

    assert pack_rubrics(config, tasks) == {}
    assert pack_rubrics(config, []) == {}
    assert pack_rubrics(None, tasks) == {}


def test_without_a_config_there_is_no_pack_to_find_the_rubric_in():
    with pytest.raises(EvalError) as caught:
        pack_rubrics(None, [Task(id="plain"), *NAMES_ONE])

    assert str(caught.value) == (
        "the task 'a' is scored by the rubric 'acme.session_hygiene', which is of a pack, and there is no mcph.yaml "
        "to name packs in: they go under `extends` in it"
    )


def test_a_pack_that_cannot_be_found_is_an_error_that_says_which(tmp_path):
    config = config_with(tmp_path, "./packs/missing")

    with pytest.raises(EvalError, match=r"pack directory not found: .*packs/missing \(from './packs/missing'\)"):
        pack_rubrics(config, NAMES_ONE)


def test_a_rubric_file_with_a_problem_is_an_error_that_says_what_it_is(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": "id: [\n"})

    with pytest.raises(EvalError, match="invalid YAML in .*hygiene.yaml"):
        pack_rubrics(config_with(tmp_path, "./packs/acme"), NAMES_ONE)


def test_a_rubric_that_two_packs_define_is_an_error(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE})
    pack(tmp_path, "other", rubrics={"hygiene.yaml": HYGIENE})

    with pytest.raises(EvalError, match="the rubric 'acme.session_hygiene' is defined by two packs: 'acme' .* and 'other'"):
        pack_rubrics(config_with(tmp_path, "./packs/acme", "./packs/other"), NAMES_ONE)


def test_no_code_of_a_pack_is_run_to_find_its_rubrics(tmp_path):
    marker = tmp_path / "imported"
    code = f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\nraise RuntimeError('boom')\n"
    pack(tmp_path, rules={"rules/boom.py": code}, rubrics={"hygiene.yaml": HYGIENE})

    found = pack_rubrics(config_with(tmp_path, "./packs/acme"), NAMES_ONE)

    assert "acme.session_hygiene" in found
    assert not marker.exists()


def test_a_pack_with_no_rubrics_gives_none(tmp_path):
    pack(tmp_path)

    assert pack_rubrics(config_with(tmp_path, "./packs/acme"), NAMES_ONE) == {}


def test_pack_rubrics_finds_pack_rubrics_needed_by_suite_extending_them(tmp_path):
    pack(tmp_path, rubrics={"hygiene.yaml": HYGIENE})
    from mcph.eval import Suite
    suite = Suite.model_validate({
        "rubrics": {
            "custom_hygiene": {
                "extends": "acme.session_hygiene",
                "threshold": 0.85,
            }
        },
        "tasks": [{"id": "t1", "rubrics": ["custom_hygiene"]}]
    })

    found = pack_rubrics(config_with(tmp_path, "./packs/acme"), suite.tasks, suites=[suite])

    assert "acme.session_hygiene" in found


def test_pack_rubrics_without_config_for_suite_extending_pack_rubric_raises_error():
    from mcph.eval import Suite
    suite = Suite.model_validate({
        "rubrics": {
            "custom_hygiene": {
                "extends": "acme.session_hygiene",
                "threshold": 0.85,
            }
        },
        "tasks": [{"id": "t1", "rubrics": ["custom_hygiene"]}]
    })

    with pytest.raises(EvalError) as caught:
        pack_rubrics(None, suite.tasks, suites=[suite])

    assert "is scored by the rubric 'acme.session_hygiene', which is of a pack, and there is no mcph.yaml" in str(caught.value)


# --- pack eval checks ---------------------------------------------------------------------------------------------------------

SECURITY_CHECK = """
from mcph.eval.checks import CheckResult, eval_check

@eval_check(id="acme.no_secrets", description="No secrets in args.")
def check_secrets(trace):
    return CheckResult(passed=True)
"""


def test_pack_eval_checks_found_by_id(tmp_path):
    pack(tmp_path, checks={"checks/security.py": SECURITY_CHECK})
    task = Task(id="a", checks=["acme.no_secrets"])

    found = pack_eval_checks(config_with(tmp_path, "./packs/acme"), [task])

    assert list(found) == ["acme.no_secrets"]
    assert found["acme.no_secrets"].id == "acme.no_secrets"
    assert found["acme.no_secrets"].description == "No secrets in args."


def test_pack_eval_checks_nothing_needed_when_no_custom_checks(tmp_path):
    config = config_with(tmp_path, "./packs/missing")
    task = Task(id="a", checks=[{"expect_tools": ["get_order"]}])

    assert pack_eval_checks(config, [task]) == {}
    assert pack_eval_checks(None, [task]) == {}


def test_pack_eval_checks_without_config_raises_error():
    task = Task(id="a", checks=["acme.no_secrets"])

    with pytest.raises(EvalError) as caught:
        pack_eval_checks(None, [task])

    assert "the task 'a' asks for the check 'acme.no_secrets', which is of a pack, and there is no mcph.yaml" in str(caught.value)


def test_pack_eval_checks_missing_check_raises_unknown_error(tmp_path):
    pack(tmp_path, checks={"checks/security.py": SECURITY_CHECK})
    task = Task(id="a", checks=["acme.no_secretss"])

    with pytest.raises(EvalError) as caught:
        pack_eval_checks(config_with(tmp_path, "./packs/acme"), [task])

    assert "the task 'a' asks for the check 'acme.no_secretss', which no pack under `extends` provides" in str(caught.value)
    assert "did you mean 'acme.no_secrets'?" in str(caught.value)


