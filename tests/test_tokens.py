"""Tests for token estimation and profiling utilities."""

from mcph.mcp_client import ToolAnnotations, ToolInfo
from mcph.tokens import (
    estimate_description_tokens,
    estimate_schema_tokens,
    estimate_tool_tokens,
    estimate_tokens,
    serialize_tool_definition,
    tool_definition_dict,
)


def test_estimate_tokens_empty():
    assert estimate_tokens("") == 0


def test_estimate_tokens_short():
    assert estimate_tokens("hello") > 0
    assert estimate_tokens("get_order") > 0


def test_estimate_tokens_scaling():
    short = "word"
    long_text = "word " * 100
    assert estimate_tokens(long_text) > estimate_tokens(short) * 50


def test_tool_definition_dict():
    d = tool_definition_dict("test_tool", "A description", {"type": "object"})
    assert d["name"] == "test_tool"
    assert d["description"] == "A description"
    assert d["parameters"] == {"type": "object"}


def test_tool_definition_dict_defaults():
    d = tool_definition_dict("test_tool")
    assert d["name"] == "test_tool"
    assert d["description"] == ""
    assert d["parameters"] == {"type": "object", "properties": {}}


def test_serialize_tool_definition():
    serialized = serialize_tool_definition("my_tool", "Fetch order", {"type": "object"})
    assert '"name":"my_tool"' in serialized
    assert '"description":"Fetch order"' in serialized


def test_estimate_tool_tokens():
    tokens = estimate_tool_tokens(
        "create_invoice",
        "Create a subscription invoice with line items and tax identifiers.",
        {
            "type": "object",
            "properties": {
                "customer_id": {"type": "string", "description": "UUID of customer"},
                "amount": {"type": "number", "description": "Invoice total amount in cents"},
            },
            "required": ["customer_id", "amount"],
        },
    )
    assert tokens > 30


def test_estimate_schema_tokens():
    assert estimate_schema_tokens(None) == 0
    assert estimate_schema_tokens({}) == 0
    schema = {"type": "object", "properties": {"id": {"type": "string"}}}
    assert estimate_schema_tokens(schema) > 0


def test_estimate_description_tokens():
    assert estimate_description_tokens(None) == 0
    assert estimate_description_tokens("") == 0
    assert estimate_description_tokens("A tool description") > 0


def test_tool_info_auto_token_computation():
    tool = ToolInfo(
        name="test_tool",
        description="A short test tool",
        input_schema={"type": "object", "properties": {"x": {"type": "integer"}}},
    )
    assert tool.estimated_tokens > 0
    assert tool.estimated_tokens == estimate_tool_tokens(
        tool.name, tool.description, tool.input_schema
    )
