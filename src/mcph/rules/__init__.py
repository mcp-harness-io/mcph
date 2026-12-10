"""Doctor rules: checks of what a server exposes and announces.

``base`` is the engine and ``settings`` applies the ``doctor.rules`` section of
``mcph.yaml``. The engine has no rules of its own: they come from packs (see
:mod:`mcph.extensions`), even the ones that ship with mcph.
"""

from mcph.rules.base import (
    NO_CONNECTION,
    Finding,
    Issue,
    Outcome,
    Rule,
    RuleContext,
    RuleInfo,
    RuleResult,
    Severity,
    SkipRule,
    run_rule,
)
from mcph.rules.declarative import (
    DeclarativeRule,
    RuleAssert,
    compile_declarative_rule,
    compute_schema_depth,
    read_declarative_rules,
)
from mcph.rules.settings import apply_rule_settings, is_off

__all__ = [
    "NO_CONNECTION",
    "DeclarativeRule",
    "Finding",
    "Issue",
    "Outcome",
    "Rule",
    "RuleAssert",
    "RuleContext",
    "RuleInfo",
    "RuleResult",
    "Severity",
    "SkipRule",
    "apply_rule_settings",
    "compile_declarative_rule",
    "compute_schema_depth",
    "is_off",
    "read_declarative_rules",
    "run_rule",
]
