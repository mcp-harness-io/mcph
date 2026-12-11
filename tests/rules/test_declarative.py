"""Tests for declarative YAML rules and their execution."""

import asyncio
from pathlib import Path

import pytest

from mcph.config import StdioServerConfig
from mcph.extensions import PackError
from mcph.mcp_client import ServerSnapshot, ToolAnnotations, ToolInfo
from mcph.rules import Finding, RuleContext, Severity, run_rule
from mcph.rules.declarative import (
    DeclarativeRule,
    compile_declarative_rule,
    compute_schema_depth,
    read_declarative_rules,
)


def _make_context(tools: list[ToolInfo] | None = None) -> RuleContext:
    server = StdioServerConfig(name="test-server", transport="stdio", command="test")
    if tools is None:
        return RuleContext(server=server, timeout=5.0, snapshot=None)
    snapshot = ServerSnapshot(
        server_name="test",
        server_version="1.0",
        protocol_version="2024-11-05",
        startup_seconds=0.1,
        tools=tuple(tools),
        transport="stdio",
    )
    return RuleContext(server=server, timeout=5.0, snapshot=snapshot)


# --- compute_schema_depth tests ------------------------------------------------


def test_compute_schema_depth_empty_and_primitives():
    assert compute_schema_depth({}) == 0
    assert compute_schema_depth(None) == 0
    assert compute_schema_depth("not a dict") == 0
    assert compute_schema_depth({"type": "string"}) == 1
    assert compute_schema_depth({"type": "integer", "description": "an int"}) == 1


def test_compute_schema_depth_flat_object():
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        },
    }
    assert compute_schema_depth(schema) == 2


def test_compute_schema_depth_nested_objects():
    schema = {
        "type": "object",
        "properties": {
            "user": {
                "type": "object",
                "properties": {
                    "address": {
                        "type": "object",
                        "properties": {
                            "street": {"type": "string"},
                        },
                    },
                },
            },
        },
    }
    # street (1) -> address (2) -> user (3) -> root (4)
    assert compute_schema_depth(schema) == 4


def test_compute_schema_depth_arrays():
    schema = {
        "type": "object",
        "properties": {
            "tags": {
                "type": "array",
                "items": {"type": "string"},
            },
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                    },
                },
            },
        },
    }
    # records: id (1) -> object (2) -> array (3) -> root (4)
    assert compute_schema_depth(schema) == 4


def test_compute_schema_depth_prefix_items_and_additional_properties():
    schema = {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "properties": {
                "val": {"type": "string"},
            },
        },
    }
    # val (1) -> object (2) -> root (3)
    assert compute_schema_depth(schema) == 3

    tuple_schema = {
        "type": "array",
        "prefixItems": [
            {"type": "string"},
            {
                "type": "object",
                "properties": {"k": {"type": "string"}},
            },
        ],
    }
    # k (1) -> object (2) -> tuple_schema (3)
    assert compute_schema_depth(tuple_schema) == 3


def test_compute_schema_depth_combinators():
    schema = {
        "type": "object",
        "properties": {
            "data": {
                "anyOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "properties": {
                            "nested": {
                                "type": "object",
                                "properties": {"val": {"type": "number"}},
                            }
                        },
                    },
                ]
            }
        },
    }
    # val (1) -> nested (2) -> object (3) -> data (3) -> root (4)
    assert compute_schema_depth(schema) == 4


def test_compute_schema_depth_handles_cyclic_references():
    schema: dict = {"type": "object", "properties": {}}
    schema["properties"]["self"] = schema
    assert compute_schema_depth(schema) >= 1


# --- validation of DeclarativeRule model ----------------------------------------


def test_valid_declarative_rule():
    data = {
        "id": "acme.snake_case_tools",
        "description": "Tool names must be snake_case.",
        "severity": "error",
        "assert": {
            "tool_names": {"pattern": "^[a-z0-9_]+$"},
        },
    }
    rule = DeclarativeRule.model_validate(data)
    assert rule.id == "acme.snake_case_tools"
    assert rule.description == "Tool names must be snake_case."
    assert rule.severity == Severity.ERROR
    assert rule.transports == ["stdio", "http"]
    assert rule.needs_connection is True


@pytest.mark.parametrize(
    "rule_id", ["snake_case", "Acme.tools", "acme.", ".tools", "acme..tools", "acme.tool-name"]
)
def test_invalid_rule_ids(rule_id):
    data = {
        "id": rule_id,
        "description": "desc",
        "assert": {"tool_count": {"max": 10}},
    }
    with pytest.raises(Exception, match="rule id"):
        DeclarativeRule.model_validate(data)


@pytest.mark.parametrize("desc", ["", "   ", "\n"])
def test_empty_description_rejected(desc):
    data = {
        "id": "acme.tools",
        "description": desc,
        "assert": {"tool_count": {"max": 10}},
    }
    with pytest.raises(Exception, match="needs a description"):
        DeclarativeRule.model_validate(data)


def test_invalid_transports_rejected():
    data = {
        "id": "acme.tools",
        "description": "desc",
        "transports": ["invalid_transport"],
        "assert": {"tool_count": {"max": 10}},
    }
    with pytest.raises(Exception, match="transports must be a non-empty subset"):
        DeclarativeRule.model_validate(data)


def test_invalid_regex_pattern_rejected():
    data = {
        "id": "acme.tools",
        "description": "desc",
        "assert": {"tool_names": {"pattern": "[unclosed"}},
    }
    with pytest.raises(Exception, match="invalid regex pattern"):
        DeclarativeRule.model_validate(data)


def test_tool_count_validation():
    # min > max
    with pytest.raises(Exception, match="cannot be greater than"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"tool_count": {"min": 10, "max": 5}},
        })

    # neither min nor max
    with pytest.raises(Exception, match="at least one of 'min' or 'max'"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"tool_count": {}},
        })


def test_tool_annotations_validation():
    # neither require_any nor require_all
    with pytest.raises(Exception, match="at least one of 'require_any' or 'require_all'"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"tool_annotations": {}},
        })

    # empty require_any
    with pytest.raises(Exception, match="'require_any' must not be empty"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"tool_annotations": {"require_any": []}},
        })


def test_schema_depth_validation():
    with pytest.raises(Exception, match="cannot be greater than"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"schema_depth": {"min": 5, "max": 2}},
        })

    with pytest.raises(Exception, match="at least one of 'min' or 'max'"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"schema_depth": {}},
        })


def test_tool_tokens_validation():
    with pytest.raises(Exception, match="at least one of 'max' or 'per_tool_max'"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {"tool_tokens": {}},
        })

    rule = DeclarativeRule.model_validate({
        "id": "acme.tool_tokens",
        "description": "desc",
        "assert": {"tool_tokens": {"max": 4000, "per_tool_max": 800}},
    })
    assert rule.assert_.tool_tokens.max == 4000
    assert rule.assert_.tool_tokens.per_tool_max == 800


def test_tool_tokens_execution():
    decl = DeclarativeRule.model_validate({
        "id": "acme.tool_tokens",
        "description": "desc",
        "assert": {"tool_tokens": {"max": 100, "per_tool_max": 50}},
    })
    rule = compile_declarative_rule(decl)

    # Within budget
    tools_small = [
        ToolInfo(name="t1", description="d1", input_schema={}),
        ToolInfo(name="t2", description="d2", input_schema={}),
    ]
    ctx_small = _make_context(tools_small)
    res = asyncio.run(run_rule(rule, ctx_small))
    assert res.findings == ()

    # Exceeds per_tool_max
    huge_schema = {"type": "object", "properties": {f"param_{i}": {"type": "string", "description": "a long description " * 10} for i in range(20)}}
    tools_huge = [
        ToolInfo(name="huge_tool", description="A very huge tool", input_schema=huge_schema),
    ]
    ctx_huge = _make_context(tools_huge)
    res_huge = asyncio.run(run_rule(rule, ctx_huge))
    assert len(res_huge.findings) > 0
    assert any("consumes" in f.message for f in res_huge.findings)


def test_empty_assert_rejected():
    with pytest.raises(Exception, match="assert must declare at least one assertion"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "assert": {},
        })


def test_extra_fields_rejected():
    with pytest.raises(Exception, match="Extra inputs are not permitted"):
        DeclarativeRule.model_validate({
            "id": "acme.tools",
            "description": "desc",
            "extra_key": "bad",
            "assert": {"tool_count": {"max": 5}},
        })


# --- read_declarative_rules tests -----------------------------------------------


def test_read_declarative_rules_list_format(tmp_path: Path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        """
        rules:
          - id: acme.snake_case
            description: Tool names must be snake_case.
            severity: error
            assert:
              tool_names:
                pattern: "^[a-z0-9_]+$"
          - id: acme.max_tools
            description: Max 10 tools.
            severity: warn
            assert:
              tool_count:
                max: 10
        """,
        encoding="utf-8",
    )
    rules = read_declarative_rules(path)
    assert len(rules) == 2
    assert rules[0].id == "acme.snake_case"
    assert rules[0].severity == Severity.ERROR
    assert rules[1].id == "acme.max_tools"
    assert rules[1].severity == Severity.WARN


def test_read_declarative_rules_bare_list(tmp_path: Path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        """
        - id: acme.snake_case
          description: Tool names must be snake_case.
          assert:
            tool_names:
              pattern: "^[a-z0-9_]+$"
        """,
        encoding="utf-8",
    )
    rules = read_declarative_rules(path)
    assert len(rules) == 1
    assert rules[0].id == "acme.snake_case"


def test_read_declarative_rules_single_rule_mapping(tmp_path: Path):
    path = tmp_path / "rule.yaml"
    path.write_text(
        """
        id: acme.single_rule
        description: A single rule file.
        assert:
          tool_count:
            min: 1
        """,
        encoding="utf-8",
    )
    rules = read_declarative_rules(path)
    assert len(rules) == 1
    assert rules[0].id == "acme.single_rule"


def test_read_declarative_rules_empty_file_error(tmp_path: Path):
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(PackError, match="the file is empty"):
        read_declarative_rules(path)


def test_read_declarative_rules_invalid_yaml(tmp_path: Path):
    path = tmp_path / "broken.yaml"
    path.write_text("rules: [unclosed", encoding="utf-8")
    with pytest.raises(PackError, match="invalid YAML in"):
        read_declarative_rules(path)


def test_read_declarative_rules_invalid_top_level(tmp_path: Path):
    path = tmp_path / "scalar.yaml"
    path.write_text("just a string", encoding="utf-8")
    with pytest.raises(PackError, match="the top level must be a mapping or list"):
        read_declarative_rules(path)


def test_read_declarative_rules_missing_mapping_keys(tmp_path: Path):
    path = tmp_path / "bad_keys.yaml"
    path.write_text("random_key: 123", encoding="utf-8")
    with pytest.raises(PackError, match="must have 'rules' or 'id'"):
        read_declarative_rules(path)


def test_read_declarative_rules_duplicate_id_in_same_file(tmp_path: Path):
    path = tmp_path / "duplicate.yaml"
    path.write_text(
        """
        rules:
          - id: acme.same_id
            description: First.
            assert:
              tool_count: {max: 5}
          - id: acme.same_id
            description: Second.
            assert:
              tool_count: {max: 10}
        """,
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="is defined twice in duplicate.yaml"):
        read_declarative_rules(path)


# --- rule execution tests -------------------------------------------------------


def test_tool_names_assertion():
    decl = DeclarativeRule.model_validate({
        "id": "acme.snake_case",
        "description": "Snake case tools",
        "assert": {"tool_names": {"pattern": "^[a-z0-9_]+$"}},
    })
    rule = compile_declarative_rule(decl)

    # All tools match
    ctx_ok = _make_context([
        ToolInfo(name="get_order"),
        ToolInfo(name="list_items_v2"),
    ])
    result_ok = asyncio.run(run_rule(rule, ctx_ok))
    assert result_ok.findings == ()

    # Violations
    ctx_bad = _make_context([
        ToolInfo(name="getOrder"),
        ToolInfo(name="ok_tool"),
        ToolInfo(name="delete-item"),
    ])
    result_bad = asyncio.run(run_rule(rule, ctx_bad))
    assert len(result_bad.findings) == 2
    assert result_bad.findings[0] == Finding(
        rule_id="acme.snake_case",
        severity=Severity.WARN,
        message="tool 'getOrder' does not match pattern '^[a-z0-9_]+$'",
    )
    assert result_bad.findings[1] == Finding(
        rule_id="acme.snake_case",
        severity=Severity.WARN,
        message="tool 'delete-item' does not match pattern '^[a-z0-9_]+$'",
    )


def test_tool_count_assertion():
    decl = DeclarativeRule.model_validate({
        "id": "acme.count_budget",
        "description": "Tool count bounds",
        "severity": "error",
        "assert": {"tool_count": {"min": 1, "max": 2}},
    })
    rule = compile_declarative_rule(decl)

    # OK: 1 tool
    res1 = asyncio.run(run_rule(rule, _make_context([ToolInfo(name="tool_a")])))
    assert res1.findings == ()

    # OK: 2 tools
    res2 = asyncio.run(run_rule(rule, _make_context([ToolInfo(name="tool_a"), ToolInfo(name="tool_b")])))
    assert res2.findings == ()

    # Violation: 0 tools (minimum 1)
    res_under = asyncio.run(run_rule(rule, _make_context([])))
    assert len(res_under.findings) == 1
    assert res_under.findings[0] == Finding(
        rule_id="acme.count_budget",
        severity=Severity.ERROR,
        message="server exposes 0 tools (minimum 1)",
    )

    # Violation: 3 tools (maximum 2)
    res_over = asyncio.run(run_rule(rule, _make_context([
        ToolInfo(name="a"), ToolInfo(name="b"), ToolInfo(name="c")
    ])))
    assert len(res_over.findings) == 1
    assert res_over.findings[0] == Finding(
        rule_id="acme.count_budget",
        severity=Severity.ERROR,
        message="server exposes 3 tools (maximum 2)",
    )


def test_tool_annotations_assertion():
    decl_any = DeclarativeRule.model_validate({
        "id": "acme.require_hints",
        "description": "Hints required",
        "assert": {"tool_annotations": {"require_any": ["read_only_hint", "destructive_hint"]}},
    })
    rule_any = compile_declarative_rule(decl_any)

    # OK: tool has read_only_hint
    ctx_ok = _make_context([
        ToolInfo(name="get_order", annotations=ToolAnnotations(read_only_hint=True)),
        ToolInfo(name="delete_order", annotations=ToolAnnotations(destructive_hint=True)),
    ])
    res_ok = asyncio.run(run_rule(rule_any, ctx_ok))
    assert res_ok.findings == ()

    # Bad: tool has neither
    ctx_bad = _make_context([
        ToolInfo(name="mystery_tool", annotations=ToolAnnotations(open_world_hint=True)),
    ])
    res_bad = asyncio.run(run_rule(rule_any, ctx_bad))
    assert len(res_bad.findings) == 1
    assert res_bad.findings[0] == Finding(
        rule_id="acme.require_hints",
        severity=Severity.WARN,
        message="tool 'mystery_tool' does not declare any of: read_only_hint, destructive_hint",
    )

    # require_all
    decl_all = DeclarativeRule.model_validate({
        "id": "acme.require_all_hints",
        "description": "Both required",
        "assert": {"tool_annotations": {"require_all": ["read_only_hint", "title"]}},
    })
    rule_all = compile_declarative_rule(decl_all)
    ctx_partial = _make_context([
        ToolInfo(name="tool_a", annotations=ToolAnnotations(read_only_hint=True)),
    ])
    res_partial = asyncio.run(run_rule(rule_all, ctx_partial))
    assert len(res_partial.findings) == 1
    assert res_partial.findings[0] == Finding(
        rule_id="acme.require_all_hints",
        severity=Severity.WARN,
        message="tool 'tool_a' is missing required annotations: title",
    )


def test_schema_depth_assertion():
    decl = DeclarativeRule.model_validate({
        "id": "acme.max_depth",
        "description": "Max depth 3",
        "assert": {"schema_depth": {"max": 3}},
    })
    rule = compile_declarative_rule(decl)

    # OK: depth 2
    ctx_ok = _make_context([
        ToolInfo(
            name="search",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
            },
        ),
    ])
    assert asyncio.run(run_rule(rule, ctx_ok)).findings == ()

    # Bad: depth 4 > 3
    ctx_deep = _make_context([
        ToolInfo(
            name="deep_tool",
            input_schema={
                "type": "object",
                "properties": {
                    "a": {
                        "type": "object",
                        "properties": {
                            "b": {
                                "type": "object",
                                "properties": {"c": {"type": "string"}},
                            }
                        },
                    }
                },
            },
        ),
    ])
    res_deep = asyncio.run(run_rule(rule, ctx_deep))
    assert len(res_deep.findings) == 1
    assert res_deep.findings[0] == Finding(
        rule_id="acme.max_depth",
        severity=Severity.WARN,
        message="tool 'deep_tool' input schema depth 4 exceeds maximum 3",
    )


def test_schema_depth_min_assertion():
    decl = DeclarativeRule.model_validate({
        "id": "acme.min_depth",
        "description": "Min depth 1",
        "assert": {"schema_depth": {"min": 1}},
    })
    rule = compile_declarative_rule(decl)

    ctx_empty_schema = _make_context([ToolInfo(name="no_schema", input_schema={})])
    res = asyncio.run(run_rule(rule, ctx_empty_schema))
    assert len(res.findings) == 1
    assert res.findings[0] == Finding(
        rule_id="acme.min_depth",
        severity=Severity.WARN,
        message="tool 'no_schema' input schema depth 0 is below minimum 1",
    )


def test_rule_skips_when_no_connection():
    decl = DeclarativeRule.model_validate({
        "id": "acme.tools",
        "description": "Tools check",
        "assert": {"tool_count": {"max": 10}},
    })
    rule = compile_declarative_rule(decl)
    ctx_no_conn = _make_context(None)

    result = asyncio.run(run_rule(rule, ctx_no_conn))
    assert result.outcome.value == "skipped"
