"""``mcph eval``: run tasks against a server with an agent, and hold what a trace says against checks.

``suite`` reads the YAML files that say which checks to apply and what a task expects, ``checks`` has the
checks and runs them on what ``mcph.trace.analyze`` made of a trace, ``run`` does it for traces on disk,
and ``report`` writes the result as text. A suite file may also have rubrics, weighted yes/no criteria for a
judge to answer (``rubric``), which ``score`` turns into a score and a check; a pack may provide rubrics too,
which ``packs`` finds for the tasks that name them. The judge is one of ``eval: judges:`` of ``mcph.yaml`` (``judge``):
``judging`` asks it, once the runs are made, what ``judge_request`` builds for each run and rubric, through a
``judge_backend`` (``claude``, ``codex`` or a command) with a ``judge_cache``, and ``judge_answer`` checks what it answered;
``judge_totals`` adds up what the judges did and cost.

How the tasks are run is the entry of each suite in ``eval.suites`` of ``mcph.yaml``: ``config`` (the runners,
the matrix, and the ``cell`` of it that each run is made in), ``runner`` (one way to run an agent).
``live`` runs the tasks of the suites in every cell of theirs, or one prompt in one (``mcph agent test``) (``agent`` runs the command, ``claude`` is
the sandboxed ``claude -p`` and ``codex`` the sandboxed ``codex exec``). ``json_report`` and ``junit`` write the results as files (``output``), the
first so that it can be read back (the Run Report page of the documentation), which ``diff`` does for two of them: what passed
in a cell before and does not now, and ``report_results`` turns one back into results, so that what ``mcph eval``
printed can be printed again. The Evals pages of the documentation describe it all.
"""

from mcph.eval.checks import (
    SESSION_CHECKS,
    TASK_CHECKS,
    CheckResult,
    CriterionResult,
    CriterionVerdict,
    EvalCheck,
    JudgeRecord,
    SkipCheck,
    Subject,
    Verdict,
    eval_check,
    matches,
    run_checks,
)
from mcph.eval.diff import Change, CheckChange, Diff, OutcomeDiff, Where, diff_reports
from mcph.eval.diff_text import format_diff, format_diff_markdown
from mcph.eval.json_report import (
    SCHEMA_VERSION,
    CellEntry,
    CheckEntry,
    Counts,
    CriterionEntry,
    JudgeEntry,
    JudgeSummaryEntry,
    RubricEntry,
    RunEntry,
    RunReport,
    ScoreEntry,
    Summary,
    TraceEntry,
    build_run_report,
    format_run_report,
    read_run_report,
    report_json_schema,
    report_results,
)
from mcph.eval.judge import Judge
from mcph.eval.judge_totals import JudgeTotal, judge_totals
from mcph.eval.junit import format_junit
from mcph.eval.outcome import Outcome, Repetition, RubricScore, outcomes, run_failed
from mcph.eval.output import default_report_path, write_file
from mcph.eval.packs import pack_eval_checks, pack_rubrics
from mcph.eval.record import RunRecord
from mcph.eval.replay import expand_trace_paths, replay_task, resolve_trace_path
from mcph.eval.report import format_prompt_result, format_results
from mcph.eval.rubric import Criterion, Need, ResolvedRubric, Rubric, RubricOrigin, merge_rubric, rubric_hash
from mcph.eval.run import TraceResult, check_traces, fail_unscored
from mcph.eval.runner import Runner
from mcph.eval.score import Judgment, missing_material, score_rubric
from mcph.eval.suite import (
    DEFAULT_MAX_REPEATS,
    AnswerCheck,
    CheckSettings,
    EvalError,
    ExpectedArgs,
    Suite,
    SuiteFile,
    Task,
    load_suite,
)

__all__ = [
    "DEFAULT_MAX_REPEATS",
    "SCHEMA_VERSION",
    "SESSION_CHECKS",
    "TASK_CHECKS",
    "AnswerCheck",
    "CellEntry",
    "Change",
    "CheckChange",
    "CheckEntry",
    "CheckResult",
    "CheckSettings",
    "Counts",
    "Criterion",
    "CriterionEntry",
    "CriterionResult",
    "CriterionVerdict",
    "Diff",
    "EvalCheck",
    "EvalError",
    "ExpectedArgs",
    "Judge",
    "JudgeEntry",
    "JudgeRecord",
    "JudgeSummaryEntry",
    "JudgeTotal",
    "Judgment",
    "Need",
    "Outcome",
    "OutcomeDiff",
    "Repetition",
    "ResolvedRubric",
    "Rubric",
    "RubricEntry",
    "RubricOrigin",
    "RubricScore",
    "RunEntry",
    "RunRecord",
    "RunReport",
    "Runner",
    "ScoreEntry",
    "SkipCheck",
    "Subject",
    "Suite",
    "SuiteFile",
    "Summary",
    "Task",
    "TraceEntry",
    "TraceResult",
    "Verdict",
    "Where",
    "build_run_report",
    "check_traces",
    "diff_reports",
    "eval_check",
    "expand_trace_paths",
    "fail_unscored",
    "format_diff",
    "format_diff_markdown",
    "format_junit",
    "format_prompt_result",
    "format_run_report",
    "format_results",
    "judge_totals",
    "load_suite",
    "matches",
    "merge_rubric",
    "missing_material",
    "pack_eval_checks",
    "pack_rubrics",
    "read_run_report",
    "replay_task",
    "report_json_schema",
    "report_results",
    "resolve_trace_path",
    "rubric_hash",
    "run_failed",
    "outcomes",
    "run_checks",
    "score_rubric",
    "default_report_path",
    "write_file",
]
