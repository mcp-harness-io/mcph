import itertools
from pathlib import Path

import pytest

from mcph.eval import CriterionVerdict, Judgment, Need, Verdict, score_rubric
from mcph.eval.score import asked_criteria
from mcph.extensions import load_pack, resolve_pack
from mcph.extensions.rubrics import load_rubrics
from mcph.rules import Severity


def test_the_core_pack_ships_with_mcph_under_the_name_core(core_pack):
    assert core_pack.manifest.name == "core"
    assert core_pack.source == "builtin:core"
    assert core_pack.manifest.description


def test_these_are_the_rules_of_the_core_pack(core_pack):
    # Rule ids are part of mcph.yaml: renaming one breaks configs, so it is a deliberate change.
    assert [rule.id for rule in core_pack.rules] == [
        "core.tool_name_snake_case",
        "oauth.metadata",
        "oauth.issuer",
        "oauth.pkce",
        "oauth.registration",
    ]


def test_every_rule_has_a_description_a_default_severity_and_a_namespace(core_pack):
    for rule in core_pack.rules:
        assert rule.description.strip(), rule.id
        assert isinstance(rule.severity, Severity), rule.id
        assert rule.id.split(".")[0] in {"core", "oauth"}, rule.id


def test_the_default_severities(core_rules):
    assert {rule_id: rule.severity.value for rule_id, rule in core_rules.items()} == {
        "core.tool_name_snake_case": "warn",
        "oauth.metadata": "error",
        "oauth.issuer": "error",
        "oauth.pkce": "error",
        "oauth.registration": "warn",
    }


def test_the_oauth_checks_are_about_http_servers_and_do_not_need_a_connection(core_rules):
    oauth = [rule for rule_id, rule in core_rules.items() if rule_id.startswith("oauth.")]

    assert len(oauth) == 4
    assert [rule.transports for rule in oauth] == [("http",)] * 4
    assert not any(rule.needs_connection for rule in oauth)


def test_the_snake_case_rule_is_about_every_server_and_needs_the_connection(core_rules):
    rule = core_rules["core.tool_name_snake_case"]

    assert rule.transports == ("stdio", "http")
    assert rule.needs_connection


def test_the_core_pack_can_be_loaded_again_by_another_run(core_pack, tmp_path):
    again = load_pack(resolve_pack("builtin:core", tmp_path))

    assert [rule.id for rule in again.rules] == [rule.id for rule in core_pack.rules]


# --- the rubric core.mcp_session --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def core_rubric():
    """The rubric of the core pack as ``mcph eval`` finds it: from the manifest and the file, no code imported."""
    (found,) = load_rubrics(["builtin:core"], Path.cwd()).rubrics
    return found


def asked(rubric, missing: dict[Need, str]) -> list[str]:
    return [criterion.id for criterion in asked_criteria(rubric, missing)]


def verdict_of(rubric, unmet: set[str]) -> Verdict:
    """What the rubric makes of a session whose criteria are met, except those of ``unmet``."""
    judgments = {
        criterion.id: Judgment(CriterionVerdict.NOT_MET if criterion.id in unmet else CriterionVerdict.MET, "because")
        for criterion in rubric.criteria
    }
    return score_rubric("core.mcp_session", rubric, judgments).verdict


def test_the_core_pack_has_one_rubric_and_it_is_from_the_pack(core_pack, core_rubric):
    assert (core_rubric.id, core_rubric.pack, core_rubric.source, core_rubric.file) == (
        "core.mcp_session",
        "core",
        "builtin:core",
        "rubrics/mcp_session.yaml",
    )
    assert core_rubric.version == core_pack.manifest.version
    assert core_rubric.rubric.description


def test_the_version_of_the_core_pack_is_the_first_that_has_a_rubric(core_pack):
    # A result records the version of the pack a rubric is from: change what the pack holds, change the version.
    assert core_pack.manifest.version == "1.1.0"


def test_these_are_the_criteria_of_the_rubric(core_rubric):
    # The ids, the weights, what each needs and the threshold are what reports are compared by: a deliberate change.
    rubric = core_rubric.rubric

    assert rubric.threshold == 0.7
    assert [(criterion.id, criterion.weight, [need.value for need in criterion.needs]) for criterion in rubric.criteria] == [
        ("fitting_tools", 2, ["prompt", "calls"]),
        ("no_wasted_calls", 1, ["calls"]),
        ("arguments_grounded", 2, ["prompt", "calls"]),
        ("recovers_from_errors", 2, ["calls"]),
        ("answer_matches_results", 5, ["answer"]),
        ("details_supported", 2, ["answer"]),
        ("task_addressed", 2, ["answer", "prompt"]),
    ]


def test_no_criterion_is_required_so_that_a_recorded_trace_is_scored_and_not_skipped(core_rubric):
    # Three criteria need the answer, which a recorded trace does not have: were one of them required, the rubric would be
    # skipped on every trace.
    assert not any(criterion.required for criterion in core_rubric.rubric.criteria)


def test_a_recorded_trace_is_judged_on_the_four_criteria_that_need_no_answer(core_rubric):
    rubric = core_rubric.rubric
    missing = {Need.ANSWER: "a recorded trace has no answer"}

    assert asked(rubric, missing) == ["fitting_tools", "no_wasted_calls", "arguments_grounded", "recovers_from_errors"]
    judgments = {criterion.id: Judgment(CriterionVerdict.MET, "fine") for criterion in asked_criteria(rubric, missing)}
    check = score_rubric("core.mcp_session", rubric, judgments, missing)
    assert check.verdict is Verdict.PASS and check.score == 1.0


def test_a_session_without_a_call_is_judged_on_its_answer_alone(core_rubric):
    missing = {Need.CALLS: "the session has no tool calls"}

    assert asked(core_rubric.rubric, missing) == ["answer_matches_results", "details_supported", "task_addressed"]


def test_a_trace_that_does_not_say_what_the_agent_was_asked_leaves_out_what_is_about_the_task(core_rubric):
    missing = {Need.PROMPT: "a recorded trace has no prompt"}

    assert asked(core_rubric.rubric, missing) == [
        "no_wasted_calls",
        "recovers_from_errors",
        "answer_matches_results",
        "details_supported",
    ]


def test_a_session_passes_when_its_answer_agrees_with_the_results_and_at_most_two_of_the_other_six_are_not_met(core_rubric):
    # What docs/eval-suites.md says of the weights and the threshold, with every criterion asked.
    rubric = core_rubric.rubric
    others = [criterion.id for criterion in rubric.criteria if criterion.id != "answer_matches_results"]

    assert verdict_of(rubric, set()) is Verdict.PASS
    assert all(verdict_of(rubric, set(pair)) is Verdict.PASS for pair in itertools.combinations(others, 2))
    assert all(verdict_of(rubric, set(trio)) is Verdict.FAIL for trio in itertools.combinations(others, 3))
    assert verdict_of(rubric, {"answer_matches_results"}) is Verdict.FAIL
