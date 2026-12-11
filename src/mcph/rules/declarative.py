"""Declarative YAML rules for packs: static rules defined in YAML instead of Python.

A declarative rule file is a YAML file listed under ``rules:`` in ``mcph-pack.yaml``.
It defines one or more rules with static assertions on tool names, tool counts,
tool annotations, and schema depth:

.. code-block:: yaml

    rules:
      - id: acme.snake_case_tools
        description: Tool names must follow snake_case format.
        severity: error
        assert:
          tool_names:
            pattern: "^[a-z0-9_]{1,64}$"

      - id: acme.max_tools_budget
        description: Server must not expose more than 25 tools.
        severity: warn
        assert:
          tool_count:
            max: 25

      - id: acme.require_annotations
        description: Tools must declare read_only_hint or destructive_hint.
        severity: warn
        assert:
          tool_annotations:
            require_any: [read_only_hint, destructive_hint]
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mcph.extensions.pack import PackError, _describe, _where, _yaml_detail
from mcph.rules.base import Rule, RuleContext, Severity

_RULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\.[a-z0-9][a-z0-9_]*$")
_TRANSPORTS = ("stdio", "http")


def compute_schema_depth(schema: Any, visited: set[int] | None = None) -> int:
    """Calculate the maximum nesting depth of a JSON Schema."""
    if not isinstance(schema, dict) or not schema:
        return 0

    if visited is None:
        visited = set()
    schema_id = id(schema)
    if schema_id in visited:
        return 0
    visited.add(schema_id)

    try:
        max_child_depth = 0

        # Structural nesting (properties, patternProperties, $defs, definitions)
        for key in ("properties", "patternProperties", "$defs", "definitions"):
            val = schema.get(key)
            if isinstance(val, dict):
                for sub in val.values():
                    max_child_depth = max(max_child_depth, 1 + compute_schema_depth(sub, visited))

        # Array items
        items = schema.get("items")
        if isinstance(items, dict):
            max_child_depth = max(max_child_depth, 1 + compute_schema_depth(items, visited))
        elif isinstance(items, list):
            for sub in items:
                max_child_depth = max(max_child_depth, 1 + compute_schema_depth(sub, visited))

        prefix_items = schema.get("prefixItems")
        if isinstance(prefix_items, list):
            for sub in prefix_items:
                max_child_depth = max(max_child_depth, 1 + compute_schema_depth(sub, visited))

        add_props = schema.get("additionalProperties")
        if isinstance(add_props, dict):
            max_child_depth = max(max_child_depth, 1 + compute_schema_depth(add_props, visited))

        # Logical combinators (anyOf, oneOf, allOf, not)
        for key in ("anyOf", "oneOf", "allOf"):
            val = schema.get(key)
            if isinstance(val, list):
                for sub in val:
                    max_child_depth = max(max_child_depth, compute_schema_depth(sub, visited))

        not_schema = schema.get("not")
        if isinstance(not_schema, dict):
            max_child_depth = max(max_child_depth, compute_schema_depth(not_schema, visited))

        return max(1, max_child_depth)
    finally:
        visited.remove(schema_id)


class ToolNamesAssert(BaseModel):
    """Assertion on tool names matching a regex pattern."""

    model_config = ConfigDict(extra="forbid")

    pattern: str

    @field_validator("pattern")
    @classmethod
    def _validate_pattern(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"invalid regex pattern {v!r}: {exc}") from exc
        return v


class ToolCountAssert(BaseModel):
    """Assertion on total number of tools exposed by the server."""

    model_config = ConfigDict(extra="forbid")

    min: int | None = Field(default=None, ge=0)
    max: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.min is None and self.max is None:
            raise ValueError("at least one of 'min' or 'max' must be specified")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"'min' ({self.min}) cannot be greater than 'max' ({self.max})")
        return self


class ToolAnnotationsAssert(BaseModel):
    """Assertion on tool annotations declaring specific hints."""

    model_config = ConfigDict(extra="forbid")

    require_any: list[str] | None = None
    require_all: list[str] | None = None

    @model_validator(mode="after")
    def _validate_requirements(self) -> Self:
        if self.require_any is None and self.require_all is None:
            raise ValueError("at least one of 'require_any' or 'require_all' must be specified")
        if self.require_any is not None and len(self.require_any) == 0:
            raise ValueError("'require_any' must not be empty")
        if self.require_all is not None and len(self.require_all) == 0:
            raise ValueError("'require_all' must not be empty")
        return self


class SchemaDepthAssert(BaseModel):
    """Assertion on maximum or minimum nesting depth of tool input schemas."""

    model_config = ConfigDict(extra="forbid")

    min: int | None = Field(default=None, ge=0)
    max: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.min is None and self.max is None:
            raise ValueError("at least one of 'min' or 'max' must be specified")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"'min' ({self.min}) cannot be greater than 'max' ({self.max})")
        return self


class ToolTokensAssert(BaseModel):
    """Assertion on estimated token footprint of tool definitions."""

    model_config = ConfigDict(extra="forbid")

    max: int | None = Field(default=None, ge=0)
    per_tool_max: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.max is None and self.per_tool_max is None:
            raise ValueError("at least one of 'max' or 'per_tool_max' must be specified")
        return self


class RuleAssert(BaseModel):
    """The assertions a declarative rule checks."""

    model_config = ConfigDict(extra="forbid")

    tool_names: ToolNamesAssert | None = None
    tool_count: ToolCountAssert | None = None
    tool_annotations: ToolAnnotationsAssert | None = None
    schema_depth: SchemaDepthAssert | None = None
    tool_tokens: ToolTokensAssert | None = None

    @model_validator(mode="after")
    def _validate_has_assertion(self) -> Self:
        if not any(
            (
                self.tool_names,
                self.tool_count,
                self.tool_annotations,
                self.schema_depth,
                self.tool_tokens,
            )
        ):
            raise ValueError(
                "assert must declare at least one assertion (e.g. tool_names, tool_count, tool_annotations, schema_depth, tool_tokens)"
            )
        return self


class DeclarativeRule(BaseModel):
    """One declarative rule definition."""

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str
    severity: Severity = Severity.WARN
    transports: list[str] = Field(default_factory=lambda: ["stdio", "http"])
    needs_connection: bool = True
    assert_: RuleAssert = Field(alias="assert")

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _RULE_ID_RE.fullmatch(value):
            raise ValueError(
                f"rule id {value!r} must look like 'namespace.name': lowercase letters, "
                "digits and '_' (and '-' in the namespace)"
            )
        return value

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("needs a description")
        return value

    @field_validator("transports")
    @classmethod
    def _validate_transports(cls, value: list[str]) -> list[str]:
        unknown = [t for t in value if t not in _TRANSPORTS]
        if not value or unknown:
            raise ValueError(f"transports must be a non-empty subset of {list(_TRANSPORTS)}")
        return value


class DeclarativeRuleFile(BaseModel):
    """A YAML file containing a list of declarative rules."""

    model_config = ConfigDict(extra="forbid")

    rules: list[DeclarativeRule] = Field(default_factory=list)


def compile_declarative_rule(decl: DeclarativeRule) -> Rule:
    """Compile a DeclarativeRule definition into an executable Rule."""
    compiled_pattern = re.compile(decl.assert_.tool_names.pattern) if decl.assert_.tool_names else None

    def check(context: RuleContext) -> list[str]:
        if context.snapshot is None:
            return []

        tools = context.snapshot.tools
        messages: list[str] = []

        # 1. tool_count
        if decl.assert_.tool_count is not None:
            tc = decl.assert_.tool_count
            count = len(tools)
            tool_word = "tool" if count == 1 else "tools"
            if tc.min is not None and count < tc.min:
                messages.append(f"server exposes {count} {tool_word} (minimum {tc.min})")
            if tc.max is not None and count > tc.max:
                messages.append(f"server exposes {count} {tool_word} (maximum {tc.max})")

        # 2. tool_names
        if compiled_pattern is not None:
            for tool in tools:
                if not compiled_pattern.search(tool.name):
                    messages.append(
                        f"tool {tool.name!r} does not match pattern {decl.assert_.tool_names.pattern!r}"
                    )

        # 3. tool_annotations
        if decl.assert_.tool_annotations is not None:
            ta = decl.assert_.tool_annotations
            for tool in tools:
                if ta.require_any:
                    declared_any = any(
                        getattr(tool.annotations, name, None) is not None
                        for name in ta.require_any
                    )
                    if not declared_any:
                        messages.append(
                            f"tool {tool.name!r} does not declare any of: {', '.join(ta.require_any)}"
                        )
                if ta.require_all:
                    missing = [
                        name
                        for name in ta.require_all
                        if getattr(tool.annotations, name, None) is None
                    ]
                    if missing:
                        messages.append(
                            f"tool {tool.name!r} is missing required annotations: {', '.join(missing)}"
                        )

        # 4. schema_depth
        if decl.assert_.schema_depth is not None:
            sd = decl.assert_.schema_depth
            for tool in tools:
                depth = compute_schema_depth(tool.input_schema)
                if sd.min is not None and depth < sd.min:
                    messages.append(
                        f"tool {tool.name!r} input schema depth {depth} is below minimum {sd.min}"
                    )
                if sd.max is not None and depth > sd.max:
                    messages.append(
                        f"tool {tool.name!r} input schema depth {depth} exceeds maximum {sd.max}"
                    )

        # 5. tool_tokens
        if decl.assert_.tool_tokens is not None:
            tt = decl.assert_.tool_tokens
            if tt.max is not None and context.snapshot.tools_tokens > tt.max:
                messages.append(
                    f"server tool definitions consume {context.snapshot.tools_tokens:,} tokens (maximum {tt.max:,})"
                )
            if tt.per_tool_max is not None:
                for tool in tools:
                    if tool.estimated_tokens > tt.per_tool_max:
                        messages.append(
                            f"tool {tool.name!r} consumes {tool.estimated_tokens:,} tokens (maximum {tt.per_tool_max:,})"
                        )

        return messages

    return Rule(
        id=decl.id,
        description=decl.description,
        severity=decl.severity,
        check=check,
        transports=tuple(decl.transports),
        needs_connection=decl.needs_connection,
    )


def read_declarative_rules(path: Path) -> list[Rule]:
    """Read a YAML declarative rule file and return compiled Rule objects.

    Raises :class:`PackError` with formatted errors if the file cannot be read,
    has invalid YAML, or fails schema validation.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PackError(f"cannot read {path}: {getattr(exc, 'strerror', None) or exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PackError(f"invalid YAML in {path}: {_yaml_detail(exc)}") from exc

    if data is None:
        raise PackError(f"invalid rule file {path}: the file is empty")

    decl_rules: list[DeclarativeRule] = []

    try:
        if isinstance(data, list):
            decl_rules = [DeclarativeRule.model_validate(item) for item in data]
        elif isinstance(data, dict):
            if "rules" in data:
                file_model = DeclarativeRuleFile.model_validate(data)
                decl_rules = file_model.rules
            elif "id" in data:
                decl_rules = [DeclarativeRule.model_validate(data)]
            else:
                raise PackError(
                    f"invalid rule file {path}: the top level mapping must have 'rules' or 'id', "
                    f"not {list(data.keys())}"
                )
        else:
            raise PackError(
                f"invalid rule file {path}: the top level must be a mapping or list, "
                f"not {_describe(data)}"
            )
    except ValidationError as exc:
        lines = [f"invalid rule file {path}:"]
        for error in exc.errors():
            message = error["msg"].removeprefix("Value error, ")
            where = _where(error["loc"])
            lines.append(f"  {where}: {message}" if where else f"  {message}")
        raise PackError("\n".join(lines)) from exc

    seen: set[str] = set()
    for decl in decl_rules:
        if decl.id in seen:
            raise PackError(
                f"invalid rule file {path}: the rule id {decl.id!r} is defined twice in {path.name}"
            )
        seen.add(decl.id)

    return [compile_declarative_rule(decl) for decl in decl_rules]
