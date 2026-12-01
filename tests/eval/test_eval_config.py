"""The ``eval:`` section of ``mcph.yaml``: what it may say, and the cells that a matrix makes of it."""

import textwrap

import pytest

from mcph.config import ConfigError, load_config
from mcph.eval import EvalError, Runner
from mcph.eval.cell import Cell
from mcph.eval.config import EvalConfig

SERVERS = "servers:\n  - {name: orders, transport: stdio, command: x}\n  - {name: billing, transport: stdio, command: x}\n"
COMMAND = {"command": ["agent", "--model", "{model}", "{mcp_config}"]}
PLAIN = {"command": ["agent", "{mcp_config}"]}


def config_file(tmp_path, eval_text: str, servers: str = SERVERS):
    path = tmp_path / "mcph.yaml"
    path.write_text(servers + "eval:\n" + textwrap.indent(textwrap.dedent(eval_text), "  "))
    return path


def loaded(tmp_path, eval_text: str, **kwargs):
    return load_config(config_file(tmp_path, eval_text, **kwargs))


def problem_with(tmp_path, eval_text: str, **kwargs) -> str:
    with pytest.raises(ConfigError) as caught:
        load_config(config_file(tmp_path, eval_text, **kwargs))
    return str(caught.value)


def section(**fields) -> EvalConfig:
    return EvalConfig.model_validate(fields)


def ids(cells: list[Cell]) -> list[str]:
    return [cell.id for cell in cells]


SERVER_NAMES = ["orders", "billing"]


# --- what a file says -------------------------------------------------------------------------------------------------------------------


def test_a_file_without_an_eval_section_has_an_empty_one(tmp_path):
    path = tmp_path / "mcph.yaml"
    path.write_text(SERVERS)

    config = load_config(path)

    assert config.eval == EvalConfig()
    assert (config.eval.suites, config.eval.runners, config.eval.runner, config.eval.target, config.eval.matrix) == ([], {}, None, None, None)


def test_a_whole_section_is_read(tmp_path):
    config = loaded(
        tmp_path,
        """
        suites: evals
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

    eval_section = config.eval
    assert eval_section.suites == ["evals"] and eval_section.target == "orders" and eval_section.runner == "sonnet"
    assert eval_section.runners["sonnet"] == Runner(preset="claude", model="sonnet")
    assert eval_section.runners["my-agent"].timeout == 30.0
    matrix = eval_section.matrix
    assert (matrix.runner, matrix.model, matrix.target) == (["sonnet", "my-agent"], ["a", "b"], ["orders", "gateway"])
    assert (matrix.exclude[0].runner, matrix.exclude[0].target, matrix.exclude[0].model) == ("my-agent", "gateway", None)
    assert matrix.include[0].target == "billing"


def test_suites_are_one_path_or_a_list_of_them(tmp_path):
    assert loaded(tmp_path, "suites: evals\n").eval.suites == ["evals"]
    assert loaded(tmp_path, "suites: [evals, 'more/*.yaml']\n").eval.suites == ["evals", "more/*.yaml"]


def test_a_path_of_suites_is_not_empty(tmp_path):
    assert "eval.suites: a path of suites must not be empty" in problem_with(tmp_path, "suites: ['evals', ' ']\n")


def test_a_key_that_is_not_known_is_an_error_that_says_where(tmp_path):
    assert "eval.model: Extra inputs are not permitted" in problem_with(tmp_path, "model: x\n")
    assert "eval.matrix.models: Extra inputs are not permitted" in problem_with(tmp_path, "matrix: {models: [a]}\n")
    assert "eval.runners.a.tools: Extra inputs are not permitted" in problem_with(tmp_path, "runners: {a: {preset: claude, tools: all}}\n")


def test_a_runner_that_is_wrong_is_an_error_with_its_name_in_the_place(tmp_path):
    message = problem_with(tmp_path, "runners:\n  agent: {command: [x, '{prompt}']}\n")

    assert "eval.runners.agent: the `command` never uses {mcp_config}" in message


@pytest.mark.parametrize("name", ["a b", "a.b", "-a", "a/b"])
def test_the_name_of_a_runner_is_a_name(tmp_path, name):
    message = problem_with(tmp_path, f"runners: {{'{name}': {{preset: claude}}}}\n")

    assert f"the runner name '{name}' must start with a letter or digit and have only letters, digits, '_' and '-'" in message


@pytest.mark.parametrize("name", ["a", "claude-haiku", "my_agent_2", "1st"])
def test_a_name_that_is_a_name_is_a_runner(tmp_path, name):
    assert name in loaded(tmp_path, f"runners: {{{name}: {{preset: claude}}}}\n").eval.runners


def test_the_default_runner_has_to_be_a_runner(tmp_path):
    message = problem_with(tmp_path, "runners: {a: {preset: claude}}\nrunner: b\n")

    assert "eval.runner: 'b' is not a runner of eval.runners (known: a)" in message


def test_a_runner_with_no_runners_says_that_none_are_defined(tmp_path):
    assert "eval.runner: 'a' is not a runner of eval.runners (known: none are defined)" in problem_with(tmp_path, "runner: a\n")


def test_every_runner_the_matrix_names_has_to_be_a_runner(tmp_path):
    base = "runners: {a: {preset: claude}}\n"

    assert "eval.matrix.runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {runner: [a, b]}\n")
    assert "eval.matrix.exclude[1].runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {exclude: [{runner: a}, {runner: b}]}\n")
    assert "eval.matrix.include[0].runner: 'b' is not a runner" in problem_with(tmp_path, base + "matrix: {include: [{runner: b}]}\n")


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
        assert "eval: the target 'shipping' is not a server of this file (known: orders, billing, and gateway for all of them)" in problem_with(tmp_path, text)


def test_the_gateway_is_a_target_whatever_the_servers_are_called(tmp_path):
    config = loaded(tmp_path, "target: gateway\nmatrix: {target: [gateway, orders]}\n")

    assert config.eval.target == "gateway" and config.eval.matrix.target == ["gateway", "orders"]


def test_the_targets_that_a_section_names_are_all_listed():
    section_ = section(
        target="a",
        runners={"r": PLAIN},
        matrix={"target": ["b", "c"], "exclude": [{"target": "d"}, {"runner": "r"}], "include": [{"target": "e"}]},
    )

    assert section_.target_names() == ["a", "b", "c", "d", "e"]
    assert EvalConfig().target_names() == []


# --- the runner that is used when nothing says ------------------------------------------------------------------------------------------


def test_the_only_runner_is_the_default():
    assert section(runners={"a": PLAIN}).default_runner() == "a"


def test_the_runner_that_is_named_is_the_default_even_when_there_are_several():
    assert section(runners={"a": PLAIN, "b": PLAIN}, runner="b").default_runner() == "b"


def test_without_runners_there_is_no_default_and_the_error_says_how_to_add_one():
    with pytest.raises(EvalError, match="there is no runner to run an agent with: add `eval: runners:` to mcph.yaml.*preset: claude"):
        EvalConfig().default_runner()


def test_several_runners_and_none_named_is_no_default_and_the_error_says_what_to_do():
    with pytest.raises(EvalError, match="there are several runners and none is the default: name one in `eval: runner:`, choose with --runner, or define a `matrix`"):
        section(runners={"a": PLAIN, "b": PLAIN}).default_runner()


# --- the cells --------------------------------------------------------------------------------------------------------------------------


def test_without_a_matrix_there_is_one_cell_with_the_default_runner_and_target():
    (cell,) = section(runners={"a": PLAIN}).plan_cells(["orders"])

    assert (cell.id, cell.runner, cell.target, cell.model) == ("a/orders", "a", "orders", None)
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
    with pytest.raises(EvalError, match=r"'ghost' is not a runner of eval.runners in mcph.yaml \(known: a, b\)"):
        section(runners={"a": PLAIN, "b": PLAIN}).plan_cells(["orders"], runners=["a", "ghost"])


def test_no_runners_at_all_is_said_so_when_one_is_chosen():
    with pytest.raises(EvalError, match=r"'a' is not a runner of eval.runners in mcph.yaml \(known: none are defined\)"):
        EvalConfig().plan_cells(["orders"], runners=["a"])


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

    with pytest.raises(EvalError, match="the matrix leaves no cell to run: `exclude` takes out every combination"):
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
