"""How a rubric is judged, as ``mcph.yaml`` says it: a preset or a command, and what each may have."""

import pytest
from pydantic import ValidationError

from mcph.eval import Judge


def problem_with(**fields) -> str:
    with pytest.raises(ValidationError) as caught:
        Judge(**fields)
    return str(caught.value)


# --- a preset or a command --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("preset", ["claude", "codex"])
def test_a_preset_is_a_judge(preset):
    judge = Judge(preset=preset)

    assert (judge.preset, judge.command, judge.model) == (preset, None, None)


def test_a_command_is_a_judge():
    assert Judge(command=["my-judge", "--fast"]).command == ["my-judge", "--fast"]


def test_a_judge_that_is_neither_a_preset_nor_a_command_is_refused():
    assert "give either a `preset`" in problem_with(model="sonnet") and "or a `command`" in problem_with(model="sonnet")


def test_a_judge_that_is_both_is_refused():
    assert "give either a `preset`" in problem_with(preset="claude", command=["my-judge"])


def test_a_preset_that_is_unknown_is_refused():
    assert "preset" in problem_with(preset="gemini")


# --- HTTP and Batch API presets ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("preset", ["openai", "anthropic", "ollama"])
def test_http_api_presets_are_judges(preset):
    judge = Judge(preset=preset, model="m")
    assert judge.preset == preset
    assert judge.kind == preset
    assert judge.takes_a_model


def test_http_api_presets_accept_url_api_key_and_batch():
    judge = Judge(
        preset="openai",
        model="gpt-4o",
        url="https://api.openai.com/v1",
        api_key="${OPENAI_API_KEY}",
        batch=True,
    )
    assert judge.url == "https://api.openai.com/v1"
    assert judge.api_key == "${OPENAI_API_KEY}"
    assert judge.batch is True


def test_ollama_batch_is_refused():
    assert "preset: ollama does not support batch APIs" in problem_with(preset="ollama", model="llama3.2", batch=True)


def test_api_key_must_be_an_env_reference():
    assert "must come from an environment variable" in problem_with(preset="openai", api_key="sk-plaintext-key")


def test_api_key_reference_syntax_is_validated():
    assert "not a variable reference" in problem_with(preset="openai", api_key="${BAD NAME}")


@pytest.mark.parametrize("bad_url", ["ftp://example.com", "not-a-url", "http://"])
def test_url_must_be_valid_http_or_https(bad_url):
    assert "must be an http:// or https:// URL" in problem_with(preset="openai", url=bad_url)


def test_url_and_api_key_and_batch_are_rejected_for_cli_and_command():
    for f in ({"url": "http://x"}, {"api_key": "${KEY}"}, {"batch": True}):
        assert "only for API presets" in problem_with(preset="claude", **f)
        assert "only for API presets" in problem_with(preset="codex", **f)
        assert "only for API presets" in problem_with(command=["my-cmd"], **f)


def test_budget_is_refused_for_http_presets():
    for preset in ("openai", "anthropic", "ollama"):
        assert "max_budget_usd: only for `preset: claude`" in problem_with(preset=preset, max_budget_usd=0.5)


def test_a_key_that_is_not_known_is_an_error():
    assert "Extra inputs are not permitted" in problem_with(preset="claude", temperature=0)


@pytest.mark.parametrize("command", [[], [""]])
def test_a_command_starts_with_the_program_to_run(command):
    assert "a `command` starts with the program to run" in problem_with(command=command)


# --- what it is told to do --------------------------------------------------------------------------------------------------


def test_the_defaults_are_one_answer_for_each_judgment_four_at_a_time_and_two_minutes():
    judge = Judge(preset="claude")

    assert (judge.samples, judge.concurrency, judge.timeout) == (1, 4, 120.0)
    assert (judge.max_budget_usd, judge.max_result_chars) == (0.5, 2000)


@pytest.mark.parametrize(
    "field", ["timeout", "samples", "concurrency", "max_budget_usd", "max_result_chars"]
)
@pytest.mark.parametrize("value", [0, -1])
def test_a_number_of_a_judge_that_is_not_positive_is_refused(field, value):
    assert field in problem_with(preset="claude", **{field: value})


def test_a_model_is_not_empty():
    assert "model" in problem_with(preset="claude", model="")


def test_the_budget_is_for_claude_only_and_the_others_have_the_timeout():
    for fields in ({"preset": "codex"}, {"command": ["my-judge"]}):
        assert "max_budget_usd: only for `preset: claude`" in problem_with(max_budget_usd=0.2, **fields)
    assert Judge(preset="claude", max_budget_usd=0.2).max_budget_usd == 0.2


# --- what a command may have ------------------------------------------------------------------------------------------------


def test_a_model_of_a_command_that_never_uses_it_is_refused_because_it_could_not_reach_the_judge():
    message = problem_with(command=["my-judge"], model="small")

    assert "the `command` never uses {model}" in message


def test_a_command_that_has_the_placeholder_takes_a_model():
    judge = Judge(command=["my-judge", "--model={model}"], model="small")

    assert judge.takes_a_model and judge.model == "small"


def test_a_command_that_has_the_placeholder_may_be_given_no_model_here():
    """check_installed refuses it before anything is run (a placeholder with nothing to put in it)."""
    assert Judge(command=["my-judge", "{model}"]).model is None


def test_the_kind_is_the_preset_or_command():
    assert [Judge(preset="claude").kind, Judge(preset="codex").kind, Judge(command=["x"]).kind] == ["claude", "codex", "command"]


def test_a_preset_takes_a_model_and_a_command_only_when_it_has_the_placeholder():
    assert Judge(preset="codex").takes_a_model
    assert Judge(command=["x", "{model}"]).takes_a_model
    assert not Judge(command=["x"]).takes_a_model


# --- the sandbox of a judge -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        ["claude", "-p"],
        ["/usr/local/bin/claude", "-p"],
        ["claude.exe", "-p"],
        ["npx", "claude", "-p"],
        ["env", "X=1", "claude", "-p"],
        ["sh", "-c", "claude -p --model sonnet"],
    ],
)
def test_a_command_that_runs_claude_without_strict_mcp_config_is_refused(command):
    message = problem_with(command=command)

    assert "runs `claude` without --strict-mcp-config" in message
    assert "`preset: claude`" in message


def test_claude_with_strict_mcp_config_is_allowed_as_a_command():
    assert Judge(command=["claude", "-p", "--strict-mcp-config", "--tools", ""]).kind == "command"


@pytest.mark.parametrize("command", [["codex", "exec", "-"], ["npx", "codex", "exec"], ["sh", "-c", "codex exec -"]])
def test_a_command_that_runs_codex_without_ignore_user_config_is_refused(command):
    message = problem_with(command=command)

    assert "runs `codex` without --ignore-user-config" in message
    assert "`preset: codex`" in message


def test_codex_with_ignore_user_config_is_allowed_as_a_command():
    assert Judge(command=["codex", "exec", "--ignore-user-config", "-"]).kind == "command"


def test_the_refusal_names_the_docs_where_the_other_flags_are():
    assert "/evals/judges/#a-judge-has-no-tools" in problem_with(command=["claude"])
    assert "/evals/judges/#a-judge-has-no-tools" in problem_with(command=["codex"])
