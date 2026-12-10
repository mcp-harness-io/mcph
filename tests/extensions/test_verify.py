import pytest
from pack_builders import HYGIENE, TONE

from mcph.extensions import PackError, ResolvedPack, load_pack, verify_pack
from mcph.rules import Severity


def rule_source(*ids: str) -> str:
    parts = ["from mcph.extensions import doctor_rule\n"]
    for rule_id in ids:
        function = rule_id.replace(".", "_")
        parts.append(
            f'\n@doctor_rule(id="{rule_id}", description="Rule {rule_id}.")\n'
            f"def {function}(context):\n    return []\n"
        )
    return "".join(parts)


def test_a_good_pack_has_no_problems_and_comes_with_its_rules(write_pack):
    directory = write_pack(rules={"rules/a.py": rule_source("acme.a", "acme.b")})

    report = verify_pack(directory)

    assert report.problems == ()
    assert report.pack.manifest.name == "acme"
    assert report.pack.directory == directory
    assert [rule.id for rule in report.pack.rules] == ["acme.a", "acme.b"]


def test_a_pack_without_rule_files_is_valid(write_pack):
    report = verify_pack(write_pack())

    assert report.problems == () and report.pack.rules == ()


def test_a_directory_without_a_manifest_has_one_problem_and_no_pack(tmp_path):
    report = verify_pack(tmp_path)

    assert report.pack is None
    assert report.problems == (f"{tmp_path} is not a pack: it has no mcph-pack.yaml",)


def test_an_invalid_manifest_is_one_problem_that_lists_its_fields(write_pack):
    directory = write_pack(manifest='name: "Bad Name"\nrunners: []\n')

    report = verify_pack(directory)

    assert report.pack is None
    [problem] = report.problems
    assert problem.splitlines()[0] == f"invalid pack manifest {directory / 'mcph-pack.yaml'}:"
    assert "  name: must start with a lowercase letter or digit" in problem
    assert "  version: Field required" in problem
    assert "  runners: Extra inputs are not permitted" in problem


def test_every_problem_is_reported_in_the_order_of_the_manifest(write_pack):
    directory = write_pack(
        rules={
            "rules/missing.py": "",
            "rules/empty.py": "x = 1\n",
            "rules/broken.py": "def broken(:\n",
            "rules/good.py": rule_source("acme.good"),
            "rules/again.py": rule_source("acme.good"),
        }
    )
    (directory / "rules" / "missing.py").unlink()

    report = verify_pack(directory)

    assert len(report.problems) == 4
    assert "does not exist" in report.problems[0]
    assert "defines no rule" in report.problems[1]
    assert "cannot import broken.py: SyntaxError" in report.problems[2]
    assert report.problems[3] == (
        "pack 'acme': the rule id 'acme.good' is defined in rules/good.py and in rules/again.py"
    )
    assert [rule.id for rule in report.pack.rules] == ["acme.good"]  # what could be loaded


def test_loading_stops_at_the_first_problem_but_verifying_goes_on(write_pack, tmp_path):
    marker = tmp_path / "second-file-was-imported"
    second = f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n" + rule_source(
        "acme.second"
    )
    directory = write_pack(rules={"rules/first.py": "raise RuntimeError('boom')\n", "rules/second.py": second})

    with pytest.raises(PackError, match="cannot import first.py"):
        load_pack(ResolvedPack("./acme", directory))
    assert not marker.exists()  # the file after the problem was not imported

    report = verify_pack(directory)
    assert len(report.problems) == 1  # the second file is fine
    assert marker.exists()  # but verifying did run it


def test_the_bundled_core_pack_is_valid(core_pack):
    report = verify_pack(core_pack.directory)

    assert report.problems == ()
    assert [rule.id for rule in report.pack.rules] == [rule.id for rule in core_pack.rules]


# --- the rubric files -------------------------------------------------------------------------------------------------------


def test_a_good_pack_comes_with_its_rubrics_as_well(write_pack):
    directory = write_pack(
        rules={"rules/a.py": rule_source("acme.a")}, rubrics={"rubrics/hygiene.yaml": HYGIENE, "rubrics/tone.yaml": TONE}
    )

    report = verify_pack(directory)

    assert report.problems == ()
    assert [rule.id for rule in report.pack.rules] == ["acme.a"]
    assert [(rubric.id, rubric.file) for rubric in report.rubrics] == [
        ("acme.session_hygiene", "rubrics/hygiene.yaml"),
        ("acme.tone", "rubrics/tone.yaml"),
    ]


def test_a_pack_without_rubric_files_has_no_rubrics(write_pack):
    assert verify_pack(write_pack(rules={"rules/a.py": rule_source("acme.a")})).rubrics == ()


def test_a_pack_that_has_only_rubrics_is_valid(write_pack):
    report = verify_pack(write_pack(rubrics={"r.yaml": HYGIENE}))

    assert report.problems == () and report.pack.rules == () and len(report.rubrics) == 1


def test_the_problems_of_the_rubric_files_come_after_those_of_the_rules_and_all_are_reported(write_pack):
    directory = write_pack(
        rules={"rules/empty.py": "x = 1\n"},
        rubrics={"rubrics/gone.yaml": HYGIENE, "rubrics/broken.yaml": "id: [", "rubrics/good.yaml": TONE},
    )
    (directory / "rubrics" / "gone.yaml").unlink()

    report = verify_pack(directory)

    assert len(report.problems) == 3
    assert "defines no rule" in report.problems[0]
    assert "rubrics/gone.yaml, listed under rubrics in mcph-pack.yaml, does not exist" in report.problems[1]
    assert report.problems[2].startswith("invalid YAML in ")
    assert [rubric.id for rubric in report.rubrics] == ["acme.tone"]  # what could be read


def test_a_manifest_that_is_not_valid_has_no_rubrics_to_report(write_pack):
    report = verify_pack(write_pack(manifest='name: "Bad Name"\nrubrics:\n  - r.yaml\n'))

    assert report.pack is None and report.rubrics == ()


# --- declarative YAML rule files --------------------------------------------------------------------------------------------


def test_verify_pack_with_declarative_yaml_rules(write_pack):
    yaml_rules = """
    rules:
      - id: acme.snake_case
        description: Snake case.
        assert:
          tool_names:
            pattern: "^[a-z0-9_]+$"
      - id: acme.count_budget
        description: Count bounds.
        severity: error
        assert:
          tool_count:
            max: 20
    """
    report = verify_pack(write_pack(rules={"rules/conventions.yaml": yaml_rules}))

    assert report.problems == ()
    assert [rule.id for rule in report.pack.rules] == ["acme.snake_case", "acme.count_budget"]
    assert report.pack.rules[1].severity == Severity.ERROR


def test_verify_pack_reports_declarative_yaml_problems(write_pack):
    directory = write_pack(
        rules={
            "rules/broken_syntax.yaml": "rules: [unclosed",
            "rules/bad_schema.yaml": "rules:\n  - id: bad_id\n    description: test\n    assert: {tool_count: {max: 5}}\n",
            "rules/empty_rules.yaml": "rules: []\n",
        }
    )

    report = verify_pack(directory)

    assert len(report.problems) == 3
    assert report.problems[0].startswith("invalid YAML in ")
    assert "rule id 'bad_id' must look like" in report.problems[1]
    assert "pack 'acme': rules/empty_rules.yaml defines no rule" == report.problems[2]


# --- eval check files -------------------------------------------------------------------------------------------------------


def test_verify_pack_with_eval_checks(write_pack):
    check_source = '''
    from mcph.eval.checks import CheckResult, eval_check

    @eval_check(id="acme.no_unredacted_keys", description="No unredacted keys.")
    def check_keys(trace):
        return CheckResult(passed=True)
    '''
    report = verify_pack(write_pack(checks={"checks/security.py": check_source}))

    assert report.problems == ()
    assert [c.id for c in report.pack.checks] == ["acme.no_unredacted_keys"]
    assert report.pack.checks[0].description == "No unredacted keys."


