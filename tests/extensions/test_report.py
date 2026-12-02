from pathlib import Path

from mcph.extensions import (
    LoadedPack,
    PackManifest,
    PackReport,
    PackRubric,
    RubricFile,
    format_packs,
    format_verification,
)
from mcph.rules import Rule, Severity

NO_PACKS = (
    "No packs are loaded: add a pack to `extends` in mcph.yaml "
    "(`extends: [builtin:core]` has the rules that ship with mcph)."
)


def rule(rule_id: str, description: str, severity: Severity = Severity.WARN) -> Rule:
    return Rule(rule_id, description, severity, lambda context: [])


def pack(name: str, source: str, *rules: Rule, version="1.0.0", description="") -> LoadedPack:
    manifest = PackManifest(name=name, version=version, description=description)
    return LoadedPack(manifest, source, Path("/packs") / name, tuple(rules))


def rubric_of(rubric_id: str, pack_name: str = "acme", *, criteria: int = 2, threshold: float | None = 0.7, description: str | None = None) -> PackRubric:
    file = RubricFile(
        id=rubric_id,
        description=description,
        threshold=threshold,
        criteria=[{"id": f"c{number}", "question": "Is it?"} for number in range(criteria)],
    )
    return PackRubric(file, pack_name, "1.0.0", f"./packs/{pack_name}", f"{rubric_id}.yaml")


ACME = pack(
    "acme",
    "./packs/acme",
    rule("acme.no_delete", "No tool deletes data.", Severity.ERROR),
    rule("acme.names", "Names are fine."),
    description="Our checks.",
)


# --- the listing ------------------------------------------------------------------------------


def test_each_pack_is_listed_with_its_version_source_description_and_rule_ids():
    other = pack("core", "builtin:core", rule("core.a", "A."), version="2.0.1")

    text = format_packs([ACME, other], config_path=Path("/p/mcph.yaml"))

    assert text.splitlines() == [
        "Packs (from /p/mcph.yaml)",
        "",
        "acme 1.0.0 (./packs/acme)",
        "  Our checks.",
        "  acme.no_delete",
        "  acme.names",
        "",
        "core 2.0.1 (builtin:core)",
        "  core.a",
    ]


def test_a_pack_without_a_description_or_rules_says_so():
    text = format_packs([pack("empty", "./empty")], config_path=Path("/p/mcph.yaml"))

    assert text.splitlines()[2:] == ["empty 1.0.0 (./empty)", "  (no rules)"]


def test_without_any_pack_the_listing_says_how_to_get_some():
    assert format_packs([], config_path=None) == "\n".join(
        ["Packs (no mcph.yaml in the current directory)", "", NO_PACKS]
    )
    assert format_packs([], config_path=Path("/p/mcph.yaml")).splitlines() == [
        "Packs (from /p/mcph.yaml)",
        "",
        NO_PACKS,
    ]


def test_the_packs_are_listed_in_the_order_given():
    other = pack("zeta", "./zeta")

    text = format_packs([other, ACME], config_path=None)

    assert text.index("zeta 1.0.0") < text.index("acme 1.0.0")


# --- the verification -------------------------------------------------------------------------


def test_a_valid_pack_is_listed_with_its_rules_severities_and_descriptions():
    text = format_verification(PackReport(ACME, ()), path="./packs/acme")

    assert text.splitlines() == [
        "acme 1.0.0: valid, 2 rules",
        "  acme.no_delete  error  No tool deletes data.",
        "  acme.names      warn   Names are fine.",
    ]


def test_a_valid_pack_with_one_rule_or_none_uses_the_right_plural():
    one = format_verification(PackReport(pack("a", "x", rule("a.r", "R.")), ()), path=".")
    none = format_verification(PackReport(pack("a", "x"), ()), path=".")

    assert one.splitlines()[0] == "a 1.0.0: valid, 1 rule"
    assert none == "a 1.0.0: valid, 0 rules"


def test_problems_are_listed_under_the_path_one_each():
    report = PackReport(ACME, ("first problem", "second problem"))

    assert format_verification(report, path="./packs/acme").splitlines() == [
        "./packs/acme: 2 problems",
        "  first problem",
        "  second problem",
    ]


def test_a_single_problem_uses_the_singular_and_multi_line_problems_stay_indented():
    report = PackReport(None, ("invalid pack manifest /p/mcph-pack.yaml:\n  name: Field required",))

    assert format_verification(report, path=".").splitlines() == [
        ".: 1 problem",
        "  invalid pack manifest /p/mcph-pack.yaml:",
        "    name: Field required",
    ]


# --- the rubrics ----------------------------------------------------------------------------------------------------------------


def test_the_rubrics_of_a_pack_are_listed_under_its_rules_and_each_under_its_own_pack():
    other = pack("core", "builtin:core", rule("core.a", "A."), version="2.0.1")
    rubrics = [rubric_of("acme.honest"), rubric_of("core.tone", "core"), rubric_of("acme.terse")]

    text = format_packs([ACME, other], config_path=Path("/p/mcph.yaml"), rubrics=rubrics)

    assert text.splitlines() == [
        "Packs (from /p/mcph.yaml)",
        "",
        "acme 1.0.0 (./packs/acme)",
        "  Our checks.",
        "  acme.no_delete",
        "  acme.names",
        "  rubric acme.honest",
        "  rubric acme.terse",
        "",
        "core 2.0.1 (builtin:core)",
        "  core.a",
        "  rubric core.tone",
    ]


def test_a_pack_that_has_rubrics_and_no_rules_is_not_said_to_have_nothing():
    text = format_packs([pack("lone", "./lone")], config_path=None, rubrics=[rubric_of("lone.honest", "lone")])

    assert text.splitlines()[2:] == ["lone 1.0.0 (./lone)", "  rubric lone.honest"]


def test_a_pack_with_neither_rules_nor_rubrics_still_says_so():
    text = format_packs([pack("empty", "./empty")], config_path=None, rubrics=[rubric_of("acme.honest")])

    assert text.splitlines()[2:] == ["empty 1.0.0 (./empty)", "  (no rules)"]


def test_a_listing_without_rubrics_is_what_it_was():
    assert format_packs([ACME], config_path=None) == format_packs([ACME], config_path=None, rubrics=[])


def test_a_valid_pack_with_rubrics_counts_them_and_describes_each_one():
    report = PackReport(
        ACME,
        (),
        (
            rubric_of("acme.honest", description="Honest about failures."),
            rubric_of("acme.session_hygiene", criteria=1, threshold=None),
        ),
    )

    assert format_verification(report, path="./packs/acme").splitlines() == [
        "acme 1.0.0: valid, 2 rules, 2 rubrics",
        "  acme.no_delete  error  No tool deletes data.",
        "  acme.names      warn   Names are fine.",
        "  rubric acme.honest           2 criteria, threshold 0.7  Honest about failures.",
        "  rubric acme.session_hygiene  1 criterion, no threshold",
    ]


def test_a_valid_pack_with_one_rubric_and_no_rule_uses_the_right_plural():
    report = PackReport(pack("lone", "x"), (), (rubric_of("lone.honest", "lone", threshold=0.5),))

    assert format_verification(report, path=".").splitlines() == [
        "lone 1.0.0: valid, 0 rules, 1 rubric",
        "  rubric lone.honest  2 criteria, threshold 0.5",
    ]


def test_a_pack_without_rubrics_is_verified_as_before():
    assert format_verification(PackReport(ACME, (), ()), path=".") == format_verification(PackReport(ACME, ()), path=".")
    assert "rubric" not in format_verification(PackReport(ACME, ()), path=".")


def test_the_problems_of_a_pack_are_listed_without_its_rubrics():
    report = PackReport(ACME, ("a problem",), (rubric_of("acme.honest"),))

    assert format_verification(report, path="./packs/acme").splitlines() == ["./packs/acme: 1 problem", "  a problem"]
