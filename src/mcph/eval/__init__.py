"""``mcph eval``: hold what a trace says against checks.

``suite`` reads the YAML file that says which checks to apply and what a task expects, ``checks`` has
the checks and runs them on what ``mcph.trace.analyze`` made of a trace, ``run`` does it for traces on
disk, and ``report`` writes the result as text.
"""

from mcph.eval.checks import (
    SESSION_CHECKS,
    TASK_CHECKS,
    CheckResult,
    SkipCheck,
    Subject,
    Verdict,
    matches,
    run_checks,
)
from mcph.eval.report import format_results
from mcph.eval.run import TraceResult, check_traces
from mcph.eval.suite import (
    DEFAULT_MAX_REPEATS,
    AnswerCheck,
    CheckSettings,
    EvalError,
    ExpectedArgs,
    Suite,
    Task,
    load_suite,
)

__all__ = [
    "DEFAULT_MAX_REPEATS",
    "SESSION_CHECKS",
    "TASK_CHECKS",
    "AnswerCheck",
    "CheckResult",
    "CheckSettings",
    "EvalError",
    "ExpectedArgs",
    "SkipCheck",
    "Subject",
    "Suite",
    "Task",
    "TraceResult",
    "Verdict",
    "check_traces",
    "format_results",
    "load_suite",
    "matches",
    "run_checks",
]
