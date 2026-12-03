"""The answers that judges gave, kept so that the same question is not asked twice."""

import json
import stat

import pytest

from mcph.eval import CriterionVerdict, Judge, Judgment
from mcph.eval.judge_cache import CACHE_DIR, JudgeCache, Kept, cache_key

MET, NOT_MET = CriterionVerdict.MET, CriterionVerdict.NOT_MET
CLAUDE = Judge(preset="claude", model="sonnet")
KEPT = Kept({"a": Judgment(MET, "it holds"), "b": Judgment(NOT_MET, "it does not")}, "claude-sonnet-5-5")
KEY = cache_key("d" * 64, CLAUDE, 0)


@pytest.fixture
def cache(tmp_path) -> JudgeCache:
    return JudgeCache(tmp_path / ".mcph" / "judge")


def file_of(cache: JudgeCache, key: str = KEY):
    return cache.directory / key[:2] / f"{key}.json"


# --- the key ----------------------------------------------------------------------------------------------------------------


def test_the_key_is_a_hash_that_the_same_question_to_the_same_judge_always_makes():
    assert cache_key("d" * 64, CLAUDE, 0) == cache_key("d" * 64, Judge(preset="claude", model="sonnet"), 0)
    assert len(KEY) == 64 and int(KEY, 16) >= 0


@pytest.mark.parametrize(
    "other",
    [
        cache_key("e" * 64, CLAUDE, 0),  # asked another question
        cache_key("d" * 64, CLAUDE, 1),  # the second of the samples
        cache_key("d" * 64, Judge(preset="claude", model="haiku"), 0),  # asked another model
        cache_key("d" * 64, Judge(preset="claude"), 0),  # the default model
        cache_key("d" * 64, Judge(preset="codex", model="sonnet"), 0),  # another program
        cache_key("d" * 64, Judge(command=["my-judge"]), 0),
    ],
)
def test_the_key_changes_with_what_was_asked_who_was_asked_and_which_sample_it_is(other):
    assert other != KEY


def test_a_command_is_part_of_who_was_asked():
    one = cache_key("d" * 64, Judge(command=["my-judge", "--fast"]), 0)
    two = cache_key("d" * 64, Judge(command=["my-judge", "--slow"]), 0)

    assert one != two


def test_what_does_not_change_the_answer_does_not_change_the_key():
    patient = Judge(preset="claude", model="sonnet", timeout=999, concurrency=1, samples=5, max_budget_usd=9, max_result_chars=5)

    assert cache_key("d" * 64, patient, 0) == KEY


# --- keeping and finding ----------------------------------------------------------------------------------------------------


def test_an_answer_that_was_kept_is_found_with_its_verdicts_its_evidence_and_its_model(cache):
    cache.put(KEY, KEPT)

    assert cache.get(KEY, ["a", "b"]) == KEPT


def test_nothing_is_found_where_nothing_was_kept(cache):
    assert cache.get(KEY, ["a", "b"]) is None


def test_an_answer_is_kept_in_a_file_of_its_own_in_a_directory_of_the_first_two_letters_of_its_key(cache):
    cache.put(KEY, KEPT)

    assert file_of(cache).is_file()
    assert file_of(cache).parent.name == KEY[:2]


def test_the_file_is_json_with_a_format_and_a_line_for_each_criterion(cache):
    cache.put(KEY, KEPT)

    data = json.loads(file_of(cache).read_text(encoding="utf-8"))

    assert data == {
        "format": 1,
        "model": "claude-sonnet-5-5",
        "criteria": [
            {"id": "a", "verdict": "met", "evidence": "it holds"},
            {"id": "b", "verdict": "not_met", "evidence": "it does not"},
        ],
    }


def test_the_file_can_be_read_by_its_owner_only(cache):
    cache.put(KEY, KEPT)

    assert stat.S_IMODE(file_of(cache).stat().st_mode) == 0o600


def test_the_directory_is_ignored_by_version_control_like_the_traces(cache):
    cache.put(KEY, KEPT)

    assert (cache.directory.parent / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_evidence_that_is_not_ascii_is_kept_as_it_is(cache):
    kept = Kept({"a": Judgment(MET, "Zoë said “ok”")}, None)
    cache.put(KEY, kept)

    assert "Zoë said “ok”" in file_of(cache).read_text(encoding="utf-8")
    assert cache.get(KEY, ["a"]) == kept


def test_an_answer_that_gave_no_model_is_found_without_one(cache):
    cache.put(KEY, Kept({"a": Judgment(MET, "")}, None))

    found = cache.get(KEY, ["a"])

    assert found is not None and found.model is None


def test_keeping_an_answer_again_replaces_it(cache):
    cache.put(KEY, KEPT)
    cache.put(KEY, Kept({"a": Judgment(NOT_MET, "short")}, None))

    assert cache.get(KEY, ["a"]) == Kept({"a": Judgment(NOT_MET, "short")}, None)
    assert json.loads(file_of(cache).read_text(encoding="utf-8"))["criteria"] == [{"id": "a", "verdict": "not_met", "evidence": "short"}]


def test_a_directory_that_cannot_be_written_is_no_reason_to_stop(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the directory should be")

    JudgeCache(blocked / "judge").put(KEY, KEPT)  # raises nothing

    assert blocked.read_text() == "a file where the directory should be"


def test_a_directory_of_the_answers_that_is_not_under_a_mcph_directory_gets_no_ignore_file(tmp_path):
    cache = JudgeCache(tmp_path / "elsewhere")

    cache.put(KEY, KEPT)

    assert cache.get(KEY, ["a", "b"]) == KEPT
    assert not list(tmp_path.rglob(".gitignore"))


def test_the_default_place_is_next_to_the_traces():
    assert CACHE_DIR.parts == (".mcph", "judge")


# --- what is not an answer --------------------------------------------------------------------------------------------------


def damaged(cache: JudgeCache, content: str) -> None:
    path = file_of(cache)
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not json",
        "[]",
        '"met"',
        "{}",
        '{"format": 2, "model": null, "criteria": []}',  # another format of the file
        '{"format": 1, "model": null}',
        '{"format": 1, "model": null, "criteria": "met"}',
        '{"format": 1, "model": null, "criteria": [{"id": "a", "verdict": "maybe", "evidence": ""}, {"id": "b", "verdict": "met", "evidence": ""}]}',
        '{"format": 1, "model": null, "criteria": [{"id": "a", "verdict": "met", "evidence": ""}]}',  # b is missing
        '{"format": 1, "model": null, "criteria": [{"id": "a", "verdict": "met", "evidence": ""}, {"id": "b", "verdict": "met", "evidence": ""}, {"id": "c", "verdict": "met", "evidence": ""}]}',
    ],
)
def test_a_file_that_is_damaged_or_does_not_fit_what_is_asked_is_no_answer(cache, content):
    damaged(cache, content)

    assert cache.get(KEY, ["a", "b"]) is None


def test_a_file_that_is_not_text_is_no_answer(cache):
    path = file_of(cache)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00")

    assert cache.get(KEY, ["a", "b"]) is None


def test_an_answer_for_other_criteria_than_those_asked_now_is_no_answer(cache):
    cache.put(KEY, KEPT)

    assert cache.get(KEY, ["a", "c"]) is None
    assert cache.get(KEY, ["a"]) is None


def test_a_model_that_is_not_text_is_dropped_and_the_answer_is_still_used(cache):
    damaged(cache, '{"format": 1, "model": 7, "criteria": [{"id": "a", "verdict": "met", "evidence": "x"}]}')

    assert cache.get(KEY, ["a"]) == Kept({"a": Judgment(MET, "x")}, None)
