"""The suite file: what it may say, and what it is made of when it says nothing."""

import textwrap

import pytest

from mcph.eval import DEFAULT_MAX_REPEATS, CheckSettings, EvalError, Suite, load_suite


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


# --- how an agent is run -------------------------------------------------------------------------------------------------------------


from mcph.eval import Runner  # noqa: E402


def runner_problem(tmp_path, runner_yaml: str) -> str:
    return problem_with(tmp_path, f"runner:\n{textwrap.indent(textwrap.dedent(runner_yaml), '  ')}\n")


def test_the_claude_preset_has_the_limits_that_keep_a_run_from_getting_out_of_hand(tmp_path):
    runner = loaded(tmp_path, "runner: {preset: claude}\n").runner

    assert runner == Runner(preset="claude")
    assert (runner.timeout, runner.max_turns, runner.max_budget_usd, runner.model) == (120.0, 10, 1.0, None)


def test_the_options_of_the_claude_preset_are_read(tmp_path):
    runner = loaded(tmp_path, "runner: {preset: claude, model: haiku, max_turns: 4, max_budget_usd: 0.25, timeout: 30}\n").runner

    assert (runner.model, runner.max_turns, runner.max_budget_usd, runner.timeout) == ("haiku", 4, 0.25, 30.0)


def test_a_command_is_read_with_its_timeout(tmp_path):
    runner = loaded(tmp_path, "runner: {command: [python, agent.py, '{mcp_config}', '{prompt}'], timeout: 45}\n").runner

    assert runner.command == ["python", "agent.py", "{mcp_config}", "{prompt}"] and runner.timeout == 45.0
    assert runner.preset is None


def test_a_runner_needs_a_preset_or_a_command_and_not_both(tmp_path):
    for yaml_text in ("{}", "{timeout: 5}"):
        assert "give either a `preset` (claude) or a `command`" in runner_problem(tmp_path, f"{yaml_text}\n".replace("{}", "{}"))
    both = runner_problem(tmp_path, "{preset: claude, command: [x, '{mcp_config}']}\n")
    assert "give either a `preset` (claude) or a `command`" in both


def test_a_preset_that_is_not_known_is_an_error(tmp_path):
    assert "runner.preset: Input should be 'claude'" in runner_problem(tmp_path, "{preset: gpt}\n")


def test_a_command_has_to_say_where_the_configuration_goes_or_the_agent_could_not_reach_the_server(tmp_path):
    message = runner_problem(tmp_path, "{command: [python, agent.py, '{prompt}']}\n")

    assert "the `command` never uses {mcp_config}, so the agent could not reach the server" in message


def test_a_command_may_have_the_placeholder_inside_an_argument(tmp_path):
    assert loaded(tmp_path, "runner: {command: [agent, '--config={mcp_config}']}\n").runner.command == ["agent", "--config={mcp_config}"]


@pytest.mark.parametrize("command", ["[]", "['', '{mcp_config}']"])
def test_a_command_starts_with_the_program_to_run(tmp_path, command):
    assert "a `command` starts with the program to run" in runner_problem(tmp_path, f"{{command: {command}}}\n") or "never uses" in runner_problem(
        tmp_path, f"{{command: {command}}}\n"
    )


def test_an_argument_may_be_empty_as_the_value_of_a_flag_may(tmp_path):
    assert loaded(tmp_path, "runner: {command: [agent, --tools, '', '{mcp_config}']}\n").runner.command == ["agent", "--tools", "", "{mcp_config}"]


@pytest.mark.parametrize("option", ["model: haiku", "max_turns: 3", "max_budget_usd: 2"])
def test_the_options_of_the_claude_preset_are_not_for_a_command(tmp_path, option):
    message = runner_problem(tmp_path, f"{{command: [agent, '{{mcp_config}}'], {option}}}\n")

    assert f"{option.split(':')[0]}: only for `preset: claude`, not for a `command`" in message


def test_the_options_that_are_not_for_a_command_are_all_listed(tmp_path):
    message = runner_problem(tmp_path, "{command: [agent, '{mcp_config}'], model: m, max_turns: 3}\n")

    assert "max_turns, model: only for `preset: claude`" in message


@pytest.mark.parametrize(
    "command",
    [
        "[claude, -p, '{prompt}', --mcp-config, '{mcp_config}']",
        "[/usr/local/bin/claude, -p, --mcp-config, '{mcp_config}']",
        "[env, claude, -p, --mcp-config, '{mcp_config}']",
        "[npx, claude, --mcp-config, '{mcp_config}']",
        "[bash, -c, 'claude -p x --mcp-config {mcp_config}']",
        "[claude.exe, --mcp-config, '{mcp_config}']",
    ],
)
def test_a_command_that_runs_claude_without_strict_mcp_config_is_refused_whatever_way_it_starts_it(tmp_path, command):
    message = runner_problem(tmp_path, f"{{command: {command}}}\n")

    assert "runs `claude` without --strict-mcp-config" in message
    assert "would also load the MCP servers that are configured for you" in message
    assert "use `preset: claude`" in message


@pytest.mark.parametrize(
    "command",
    [
        "[claude, -p, --strict-mcp-config, --mcp-config, '{mcp_config}']",
        "[bash, -c, 'claude -p --strict-mcp-config --mcp-config {mcp_config}']",
    ],
)
def test_a_command_that_runs_claude_with_strict_mcp_config_is_accepted(tmp_path, command):
    assert loaded(tmp_path, f"runner: {{command: {command}}}\n").runner is not None


@pytest.mark.parametrize("command", ["[claude-agent, '{mcp_config}']", "[python, claudette.py, '{mcp_config}']", "[my-claude, '{mcp_config}']"])
def test_a_program_that_only_has_claude_in_its_name_is_not_claude(tmp_path, command):
    assert loaded(tmp_path, f"runner: {{command: {command}}}\n").runner is not None


@pytest.mark.parametrize("given", ["0", "-1", "soon"])
def test_the_limits_of_a_run_are_numbers_above_zero(tmp_path, given):
    assert "runner.timeout" in runner_problem(tmp_path, f"{{preset: claude, timeout: {given}}}\n")
    assert "runner.max_budget_usd" in runner_problem(tmp_path, f"{{preset: claude, max_budget_usd: {given}}}\n")


@pytest.mark.parametrize("given", ["0", "-1", "1.5", "many"])
def test_the_turns_of_a_run_are_a_number_of_turns(tmp_path, given):
    assert "runner.max_turns" in runner_problem(tmp_path, f"{{preset: claude, max_turns: {given}}}\n")


def test_a_runner_has_no_other_keys(tmp_path):
    assert "runner.tools: Extra inputs are not permitted" in runner_problem(tmp_path, "{preset: claude, tools: all}\n")


@pytest.mark.parametrize("target", ["orders", "gateway", "my-server_2", "1st"])
def test_the_target_is_the_name_of_a_server_or_the_gateway(tmp_path, target):
    assert loaded(tmp_path, f"target: {target}\n").target == target


@pytest.mark.parametrize("target", ["''", "a b", "a.b", "-a", "a/b"])
def test_a_target_that_is_not_a_name_is_an_error(tmp_path, target):
    assert "target: String should match pattern" in problem_with(tmp_path, f"target: {target}\n") or "target:" in problem_with(tmp_path, f"target: {target}\n")


def test_a_suite_without_a_runner_or_a_target_has_neither(tmp_path):
    suite = loaded(tmp_path, "tasks: [{id: a}]\n")

    assert suite.runner is None and suite.target is None


def test_a_task_has_a_prompt_that_is_not_empty(tmp_path):
    assert loaded(tmp_path, "tasks: [{id: a, prompt: 'Where is order 1042?'}]\n").tasks[0].prompt == "Where is order 1042?"
    assert loaded(tmp_path, "tasks: [{id: a}]\n").tasks[0].prompt is None
    assert "tasks[0].prompt: String should have at least 1 character" in problem_with(tmp_path, "tasks: [{id: a, prompt: ''}]\n")


def test_the_agent_finishing_is_a_check_that_is_on_unless_it_is_switched_off(tmp_path):
    assert CheckSettings().agent_finished is True
    assert loaded(tmp_path, "checks: {agent_finished: false}\n").checks.agent_finished is False
