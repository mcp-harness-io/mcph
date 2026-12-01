"""``mcph eval``: hold what a trace says against checks.

``suite`` reads the YAML file that says which checks to apply and what a task expects, ``checks`` has
the checks and runs them on what ``mcph.trace.analyze`` made of a trace, ``run`` does it for traces on
disk, and ``report`` writes the result as text. ``live`` runs the tasks of a suite with an agent
(``agent`` runs the command, ``claude`` is the sandboxed ``claude -p``). ``json_report`` and ``junit`` write it as files
(``output``), the first so that it can be read back (``docs/run-report.md``).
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
from mcph.eval.json_report import (
    SCHEMA_VERSION,
    CheckEntry,
    Counts,
    RunEntry,
    RunReport,
    Summary,
    TraceEntry,
    build_run_report,
    format_run_report,
    report_json_schema,
)
from mcph.eval.junit import format_junit
from mcph.eval.output import write_file
from mcph.eval.record import RunRecord
from mcph.eval.report import format_results
from mcph.eval.run import TraceResult, check_traces
from mcph.eval.suite import (
    DEFAULT_MAX_REPEATS,
    AnswerCheck,
    CheckSettings,
    EvalError,
    ExpectedArgs,
    Runner,
    Suite,
    Task,
    load_suite,
)

__all__ = [
    "DEFAULT_MAX_REPEATS",
    "SCHEMA_VERSION",
    "SESSION_CHECKS",
    "TASK_CHECKS",
    "AnswerCheck",
    "CheckEntry",
    "CheckResult",
    "CheckSettings",
    "Counts",
    "EvalError",
    "ExpectedArgs",
    "RunEntry",
    "RunRecord",
    "RunReport",
    "Runner",
    "SkipCheck",
    "Subject",
    "Suite",
    "Summary",
    "Task",
    "TraceEntry",
    "TraceResult",
    "Verdict",
    "build_run_report",
    "check_traces",
    "format_junit",
    "format_run_report",
    "format_results",
    "load_suite",
    "matches",
    "report_json_schema",
    "run_checks",
    "write_file",
]
