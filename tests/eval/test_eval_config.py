"""The ``eval`` section of ``mcph.yaml``: what a suite may say, and the cells that its matrix makes."""

import textwrap

import pytest

from mcph.config import ConfigError, load_config
from mcph.eval import EvalError, Runner
from mcph.eval.cell import Cell
from mcph.eval.config import SuiteConfig

SERVERS = "servers:\n  - {name: orders, transport: stdio, command: x}\n  - {name: billing, transport: stdio, command: x}\n"
COMMAND = {"command": ["agent", "--model", "{model}", "{mcp_config}"]}
PLAIN = {"command": ["agent", "{mcp_config}"]}


def config_file(tmp_path, suite_text: str, servers: str = SERVERS):
    """``mcph.yaml`` with one suite, called s, whose file is s.yaml: ``suite_text`` is the rest of its entry."""
    path = tmp_path / "mcph.yaml"
    path.write_text(servers + "eval:\n  suites:\n    - name: s\n      path: s.yaml\n" + textwrap.indent(textwrap.dedent(suite_text), "      "))
    return path


def loaded(tmp_path, suite_text: str, **kwargs):
    return load_config(config_file(tmp_path, suite_text, **kwargs))


def problem_with(tmp_path, suite_text: str, **kwargs) -> str:
    with pytest.raises(ConfigError) as caught:
        load_config(config_file(tmp_path, suite_text, **kwargs))
    return str(caught.value)


def section(**fields) -> SuiteConfig:
    """The suite called s, with these settings."""
    return SuiteConfig.model_validate({"name": "s", "path": "s.yaml", **fields})


def ids(cells: list[Cell]) -> list[str]:
    return [cell.id for cell in cells]


SERVER_NAMES = ["orders", "billing"]


# --- what a file says -------------------------------------------------------------------------------------------------------------------


def test_a_file_without_an_eval_section_has_no_suites(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS)

    assert load_config(path).eval.suites == []


@pytest.mark.parametrize("section", ["eval: {}\n", "eval: {suites: []}\n"])
def test_an_eval_section_without_suites_has_none(tmp_path, section):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + section)

    assert load_config(path).eval.suites == []


def test_the_suites_are_the_list_under_suites_of_the_eval_object(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - {name: a, path: a.yaml}\n    - {name: b, path: b.yaml}\n")

    assert [suite.name for suite in load_config(path).eval.suites] == ["a", "b"]


def test_a_key_of_the_eval_object_that_is_not_known_is_an_error_that_says_where(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites: []\n  defaults: {}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "  eval.defaults: Extra inputs are not permitted" in str(caught.value)


def test_the_list_of_suites_is_not_a_key_of_the_file_any_more(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "evals:\n  - {name: a, path: a.yaml}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "  evals: Extra inputs are not permitted" in str(caught.value)


@pytest.mark.parametrize(
    ("section", "where"),
    [("eval: [a]\n", "eval"), ("eval: {suites: a}\n", "eval.suites"), ("eval: {suites: {name: a, path: a.yaml}}\n", "eval.suites")],
)
def test_the_eval_object_holds_a_list_of_suites_and_the_error_says_where(tmp_path, section, where):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + section)
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert f"  {where}: Input should be a valid " in str(caught.value)


def test_a_whole_suite_is_read(tmp_path):
    config = loaded(
        tmp_path,
        """
        target: orders
        runners:
          sonnet: {preset: claude, model: sonnet}
          my-agent: {command: [agent, "{mcp_config}"], timeout: 30}
        runner: sonnet
        matrix:
          runner: [sonnet, my-agent]
          model: [a, b]
          target: [orders, gateway]
          exclude: [{runner: my-agent, target: gateway}]
          include: [{runner: my-agent, target: billing}]
        """,
    )

    (suite,) = config.eval.suites
    assert (suite.name, suite.path, suite.target, suite.runner) == ("s", "s.yaml", "orders", "sonnet")
    assert suite.runners["sonnet"] == Runner(preset="claude", model="sonnet")
    assert suite.runners["my-agent"].timeout == 30.0
    matrix = suite.matrix
    assert (matrix.runner, matrix.model, matrix.target) == (["sonnet", "my-agent"], ["a", "b"], ["orders", "gateway"])
    assert (matrix.exclude[0].runner, matrix.exclude[0].target, matrix.exclude[0].model) == ("my-agent", "gateway", None)
    assert matrix.include[0].target == "billing"


def test_a_suite_needs_only_a_name_and_a_path(tmp_path):
    (suite,) = loaded(tmp_path, "").eval.suites

    assert (suite.name, suite.path) == ("s", "s.yaml")
    assert (suite.target, suite.runners, suite.runner, suite.matrix) == (None, {}, None, None)


def test_every_suite_has_its_own_target_runners_and_matrix(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + """eval:
  suites:
    - name: order-tracking
      path: suites/order-tracking.yaml
      target: orders
      runners: {sonnet: {preset: claude, model: sonnet}}
    - name: invoicing
      path: suites/invoicing.yaml
      target: billing
      runners: {sonnet: {preset: claude, model: haiku}, agent: {command: [agent, "{mcp_config}"]}}
      matrix: {runner: [sonnet, agent]}
"""
    )

    tracking, invoicing = load_config(path).eval.suites

    assert (tracking.target, invoicing.target) == ("orders", "billing")
    assert tracking.runners["sonnet"].model == "sonnet" and invoicing.runners["sonnet"].model == "haiku"
    assert tracking.matrix is None and invoicing.matrix.runner == ["sonnet", "agent"]


def test_a_task_is_run_once_and_has_to_pass_every_time_unless_the_suite_says_otherwise(tmp_path):
    (suite,) = loaded(tmp_path, "").eval.suites

    assert (suite.repeat, suite.pass_rate) == (1, 1.0)


def test_a_suite_may_repeat_its_tasks_and_ask_for_less_than_every_run_to_pass(tmp_path):
    (suite,) = loaded(tmp_path, "repeat: 5\npass_rate: 0.8\n").eval.suites

    assert (suite.repeat, suite.pass_rate) == (5, 0.8)


@pytest.mark.parametrize("given", ["0", "-1", "1.5", "many", "[]"])
def test_the_number_of_repeats_is_a_whole_number_from_1(tmp_path, given):
    assert "eval.suites[0].repeat" in problem_with(tmp_path, f"repeat: {given}\n")


@pytest.mark.parametrize("given", ["0", "-0.5", "1.1", "2", "most"])
def test_the_pass_rate_is_a_number_above_0_and_at_most_1(tmp_path, given):
    assert "eval.suites[0].pass_rate" in problem_with(tmp_path, f"pass_rate: {given}\n")


@pytest.mark.parametrize("given", ["1", "0.5", "0.01", "1.0"])
def test_a_pass_rate_in_that_range_is_read(tmp_path, given):
    assert loaded(tmp_path, f"pass_rate: {given}\n").eval.suites[0].pass_rate == float(given)


def test_a_suite_has_to_have_a_name_and_a_path(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - target: orders\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "eval.suites[0].name: Field required" in str(caught.value)
    assert "eval.suites[0].path: Field required" in str(caught.value)


@pytest.mark.parametrize("name", ["a b", "a.b", "-a", "a/b", "_a", ""])
def test_the_name_of_a_suite_is_a_name(tmp_path, name):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + f"eval:\n  suites:\n    - name: '{name}'\n      path: s.yaml\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "eval.suites[0].name: the name must start with a letter or digit and have only letters, digits, '_' and '-'" in str(caught.value)


def test_a_name_that_is_a_name_is_a_suite(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - {name: order-tracking_2, path: a.yaml}\n    - {name: 1st, path: b.yaml}\n")

    assert [suite.name for suite in load_config(path).eval.suites] == ["order-tracking_2", "1st"]


def test_two_suites_cannot_have_the_same_name(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - {name: a, path: a.yaml}\n    - {name: b, path: b.yaml}\n    - {name: a, path: c.yaml}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "eval.suites: duplicate suite name 'a'" in str(caught.value)


def test_two_suites_may_have_the_same_file(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - {name: direct, path: s.yaml, target: orders}\n    - {name: behind-gateway, path: s.yaml, target: gateway}\n")

    assert [suite.path for suite in load_config(path).eval.suites] == ["s.yaml", "s.yaml"]


def test_the_path_of_a_suite_is_not_empty_nor_blank(tmp_path):
    path = tmp_path / "mcph.yaml"
    for value in ("''", "' '"):
        path.write_text(SERVERS + f"eval:\n  suites:\n    - {{name: a, path: {value}}}\n")
        with pytest.raises(ConfigError) as caught:
            load_config(path)

        assert "eval.suites[0].path: the path of the suite file must not be empty" in str(caught.value)


def test_a_key_that_is_not_known_is_an_error_that_says_where(tmp_path):
    assert "eval.suites[0].model: Extra inputs are not permitted" in problem_with(tmp_path, "model: x\n")
    assert "eval.suites[0].suites: Extra inputs are not permitted" in problem_with(tmp_path, "suites: x\n")
    assert "eval.suites[0].matrix.models: Extra inputs are not permitted" in problem_with(tmp_path, "matrix: {models: [a]}\n")
    assert "eval.suites[0].runners.a.tools: Extra inputs are not permitted" in problem_with(tmp_path, "runners: {a: {preset: claude, tools: all}}\n")


def test_a_runner_that_is_wrong_is_an_error_with_its_name_in_the_place(tmp_path):
    message = problem_with(tmp_path, "runners:\n  agent: {command: [x, '{prompt}']}\n")

    assert "eval.suites[0].runners.agent: the `command` never uses {mcp_config}" in message


@pytest.mark.parametrize("name", ["a b", "a.b", "-a", "a/b"])
def test_the_name_of_a_runner_is_a_name(tmp_path, name):
    message = problem_with(tmp_path, f"runners: {{'{name}': {{preset: claude}}}}\n")

    assert f"the runner name '{name}' must start with a letter or digit and have only letters, digits, '_' and '-'" in message


@pytest.mark.parametrize("name", ["a", "claude-haiku", "my_agent_2", "1st"])
def test_a_name_that_is_a_name_is_a_runner(tmp_path, name):
    assert name in loaded(tmp_path, f"runners: {{{name}: {{preset: claude}}}}\n").eval.suites[0].runners


def test_the_default_runner_has_to_be_a_runner(tmp_path):
    message = problem_with(tmp_path, "runners: {a: {preset: claude}}\nrunner: b\n")

    assert "eval.suites[0]: runner: 'b' is not a runner of this suite (known: a)" in message


def test_a_runner_with_no_runners_says_that_none_are_defined(tmp_path):
    assert "eval.suites[0]: runner: 'a' is not a runner of this suite (known: none are defined)" in problem_with(tmp_path, "runner: a\n")


def test_every_runner_the_matrix_names_has_to_be_a_runner(tmp_path):
    base = "runners: {a: {preset: claude}}\n"

    assert "matrix.runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {runner: [a, b]}\n")
    assert "matrix.exclude[1].runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {exclude: [{runner: a}, {runner: b}]}\n")
    assert "matrix.include[0].runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {include: [{runner: b}]}\n")


def test_an_entry_of_exclude_or_include_that_names_nothing_is_an_error(tmp_path):
    base = "runners: {a: {preset: claude}}\n"

    assert "give at least one of runner, model and target" in problem_with(tmp_path, base + "matrix: {exclude: [{}]}\n")
    assert "give at least one of runner, model and target" in problem_with(tmp_path, base + "matrix: {include: [{}]}\n")


def test_a_value_that_an_axis_has_twice_is_an_error(tmp_path):
    base = "runners: {a: {preset: claude}}\n"

    assert "'a' is listed twice" in problem_with(tmp_path, base + "matrix: {runner: [a, a]}\n")
    assert "'x' is listed twice" in problem_with(tmp_path, base + "matrix: {model: [x, y, x]}\n")
    assert "'orders' is listed twice" in problem_with(tmp_path, base + "matrix: {target: [orders, orders]}\n")


def test_a_model_is_not_empty_in_a_matrix(tmp_path):
    base = "runners: {a: {preset: claude}}\n"

    assert "String should have at least 1 character" in problem_with(tmp_path, "matrix: {model: ['']}\n")
    assert "String should have at least 1 character" in problem_with(tmp_path, base + "matrix: {exclude: [{model: ''}]}\n")
    assert "String should have at least 1 character" in problem_with(tmp_path, base + "matrix: {include: [{model: ''}]}\n")


@pytest.mark.parametrize("target", ["a b", "a.b", "-a"])
def test_a_target_is_a_name(tmp_path, target):
    assert "String should match pattern" in problem_with(tmp_path, f"target: '{target}'\n")


def test_a_target_has_to_be_a_server_of_the_file_or_the_gateway(tmp_path):
    for text in ("target: shipping\n", "matrix: {target: [orders, shipping]}\n", "matrix: {exclude: [{target: shipping}]}\n", "matrix: {include: [{target: shipping}]}\n"):
        assert (
            "eval.suites: the target 'shipping' of the suite 's' is not a server of this file "
            "(known: orders, billing, and gateway for all of them)"
        ) in problem_with(tmp_path, text)


def test_the_targets_of_every_suite_are_checked_not_only_those_of_the_first(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n  suites:\n    - {name: a, path: a.yaml, target: orders}\n    - {name: b, path: b.yaml, target: shipping}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert "eval.suites: the target 'shipping' of the suite 'b' is not a server of this file" in str(caught.value)


def test_the_gateway_is_a_target_whatever_the_servers_are_called(tmp_path):
    (suite,) = loaded(tmp_path, "target: gateway\nmatrix: {target: [gateway, orders]}\n").eval.suites

    assert suite.target == "gateway" and suite.matrix.target == ["gateway", "orders"]


def test_the_targets_that_a_suite_names_are_all_listed():
    suite = section(
        target="a",
        runners={"r": PLAIN},
        matrix={"target": ["b", "c"], "exclude": [{"target": "d"}, {"runner": "r"}], "include": [{"target": "e"}]},
    )

    assert suite.target_names() == ["a", "b", "c", "d", "e"]
    assert section().target_names() == []


# --- the runner that is used when nothing says ------------------------------------------------------------------------------------------


def test_the_only_runner_is_the_default():
    assert section(runners={"a": PLAIN}).default_runner() == "a"


def test_the_runner_that_is_named_is_the_default_even_when_there_are_several():
    assert section(runners={"a": PLAIN, "b": PLAIN}, runner="b").default_runner() == "b"


def test_without_runners_there_is_no_default_and_the_error_says_how_to_add_one():
    with pytest.raises(EvalError, match="the suite 's' has no runner to run an agent with: add `agents:` or `runners:` to it in mcph.yaml.*preset: claude"):
        section().default_runner()


def test_several_runners_and_none_named_is_no_default_and_the_error_says_what_to_do():
    with pytest.raises(EvalError, match="the suite 's' has several runners and none is the default: name one in `runner:`, choose with --runner, or define a `matrix`"):
        section(runners={"a": PLAIN, "b": PLAIN}).default_runner()


# --- the cells --------------------------------------------------------------------------------------------------------------------------


def test_without_a_matrix_there_is_one_cell_with_the_default_runner_and_target():
    (cell,) = section(runners={"a": PLAIN}).plan_cells(["orders"])

    assert (cell.suite, cell.id, cell.runner, cell.target, cell.model) == ("s", "a/orders", "a", "orders", None)
    assert cell.settings == Runner.model_validate(PLAIN)


def test_the_only_server_is_the_default_target_and_with_several_it_is_the_gateway():
    one = section(runners={"a": PLAIN}).plan_cells(["orders"])
    several = section(runners={"a": PLAIN}).plan_cells(SERVER_NAMES)

    assert ids(one) == ["a/orders"] and ids(several) == ["a/gateway"]


def test_the_target_of_the_section_is_the_default_target():
    assert ids(section(runners={"a": PLAIN}, target="billing").plan_cells(SERVER_NAMES)) == ["a/billing"]


def test_every_combination_of_the_axes_is_a_cell_in_the_order_runner_model_target():
    config = section(
        runners={"a": COMMAND, "b": COMMAND},
        matrix={"runner": ["a", "b"], "model": ["x", "y"], "target": ["orders", "billing"]},
    )

    cells = config.plan_cells(SERVER_NAMES)

    assert ids(cells) == [
        "a/x/orders", "a/x/billing", "a/y/orders", "a/y/billing",
        "b/x/orders", "b/x/billing", "b/y/orders", "b/y/billing",
    ]
    assert [cell.model for cell in cells[:4]] == ["x", "x", "y", "y"]


def test_an_axis_that_the_matrix_does_not_have_is_the_default():
    config = section(runners={"a": PLAIN, "b": PLAIN}, runner="a", target="billing", matrix={"runner": ["a", "b"]})

    assert ids(config.plan_cells(SERVER_NAMES)) == ["a/billing", "b/billing"]


def test_the_command_line_replaces_the_axes_it_names_and_not_the_others():
    config = section(runners={"a": COMMAND, "b": COMMAND}, matrix={"runner": ["a", "b"], "target": ["orders", "billing"]})

    cells = config.plan_cells(SERVER_NAMES, runners=["b"], models=["x", "y"], targets=["billing"])

    assert ids(cells) == ["b/x/billing", "b/y/billing"]
    assert ids(config.plan_cells(SERVER_NAMES, runners=["b"])) == ["b/orders", "b/billing"]
    assert ids(config.plan_cells(SERVER_NAMES, targets=["gateway"])) == ["a/gateway", "b/gateway"]


def test_the_command_line_makes_a_matrix_when_the_file_has_none():
    config = section(runners={"a": PLAIN, "b": PLAIN})

    assert ids(config.plan_cells(["orders"], runners=["a", "b"])) == ["a/orders", "b/orders"]


def test_a_runner_that_is_chosen_has_to_exist():
    with pytest.raises(EvalError, match=r"'ghost' is not a runner of the suite 's' \(known: a, b\)"):
        section(runners={"a": PLAIN, "b": PLAIN}).plan_cells(["orders"], runners=["a", "ghost"])


def test_no_runners_at_all_is_said_so_when_one_is_chosen():
    with pytest.raises(EvalError, match=r"'a' is not a runner of the suite 's' \(known: none are defined\)"):
        section().plan_cells(["orders"], runners=["a"])


def test_a_target_that_is_chosen_has_to_be_a_server_or_the_gateway():
    config = section(runners={"a": PLAIN})

    assert ids(config.plan_cells(SERVER_NAMES, targets=["gateway"])) == ["a/gateway"]
    with pytest.raises(EvalError, match=r"the target 'shipping' is not a server of mcph.yaml \(known: orders, billing, and gateway for all of them\)"):
        config.plan_cells(SERVER_NAMES, targets=["shipping"])


def test_what_exclude_names_is_left_out_and_an_entry_matches_when_everything_it_names_is_so():
    config = section(
        runners={"a": PLAIN, "b": PLAIN},
        matrix={"runner": ["a", "b"], "target": ["orders", "gateway"], "exclude": [{"runner": "b", "target": "gateway"}]},
    )

    assert ids(config.plan_cells(SERVER_NAMES)) == ["a/orders", "a/gateway", "b/orders"]
    assert ids(section(runners={"a": PLAIN, "b": PLAIN}, matrix={"runner": ["a", "b"], "exclude": [{"runner": "b"}]}).plan_cells(["orders"])) == ["a/orders"]


def test_exclude_can_name_a_model_and_it_is_the_model_that_the_cell_has():
    config = section(runners={"a": COMMAND}, matrix={"model": ["x", "y"], "exclude": [{"model": "y"}]})

    assert ids(config.plan_cells(["orders"])) == ["a/x/orders"]


def test_what_an_include_entry_does_not_name_is_the_default_and_not_what_the_axis_starts_with():
    config = section(
        runners={"a": PLAIN, "b": PLAIN},
        runner="a",
        target="orders",
        matrix={"runner": ["b", "a"], "target": ["billing"], "include": [{"runner": "b"}, {"target": "gateway"}]},
    )

    cells = config.plan_cells(SERVER_NAMES)

    # the grid is b/billing and a/billing; the entries add the runner b with the default target, and the default runner with the gateway
    assert ids(cells) == ["b/billing", "a/billing", "b/orders", "a/gateway"]


def test_include_adds_cells_after_the_combinations_and_what_it_does_not_name_is_the_default():
    config = section(
        runners={"a": PLAIN, "b": COMMAND},
        runner="a",
        matrix={"runner": ["a"], "include": [{"runner": "b", "model": "x"}, {"target": "billing"}]},
    )

    assert ids(config.plan_cells(SERVER_NAMES)) == ["a/gateway", "b/x/gateway", "a/billing"]


def test_a_cell_is_made_once_whether_the_grid_or_include_or_a_model_that_does_not_apply_makes_it():
    config = section(
        runners={"a": PLAIN},
        matrix={"runner": ["a"], "model": ["x", "y"], "include": [{"runner": "a", "target": "orders"}]},
    )

    assert ids(config.plan_cells(["orders"])) == ["a/orders"]  # the model is not for a runner that cannot take one


def test_what_exclude_leaves_out_is_not_brought_back_by_the_same_cell_twice_but_include_may_add_it():
    config = section(
        runners={"a": PLAIN},
        matrix={"target": ["orders", "billing"], "exclude": [{"target": "billing"}], "include": [{"target": "billing"}]},
    )

    assert ids(config.plan_cells(SERVER_NAMES)) == ["a/orders", "a/billing"]


def test_a_matrix_that_leaves_no_cell_is_an_error():
    config = section(runners={"a": PLAIN}, matrix={"exclude": [{"runner": "a"}]})

    with pytest.raises(EvalError, match="the matrix of the suite 's' leaves no cell to run: `exclude` takes out every combination"):
        config.plan_cells(["orders"])


def test_the_model_of_a_runner_is_the_model_of_its_cell_and_is_not_in_the_id():
    config = section(runners={"c": {"preset": "claude", "model": "haiku"}})

    (cell,) = config.plan_cells(["orders"])

    assert (cell.id, cell.model) == ("c/orders", "haiku")


def test_a_model_of_the_matrix_replaces_the_model_of_the_runner_and_is_in_the_id():
    config = section(runners={"c": {"preset": "claude", "model": "haiku"}}, matrix={"model": ["haiku", "opus"]})

    cells = config.plan_cells(["orders"])

    assert ids(cells) == ["c/orders", "c/opus/orders"]  # the model that the runner has is not told twice
    assert [cell.model for cell in cells] == ["haiku", "opus"]


def test_a_runner_that_cannot_take_a_model_is_run_once_whatever_the_models_are():
    config = section(
        runners={"c": {"preset": "claude"}, "plain": PLAIN},
        matrix={"runner": ["c", "plain"], "model": ["x", "y"]},
    )

    cells = config.plan_cells(["orders"])

    assert ids(cells) == ["c/x/orders", "c/y/orders", "plain/orders"]
    assert cells[2].model is None


def test_the_id_of_a_cell_is_part_of_a_file_name_with_what_is_not_safe_replaced():
    config = section(runners={"c": {"preset": "claude"}}, matrix={"model": ["claude-haiku-4-5@2025", "a/b c"]})

    cells = config.plan_cells(["orders"])

    assert [cell.slug for cell in cells] == ["c_claude-haiku-4-5_2025_orders", "c_a_b_c_orders"]


def test_a_dot_is_safe_in_a_file_name_and_a_run_of_what_is_not_is_replaced_by_one_underscore():
    config = section(runners={"c": {"preset": "claude"}}, matrix={"model": ["v1.5", "a // @b"]})

    assert [cell.slug for cell in config.plan_cells(["orders"])] == ["c_v1.5_orders", "c_a_b_orders"]


def test_cells_are_equal_when_what_they_are_is_equal_whatever_the_settings_and_can_be_keys():
    one = section(runners={"a": PLAIN}).plan_cells(["orders"])[0]
    two = section(runners={"a": {**PLAIN, "timeout": 5}}).plan_cells(["orders"])[0]

    assert one == two and {one: 1}[two] == 1
    assert "settings" not in repr(one)


def test_the_cells_of_two_suites_are_not_the_same_even_when_their_runners_have_the_same_name():
    tracking = SuiteConfig.model_validate({"name": "order-tracking", "path": "a.yaml", "runners": {"sonnet": {"preset": "claude", "model": "sonnet"}}})
    invoicing = SuiteConfig.model_validate({"name": "invoicing", "path": "b.yaml", "runners": {"sonnet": {"preset": "claude", "model": "haiku"}}})

    (one,) = tracking.plan_cells(["orders"])
    (other,) = invoicing.plan_cells(["orders"])

    assert (one.suite, other.suite) == ("order-tracking", "invoicing") and one.id == other.id == "sonnet/orders"
    assert one != other and (one.model, other.model) == ("sonnet", "haiku")
    assert len({one, other}) == 2


def test_a_cell_that_is_to_be_run_has_its_runner_and_one_that_was_read_from_a_report_has_none():
    (planned,) = section(runners={"a": PLAIN}).plan_cells(SERVER_NAMES)
    read = Cell("s", "a", "orders", None, "a/orders")

    assert planned.runner_settings is planned.settings and planned.settings.command == PLAIN["command"]
    assert read.settings is None and read.slug == "a_orders"
    with pytest.raises(ValueError, match=r"the cell a/orders was read from a report, which does not say how to run it"):
        read.runner_settings


# --- the judges: how the rubrics of the tasks are judged ---------------------------------------------------------------------------------


def with_judges(tmp_path, eval_text: str):
    """``mcph.yaml`` whose ``eval`` section is ``eval_text`` (its lines, indented as under ``eval:``)."""
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS + "eval:\n" + textwrap.indent(textwrap.dedent(eval_text), "  "))
    return path


def problem_with_judges(tmp_path, eval_text: str) -> str:
    with pytest.raises(ConfigError) as caught:
        load_config(with_judges(tmp_path, eval_text))
    return str(caught.value)


def test_a_file_without_judges_has_none_and_no_default(tmp_path):
    config = load_config(config_file(tmp_path, ""))

    assert config.eval.judges == {} and config.eval.judge is None


def test_judges_are_named_and_one_is_the_default(tmp_path):
    config = load_config(
        with_judges(
            tmp_path,
            """
            judges:
              sonnet: {preset: claude, model: sonnet}
              gpt: {preset: codex}
              mine:
                command: [my-judge, --model, "{model}"]
                model: small
                samples: 3
                timeout: 30
                concurrency: 2
                max_result_chars: 500
            judge: sonnet
            """,
        )
    )

    judges = config.eval.judges
    assert list(judges) == ["sonnet", "gpt", "mine"] and config.eval.judge == "sonnet"
    assert (judges["sonnet"].preset, judges["sonnet"].model) == ("claude", "sonnet")
    assert judges["gpt"].preset == "codex"
    mine = judges["mine"]
    assert (mine.command, mine.model, mine.samples, mine.timeout, mine.concurrency, mine.max_result_chars) == (
        ["my-judge", "--model", "{model}"],
        "small",
        3,
        30.0,
        2,
        500,
    )


def test_a_suite_may_name_its_own_judge(tmp_path):
    config = load_config(
        with_judges(
            tmp_path,
            """
            judges: {sonnet: {preset: claude}, gpt: {preset: codex}}
            judge: sonnet
            suites:
              - {name: a, path: a.yaml}
              - {name: b, path: b.yaml, judge: gpt}
            """,
        )
    )

    assert [suite.judge for suite in config.eval.suites] == [None, "gpt"]


def test_a_judge_that_is_neither_a_preset_nor_a_command_is_an_error_that_says_where(tmp_path):
    message = problem_with_judges(tmp_path, "judges: {sonnet: {model: sonnet}}\n")

    assert "eval.judges.sonnet" in message and "give either a `preset` (claude or codex) or a `command`" in message


def test_a_key_that_a_judge_does_not_have_is_an_error(tmp_path):
    assert "eval.judges.sonnet.temperature" in problem_with_judges(tmp_path, "judges: {sonnet: {preset: claude, temperature: 0}}\n")


@pytest.mark.parametrize("name", ["my judge", "-x", "a/b", "a:b", ""])
def test_the_name_of_a_judge_is_a_name(tmp_path, name):
    message = problem_with_judges(tmp_path, f"judges: {{{name!r}: {{preset: claude}}}}\n")

    assert f"the judge name {name!r} " in message


def test_the_default_judge_has_to_be_one_of_the_judges_and_the_error_lists_them(tmp_path):
    message = problem_with_judges(tmp_path, "judges: {sonnet: {preset: claude}, gpt: {preset: codex}}\njudge: gemini\n")

    assert "judge: 'gemini' is not one of the `judges` (known: sonnet, gpt)" in message


def test_a_default_judge_when_there_are_no_judges_says_where_to_add_them(tmp_path):
    message = problem_with_judges(tmp_path, "judge: sonnet\n")

    assert "judge: 'sonnet' is not one of the `judges` (there are none: add them under `agents:` or `eval.judges:` in mcph.yaml)" in message


def test_the_judge_of_a_suite_has_to_be_one_of_the_judges_and_the_error_names_the_suite(tmp_path):
    message = problem_with_judges(
        tmp_path, "judges: {sonnet: {preset: claude}}\nsuites:\n  - {name: orders, path: o.yaml, judge: gemini}\n"
    )

    assert "the suite 'orders': judge: 'gemini' is not one of the `judges` (known: sonnet)" in message


def test_the_judge_of_a_suite_that_has_no_judges_to_choose_from_says_where_to_add_them(tmp_path):
    message = problem_with_judges(tmp_path, "suites:\n  - {name: orders, path: o.yaml, judge: sonnet}\n")

    assert "the suite 'orders': judge: 'sonnet' is not one of the `judges` (there are none: add them under `agents:` or `eval.judges:` in mcph.yaml)" in message


def test_a_suite_has_no_judge_of_its_own_unless_it_names_one():
    assert SuiteConfig.model_validate({"name": "s", "path": "s.yaml"}).judge is None


# --- agents integration with eval ---------------------------------------------------------------------------


def test_suite_uses_runner_from_top_level_agents(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  haiku: {preset: claude, model: haiku}\n"
        + "eval:\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
        + "      runner: haiku\n"
    )
    config = load_config(path)
    (suite,) = config.eval.suites
    assert suite.runner == "haiku"
    cells = suite.plan_cells(["orders"], available_runners=config.runners_of(suite))
    assert len(cells) == 1
    assert cells[0].runner == "haiku"
    assert cells[0].model == "haiku"


def test_suite_matrix_uses_runners_from_top_level_agents(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  haiku: {preset: claude, model: haiku}\n"
        + "  luna: {preset: codex, model: gpt-6-luna}\n"
        + "eval:\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
        + "      matrix:\n"
        + "        runner: [haiku, luna]\n"
    )
    config = load_config(path)
    (suite,) = config.eval.suites
    cells = suite.plan_cells(["orders"], available_runners=config.runners_of(suite))
    assert len(cells) == 2
    assert {c.runner for c in cells} == {"haiku", "luna"}


def test_suite_local_runner_overrides_top_level_agent(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  haiku: {preset: claude, model: haiku}\n"
        + "eval:\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
        + "      runners:\n"
        + "        haiku: {preset: claude, model: sonnet}\n"
        + "      runner: haiku\n"
    )
    config = load_config(path)
    (suite,) = config.eval.suites
    cells = suite.plan_cells(["orders"], available_runners=config.runners_of(suite))
    assert cells[0].model == "sonnet"


def test_eval_judge_uses_top_level_agent(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  haiku: {preset: claude, model: haiku}\n"
        + "eval:\n"
        + "  judge: haiku\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
    )
    config = load_config(path)
    assert config.eval.judge == "haiku"
    assert "haiku" in config.judges()


def test_suite_judge_uses_top_level_agent(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  sonnet: {preset: claude, model: sonnet}\n"
        + "eval:\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
        + "      judge: sonnet\n"
    )
    config = load_config(path)
    assert config.eval.suites[0].judge == "sonnet"


def test_suite_referencing_non_runner_agent_fails(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  judge_only: {command: [judge, --model, '{model}']}\n"
        + "eval:\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
        + "      runner: judge_only\n"
    )
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert "the `command` never uses {mcp_config}" in str(caught.value)


def test_eval_referencing_non_judge_agent_fails(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(
        SERVERS
        + "agents:\n"
        + "  runner_only: {command: [runner, '{mcp_config}', '{prompt}']}\n"
        + "eval:\n"
        + "  judge: runner_only\n"
        + "  suites:\n"
        + "    - name: s\n"
        + "      path: s.yaml\n"
    )
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert "a judge `command` cannot use {mcp_config}" in str(caught.value)

