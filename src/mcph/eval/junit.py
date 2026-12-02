"""The results of ``mcph eval`` as JUnit XML, for the test reports of CI.

A ``testsuite`` for each trace and a ``testcase`` for each check that ran or was skipped, a rubric included (with
its score as a property). A check that is off is not listed: it was not meant to run. For a trace that mcph made
with an agent, the answer of the agent is the output of the suite and the end of its standard error the error
output.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC
from xml.etree import ElementTree as ET

from mcph.eval.checks import CheckResult, Verdict
from mcph.eval.run import TraceResult

# What XML 1.0 can hold. Tool output can have anything else (an escape sequence, a NUL, half of a
# surrogate pair), and a file with it does not parse.
_NOT_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def format_junit(results: Sequence[TraceResult]) -> str:
    """The XML for the traces that were checked."""
    root = ET.Element("testsuites", name="mcph eval")
    suites = [_suite(result) for result in results]
    root.extend(suites)
    for attribute in ("tests", "failures", "skipped"):
        root.set(attribute, str(sum(int(suite.get(attribute, "0")) for suite in suites)))
    root.set("errors", "0")
    root.set("time", f"{sum(float(suite.get('time', '0')) for suite in suites):.3f}")
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _suite(result: TraceResult) -> ET.Element:
    listed = [check for check in result.checks if check.verdict is not Verdict.OFF]
    suite = ET.Element(
        "testsuite",
        name=_safe(result.path),
        tests=str(len(listed)),
        failures=str(sum(1 for check in listed if check.verdict is Verdict.FAIL)),
        errors="0",
        skipped=str(sum(1 for check in listed if check.verdict is Verdict.SKIPPED)),
        time=f"{result.duration_ms / 1000:.3f}",
        timestamp=result.started.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    properties = ET.SubElement(suite, "properties")
    ET.SubElement(properties, "property", name="session_id", value=_safe(result.session_id))
    if result.suite:
        ET.SubElement(properties, "property", name="suite", value=_safe(result.suite))
    if result.task:
        ET.SubElement(properties, "property", name="task", value=_safe(result.task))
    if result.repetition is not None:
        ET.SubElement(properties, "property", name="repeat", value=str(result.repetition.index))
    if result.cell is not None:
        for name, value in (("cell", result.cell.id), ("runner", result.cell.runner), ("model", result.cell.model), ("target", result.cell.target)):
            if value:
                ET.SubElement(properties, "property", name=name, value=_safe(value))
    suite.extend(_case(result, check) for check in listed)
    if result.run is not None:  # the answer of the agent is what the run printed; the rest of the output is its stderr
        if result.run.answer:
            ET.SubElement(suite, "system-out").text = _safe(result.run.answer)
        if result.run.stderr_tail:
            ET.SubElement(suite, "system-err").text = _safe(result.run.stderr_tail)
    return suite


def _case(result: TraceResult, check: CheckResult) -> ET.Element:
    case = ET.Element("testcase", classname=_safe(result.task or "session"), name=_safe(check.id), time="0")
    if check.score is not None:  # a rubric: its score, for the dashboards that chart it
        properties = ET.SubElement(case, "properties")
        ET.SubElement(properties, "property", name="score", value=f"{check.score:.4f}")
    if check.verdict is Verdict.FAIL:
        problems = [_safe(problem) for problem in check.problems]
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        failure = ET.SubElement(case, "failure", message=problems[0] + more, type="CheckFailed")
        failure.text = "\n".join(problems)
    elif check.verdict is Verdict.SKIPPED:
        ET.SubElement(case, "skipped", message=_safe(check.reason))
    return case


def _safe(text: str) -> str:
    return _NOT_XML.sub("\ufffd", text)
