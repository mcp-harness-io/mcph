"""The suite file: what it may say, and what it is made of when it says nothing."""

import re
import textwrap
from pathlib import Path

import pytest

from mcph.eval import DEFAULT_MAX_REPEATS, CheckSettings, EvalError, Suite, load_suite, load_suites


def suite_file(tmp_path, text: str):
    path = tmp_path / "suite.yaml"
    path.write_text(textwrap.dedent(text))
    return path


def loaded(tmp_path, text: str) -> Suite:
    return load_suite(suite_file(tmp_path, text))


def problem_with(tmp_path, text: str) -> str:
    with pytest.raises(EvalError) as caught:
        load_suite(suite_file(tmp_path, text))
    return str(caught.value)


# --- what a suite says when it says nothing -------------------------------------------------------------------------


def test_an_empty_suite_has_the_defaults(tmp_path):
    for text in ("", "# only a comment\n", "{}\n"):
        suite = loaded(tmp_path, text)

        assert suite.tasks == []
        assert suite.checks == CheckSettings()


def test_the_defaults_of_the_session_checks():
    settings = CheckSettings()

    assert (settings.no_tool_errors, settings.allow_tool_errors) == (True, [])
    assert (settings.args_match_schema, settings.no_unknown_tools) == (True, True)
    assert settings.no_repeats == DEFAULT_MAX_REPEATS == 3
    assert (settings.latency_under, settings.response_size_under) == (None, None)
    assert (settings.session_complete, settings.valid_frames) == (True, True)


def test_a_whole_suite_is_read(tmp_path):
    suite = loaded(
        tmp_path,
        """
        checks:
          no_repeats: 5
          latency_under: 2000
          response_size_under: 50000
          allow_tool_errors: [orders.cancel_order]
          args_match_schema: false
        tasks:
          - id: order-status
            expect_tools: [orders.get_order, orders.get_shipment]
            expect_sequence: [orders.get_order, orders.get_shipment]
            forbid_tools: [orders.cancel_order]
            max_tool_calls: 4
            expect_args:
              - tool: orders.get_order
                args: {order_id: 1042}
            answer:
              contains: in transit
              matches: "T-\\\\d+"
            checks:
              latency_under: false
        """,
    )

    assert suite.checks.no_repeats == 5
    assert (suite.checks.latency_under, suite.checks.response_size_under) == (2000, 50000)
    assert suite.checks.allow_tool_errors == ["orders.cancel_order"]
    assert suite.checks.args_match_schema is False
    (task,) = suite.tasks
    assert task.id == "order-status"
    assert task.expect_tools == ["orders.get_order", "orders.get_shipment"]
    assert task.expect_sequence == ["orders.get_order", "orders.get_shipment"]
    assert task.forbid_tools == ["orders.cancel_order"]
    assert task.max_tool_calls == 4
    assert [(e.tool, e.args) for e in task.expect_args] == [("orders.get_order", {"order_id": 1042})]
    assert task.answer is not None and task.answer.contains == ["in transit"]
    assert task.answer.matches == "T-\\d+"
    assert task.checks.latency_under is None


# --- what is wrong with a file -----------------------------------------------------------------------------------------


def test_a_file_that_is_not_there_is_an_error(tmp_path):
    with pytest.raises(EvalError, match="Suite file not found"):
        load_suite(tmp_path / "missing.yaml")


def test_a_path_that_cannot_be_read_is_an_error(tmp_path):
    with pytest.raises(EvalError, match="Cannot read suite file"):
        load_suite(tmp_path)  # a directory


def test_yaml_that_does_not_parse_says_where(tmp_path):
    message = problem_with(tmp_path, "tasks: [unclosed\n")

    assert message.startswith("Invalid YAML in ")
    assert "line" in message and "column" in message


def test_a_yaml_error_says_the_line_and_the_column_counting_from_1(tmp_path):
    assert problem_with(tmp_path, "x: y: z\n").endswith("(line 1, column 5)")
    assert problem_with(tmp_path, "a: 1\nb: [\n").endswith("(line 3, column 1)")


def test_yaml_error_without_a_position_is_still_an_error(tmp_path, monkeypatch):
    import yaml

    from mcph.eval import suite as suite_module

    def boom(_text):
        raise yaml.YAMLError("odd")

    monkeypatch.setattr(suite_module.yaml, "safe_load", boom)

    assert problem_with(tmp_path, "x: 1\n").endswith(": odd")


def test_a_suite_that_is_not_a_mapping_is_an_error(tmp_path):
    message = problem_with(tmp_path, "- just\n- a list\n")

    assert "the top level must be a mapping" in message and "not a list" in message


@pytest.mark.parametrize(
    ("text", "where"),
    [
        ("chekcs: {}\n", "chekcs"),
        ("checks: {no_tool_error: true}\n", "checks.no_tool_error"),
        ("tasks: [{id: a, expect_tool: [x]}]\n", "tasks[0].expect_tool"),
        ("tasks: [{id: a, answer: {contain: x}}]\n", "tasks[0].answer.contain"),
        ("tasks: [{id: a, expect_args: [{tool: x, args: {a: 1}, extra: 1}]}]\n", "tasks[0].expect_args[0].extra"),
        ("tasks: [{id: a, checks: {latency: 1}}]\n", "tasks[0].checks.latency"),
    ],
)
def test_a_key_that_is_not_known_is_an_error_that_says_where(tmp_path, text, where):
    message = problem_with(tmp_path, text)

    assert message.startswith("Invalid suite ")
    assert f"  {where}: Extra inputs are not permitted" in message


def test_every_problem_is_listed_with_its_place(tmp_path):
    message = problem_with(
        tmp_path,
        """
        checks:
          no_repeats: 0
        tasks:
          - id: ""
          - id: ok
            max_tool_calls: -1
            expect_tools: [""]
        """,
    )

    assert "  checks.no_repeats: must be a number of calls (1 or more), true or false" in message
    assert "  tasks[0].id: must start with a letter or digit" in message
    assert "  tasks[1].max_tool_calls: Input should be greater than or equal to 0" in message
    assert "  tasks[1].expect_tools[0]: String should have at least 1 character" in message


def test_a_task_needs_an_id_and_the_ids_are_unique(tmp_path):
    assert "  tasks[0].id: Field required" in problem_with(tmp_path, "tasks: [{max_tool_calls: 1}]\n")
    assert "the task id 'a' is used twice" in problem_with(tmp_path, "tasks: [{id: a}, {id: b}, {id: a}]\n")


@pytest.mark.parametrize("task_id", ["a", "order-status", "orders.v2", "Task_1", "1st"])
def test_task_ids_are_names(tmp_path, task_id):
    assert loaded(tmp_path, f"tasks: [{{id: '{task_id}'}}]\n").tasks[0].id == task_id


@pytest.mark.parametrize("task_id", ["", "-a", ".a", "a b", "a/b", "_a"])
def test_task_ids_that_are_not_names_are_errors(tmp_path, task_id):
    assert "tasks[0].id: must start with a letter or digit" in problem_with(tmp_path, f"tasks: [{{id: '{task_id}'}}]\n")


# --- the limits of the session checks -----------------------------------------------------------------------------------


@pytest.mark.parametrize(("given", "expected"), [("true", 3), ("false", None), ("null", None), ("1", 1), ("7", 7)])
def test_no_repeats_is_a_number_of_calls_or_a_switch(tmp_path, given, expected):
    assert loaded(tmp_path, f"checks: {{no_repeats: {given}}}\n").checks.no_repeats == expected


@pytest.mark.parametrize("given", ["0", "-2", "2.5", "many", "[1]"])
def test_no_repeats_that_is_not_a_number_of_calls_is_an_error(tmp_path, given):
    assert "checks.no_repeats: must be a number of calls" in problem_with(tmp_path, f"checks: {{no_repeats: {given}}}\n")


@pytest.mark.parametrize("key", ["latency_under", "response_size_under"])
@pytest.mark.parametrize(("given", "expected"), [("false", None), ("null", None), ("1500", 1500), ("250", 250)])
def test_a_limit_is_a_number_or_off(tmp_path, key, given, expected):
    assert getattr(loaded(tmp_path, f"checks: {{{key}: {given}}}\n").checks, key) == expected


@pytest.mark.parametrize("key", ["latency_under", "response_size_under"])
@pytest.mark.parametrize("given", ["true", "0", "-5", "slow", "[1]"])
def test_a_limit_that_is_not_a_number_is_an_error(tmp_path, key, given):
    assert f"checks.{key}: must be a number above 0, or false" in problem_with(tmp_path, f"checks: {{{key}: {given}}}\n")


def test_latency_may_have_a_fraction_and_a_size_may_not(tmp_path):
    assert loaded(tmp_path, "checks: {latency_under: 2.5}\n").checks.latency_under == 2.5
    assert "checks.response_size_under" in problem_with(tmp_path, "checks: {response_size_under: 2.5}\n")


@pytest.mark.parametrize(
    ("given", "expected"),
    [("[a.b, 'c*']", ["a.b", "c*"]), ("[]", []), ("0", 0), ("3", 3)],
)
def test_the_errors_that_may_happen_are_tools_or_a_number_of_calls(tmp_path, given, expected):
    assert loaded(tmp_path, f"checks: {{allow_tool_errors: {given}}}\n").checks.allow_tool_errors == expected


@pytest.mark.parametrize("given", ["true", "-1", "[1]", "[a, '']"])
def test_errors_that_may_happen_that_are_not_tools_or_a_number_are_errors(tmp_path, given):
    assert "checks.allow_tool_errors" in problem_with(tmp_path, f"checks: {{allow_tool_errors: {given}}}\n")


@pytest.mark.parametrize("key", ["no_tool_errors", "args_match_schema", "no_unknown_tools", "session_complete", "valid_frames"])
def test_the_checks_that_have_no_limit_are_switched_on_or_off(tmp_path, key):
    assert getattr(loaded(tmp_path, f"checks: {{{key}: false}}\n").checks, key) is False
    assert getattr(loaded(tmp_path, f"checks: {{{key}: true}}\n").checks, key) is True


# --- the answer a task expects ---------------------------------------------------------------------------------------------


def test_what_the_answer_must_contain_is_one_text_or_several(tmp_path):
    one = loaded(tmp_path, "tasks: [{id: a, answer: {contains: shipped}}]\n").tasks[0].answer
    several = loaded(tmp_path, "tasks: [{id: a, answer: {contains: [shipped, T-1]}}]\n").tasks[0].answer

    assert one is not None and one.contains == ["shipped"]
    assert several is not None and several.contains == ["shipped", "T-1"]


def test_an_answer_that_expects_nothing_is_an_error(tmp_path):
    message = problem_with(tmp_path, "tasks: [{id: a, answer: {}}]\n")

    assert "tasks[0].answer: give at least one of equals, contains and matches" in message


def test_an_answer_pattern_that_is_not_a_regular_expression_is_an_error(tmp_path):
    message = problem_with(tmp_path, "tasks: [{id: a, answer: {matches: '('}}]\n")

    assert "tasks[0].answer.matches: is not a regular expression" in message


def test_expected_arguments_need_a_tool_and_some_arguments(tmp_path):
    assert "tasks[0].expect_args[0].args" in problem_with(tmp_path, "tasks: [{id: a, expect_args: [{tool: x, args: {}}]}]\n")
    assert "tasks[0].expect_args[0].tool: Field required" in problem_with(
        tmp_path, "tasks: [{id: a, expect_args: [{args: {a: 1}}]}]\n"
    )


# --- which settings apply to a task ----------------------------------------------------------------------------------------


def test_without_a_task_the_settings_are_the_ones_of_the_suite(tmp_path):
    suite = loaded(tmp_path, "checks: {no_repeats: 9}\ntasks: [{id: a, checks: {no_repeats: 2}}]\n")

    assert suite.settings_for(None) == suite.checks
    assert suite.settings_for(None).no_repeats == 9


def test_a_task_replaces_only_the_settings_it_gives(tmp_path):
    suite = loaded(
        tmp_path,
        """
        checks:
          no_repeats: 9
          latency_under: 500
          allow_tool_errors: [orders.cancel_order]
        tasks:
          - id: a
            checks:
              no_repeats: false
              latency_under: 2000
        """,
    )

    settings = suite.settings_for(suite.tasks[0])

    assert settings.no_repeats is None  # switched off for this task
    assert settings.latency_under == 2000
    assert settings.allow_tool_errors == ["orders.cancel_order"]  # not mentioned: the suite's


def test_a_task_that_gives_no_settings_has_the_ones_of_the_suite(tmp_path):
    suite = loaded(tmp_path, "checks: {no_repeats: 9}\ntasks: [{id: a}]\n")

    assert suite.settings_for(suite.tasks[0]).no_repeats == 9


def test_a_task_can_switch_back_on_what_the_suite_switched_off(tmp_path):
    suite = loaded(tmp_path, "checks: {no_repeats: false}\ntasks: [{id: a, checks: {no_repeats: true}}]\n")

    assert suite.settings_for(suite.tasks[0]).no_repeats == DEFAULT_MAX_REPEATS


# --- which task a trace is held against -----------------------------------------------------------------------------------------


def test_the_task_that_is_named_is_the_one(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: a}, {id: b}]\n")

    assert suite.task_named("b") is suite.tasks[1]


def test_the_only_task_is_the_one_when_none_is_named(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: only}]\n")

    assert suite.task_named(None) is suite.tasks[0]


def test_a_suite_without_tasks_has_none_to_choose(tmp_path):
    assert loaded(tmp_path, "checks: {}\n").task_named(None) is None


def test_a_task_that_the_suite_does_not_have_is_an_error_that_lists_the_ones_it_has(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: a}, {id: b}]\n")

    with pytest.raises(EvalError, match=r"no task 'c' \(known: a, b\)"):
        suite.task_named("c")


def test_a_task_that_is_named_in_a_suite_without_tasks_is_an_error(tmp_path):
    with pytest.raises(EvalError, match=r"no task 'c' \(known: it has none\)"):
        loaded(tmp_path, "checks: {}\n").task_named("c")


def test_several_tasks_and_none_named_is_an_error_that_lists_them(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: a}, {id: b}]\n")

    with pytest.raises(EvalError, match=r"name the one the trace is for with --task \(known: a, b\)"):
        suite.task_named(None)


# --- what is not part of a suite -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["runner", "runners", "target", "matrix"])
def test_how_to_run_is_not_part_of_a_suite_and_the_error_says_where_it_is(tmp_path, key):
    message = problem_with(tmp_path, f"{key}: {{}}\ntasks: []\n")

    assert f"{key}: not part of a suite, which says what to check" in message
    assert "`eval:` section of mcph.yaml" in message and "docs/eval-suites.md" in message


def test_every_key_that_is_misplaced_is_named(tmp_path):
    message = problem_with(tmp_path, "runner: {preset: claude}\ntarget: orders\n")

    assert "runner, target: not part of a suite" in message


def test_a_task_has_a_prompt_that_is_not_empty(tmp_path):
    assert loaded(tmp_path, "tasks: [{id: a, prompt: 'Where is order 1042?'}]\n").tasks[0].prompt == "Where is order 1042?"
    assert loaded(tmp_path, "tasks: [{id: a}]\n").tasks[0].prompt is None
    assert "tasks[0].prompt: String should have at least 1 character" in problem_with(tmp_path, "tasks: [{id: a, prompt: ''}]\n")


def test_the_agent_finishing_is_a_check_that_is_on_unless_it_is_switched_off(tmp_path):
    assert CheckSettings().agent_finished is True
    assert loaded(tmp_path, "checks: {agent_finished: false}\n").checks.agent_finished is False


# --- where the suites are ---------------------------------------------------------------------------------------------------------------------


def make(tmp_path, name: str, text: str = "tasks: [{id: a}]\n") -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def names(found) -> list[str]:
    return [suite.name for suite in found]


def test_a_file_is_a_suite_and_is_named_by_its_path_without_the_suffix(tmp_path):
    make(tmp_path, "evals/orders.yaml", "tasks: [{id: a}, {id: b}]\n")

    (found,) = load_suites(["evals/orders.yaml"], base=tmp_path)

    assert found.name == "evals/orders" and found.path == tmp_path / "evals" / "orders.yaml"
    assert [task.id for task in found.suite.tasks] == ["a", "b"]


def test_a_file_that_is_named_outright_is_read_whatever_its_suffix(tmp_path):
    make(tmp_path, "suite.txt")

    assert names(load_suites(["suite.txt"], base=tmp_path)) == ["suite"]


def test_an_absolute_path_is_taken_as_it_is_and_named_relative_to_the_base_when_it_is_inside_it(tmp_path):
    project = tmp_path / "project"
    inside = make(project, "evals/a.yaml")
    outside = make(tmp_path / "elsewhere", "b.yaml")

    found = load_suites([str(inside), str(outside)], base=project)

    assert names(found) == ["evals/a", str(outside.with_suffix(""))]


def test_a_directory_is_searched_for_suites_below_it_in_the_order_of_their_names(tmp_path):
    make(tmp_path, "evals/b.yaml")
    make(tmp_path, "evals/a/deep.yml")
    make(tmp_path, "evals/a.yaml")
    make(tmp_path, "evals/notes.txt", "not a suite")
    make(tmp_path, "evals/.hidden/x.yaml")
    make(tmp_path, "evals/a/.also/y.yaml")

    assert names(load_suites(["evals"], base=tmp_path)) == ["evals/a", "evals/a/deep", "evals/b"]


def test_a_glob_finds_the_files_that_match_and_only_suites_by_suffix(tmp_path):
    make(tmp_path, "checks/one.yaml")
    make(tmp_path, "checks/two.yml")
    make(tmp_path, "checks/skip.txt", "x")
    make(tmp_path, "checks/deep/three.yaml")

    assert names(load_suites(["checks/*.y*ml"], base=tmp_path)) == ["checks/one", "checks/two"]
    assert names(load_suites(["checks/**/*.yaml"], base=tmp_path)) == ["checks/deep/three", "checks/one"]


def test_a_directory_that_is_named_like_a_suite_is_not_one(tmp_path):
    make(tmp_path, "evals/real.yaml")
    (tmp_path / "evals" / "folder.yaml").mkdir()
    make(tmp_path, "evals/folder.yaml/inside.yaml")

    assert names(load_suites(["evals"], base=tmp_path)) == ["evals/folder.yaml/inside", "evals/real"]


def test_a_glob_may_use_a_question_mark_and_a_set_of_characters(tmp_path):
    for name in ("one", "two", "ten", "tea"):
        make(tmp_path, f"checks/{name}.yaml")

    assert names(load_suites(["checks/t?o.yaml"], base=tmp_path)) == ["checks/two"]
    assert names(load_suites(["checks/t[wy]o.yaml"], base=tmp_path)) == ["checks/two"]  # a set, and nothing else that makes it a glob
    assert names(load_suites(["checks/[ot]*.yaml"], base=tmp_path)) == ["checks/one", "checks/tea", "checks/ten", "checks/two"]


def test_a_glob_finds_only_files_that_are_suites_by_their_suffix_and_no_directories(tmp_path):
    make(tmp_path, "checks/one.yaml")
    make(tmp_path, "checks/notes.txt", "x")
    (tmp_path / "checks" / "folder.yaml").mkdir()

    assert names(load_suites(["checks/*"], base=tmp_path)) == ["checks/one"]
    assert names(load_suites(["checks/*.yaml"], base=tmp_path)) == ["checks/one"]


def test_a_path_that_reaches_the_base_another_way_is_named_relative_to_it_all_the_same(tmp_path):
    real = tmp_path / "real"
    make(real, "evals/a.yaml")
    link = tmp_path / "link"
    link.symlink_to(real)

    assert names(load_suites([str(real / "evals" / "a.yaml")], base=link)) == ["evals/a"]


def test_a_file_that_is_named_twice_is_read_once_in_the_order_it_was_first_named(tmp_path):
    make(tmp_path, "evals/a.yaml")
    make(tmp_path, "evals/b.yaml")

    found = load_suites(["evals/b.yaml", "evals", "evals/a.yaml"], base=tmp_path)

    assert names(found) == ["evals/b", "evals/a"]


def test_a_path_that_is_not_there_is_an_error_that_says_where_it_looked(tmp_path):
    with pytest.raises(EvalError, match=f"Suite file or directory not found: {tmp_path / 'nope.yaml'}"):
        load_suites(["nope.yaml"], base=tmp_path)


@pytest.mark.parametrize("pattern", ["empty", "nothing/*.yaml"])
def test_a_directory_or_a_glob_without_a_suite_in_it_is_an_error(tmp_path, pattern):
    (tmp_path / "empty").mkdir()
    (tmp_path / "nothing").mkdir()

    with pytest.raises(EvalError, match=f"No suite files \\(\\*.yaml\\) in {re.escape(pattern)}"):
        load_suites([pattern], base=tmp_path)


def test_a_file_that_is_not_a_suite_is_an_error_that_names_it(tmp_path):
    make(tmp_path, "evals/ok.yaml")
    bad = make(tmp_path, "evals/bad.yaml", "tasks: 5\n")

    with pytest.raises(EvalError, match=f"Invalid suite {re.escape(str(bad))}"):
        load_suites(["evals"], base=tmp_path)


def test_no_pattern_is_no_suite(tmp_path):
    assert load_suites([], base=tmp_path) == []
