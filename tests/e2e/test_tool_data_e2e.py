"""End-to-end tests: what a rule of a pack can see of the tools of a real server."""

import textwrap

import pytest

pytestmark = pytest.mark.e2e

# A rule that reports the data it can see, so the test can read it from the report.
SHOW_TOOLS = """
from mcph.extensions import doctor_rule


@doctor_rule(id="acme.show", description="Shows what a rule sees of each tool.")
def show(context):
    for tool in context.snapshot.tools:
        hints = tool.annotations
        yield (
            f"{tool.name}: title={tool.title!r} "
            f"read_only={hints.read_only_hint} destructive={hints.destructive_hint} "
            f"idempotent={hints.idempotent_hint} open_world={hints.open_world_hint} "
            f"hint_title={hints.title!r} "
            f"args={sorted(tool.input_schema.get('properties', {}))} "
            f"required={tool.input_schema.get('required', [])} "
            f"output={'declared' if tool.output_schema else 'none'}"
        )
"""


@pytest.fixture
def show_tools(project):
    pack = project.root / "packs" / "acme"
    (pack / "rules").mkdir(parents=True)
    (pack / "mcph-pack.yaml").write_text(
        'name: acme\nversion: "1"\nrules:\n  - rules/show.py\n'
    )
    (pack / "rules" / "show.py").write_text(textwrap.dedent(SHOW_TOOLS))


def lines_for(result, tool: str) -> list[str]:
    return [line for line in result.output.splitlines() if f"acme.show: {tool}:" in line]


def test_a_rule_sees_the_title_annotations_arguments_and_output_schema_of_a_tool(
    project, show_tools
):
    project.write_config(
        project.demo_server("orders", tools="get_order", rich_tool=1),
        extends=["./packs/acme"],
    )

    result = project.doctor()

    assert result.exit_code == 0, result.output
    [line] = lines_for(result, "rich_order")
    assert line.endswith(
        "rich_order: title='Rich order' read_only=True destructive=False idempotent=True "
        "open_world=False hint_title='Order getter' "
        "args=['order_id', 'tags', 'verbose'] required=['order_id'] output=declared"
    )


def test_a_tool_without_annotations_says_nothing_instead_of_false(project, show_tools):
    project.write_config(
        project.demo_server("orders", tools="get_order"), extends=["./packs/acme"]
    )

    result = project.doctor()

    [line] = lines_for(result, "get_order")
    assert (
        "read_only=None destructive=None idempotent=None open_world=None hint_title=None "
        "args=[] required=[]"
    ) in line


def test_the_data_arrives_over_http_too(project, show_tools, start_http_server):
    url = start_http_server(rich_tool=1, tools="get_order")
    project.write_config(project.http_entry("docs", url), extends=["./packs/acme"])

    result = project.doctor()

    assert result.exit_code == 0, result.output
    [line] = lines_for(result, "rich_order")
    assert "read_only=True" in line and "args=['order_id', 'tags', 'verbose']" in line
