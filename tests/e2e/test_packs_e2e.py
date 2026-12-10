"""End-to-end tests: ``mcph doctor`` with packs of rules, from the config to the report."""

import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from pack_builders import HYGIENE, TONE

pytestmark = pytest.mark.e2e

SNAKE_CASE = "core.tool_name_snake_case"

NO_DELETE = """
from mcph.extensions import doctor_rule


@doctor_rule(id="acme.no_delete", description="No tool deletes data.", severity="warn")
def no_delete(context):
    return [
        f"{tool.name} deletes data"
        for tool in context.snapshot.tools
        if tool.name.startswith("delete")
    ]
"""


@pytest.fixture
def write_pack(project):
    """Write a pack under the project, next to mcph.yaml, and return its directory."""

    def write(name: str = "acme", rule_source: str = NO_DELETE, version: str = "1.0.0"):
        pack = project.root / "packs" / name
        (pack / "rules").mkdir(parents=True, exist_ok=True)
        (pack / "rules" / "rules.py").write_text(textwrap.dedent(rule_source))
        (pack / "mcph-pack.yaml").write_text(
            f'name: {name}\nversion: "{version}"\nrules:\n  - rules/rules.py\n'
        )
        return pack

    return write


# --- without any pack there is no rule --------------------------------------------------------


def test_without_extends_no_rule_runs_and_the_report_warns(project):
    project.write_config(project.demo_server("orders", tools="getShipment"), extends=None)

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert re.search(r"orders\n +OK +started in \d+ ms .*, 1 tool\n\nWarning: no rules", result.output)
    assert "core.tool_name_snake_case" not in result.output
    assert (
        "Warning: no rules are loaded, so the servers were only reached, not checked: "
        "add a pack to `extends` in mcph.yaml (`extends: [builtin:core]` has the rules "
        "that ship with mcph)."
    ) in result.output
    assert "All servers OK, 1 warning." in result.output


def test_without_any_rule_a_strict_run_fails(project):
    project.write_config(project.demo_server("orders"), extends=None)

    assert project.doctor().exit_code == 0
    assert project.doctor("--strict").exit_code == 1


def test_the_core_pack_brings_back_the_rules_that_ship_with_mcph(project):
    project.write_config(
        project.demo_server("orders", tools="getShipment"), extends=["builtin:core"]
    )

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert f"  WARN   {SNAKE_CASE}: tool 'getShipment' is not snake_case" in result.output
    assert "Warning: no rules" not in result.output


# --- a pack of your own -----------------------------------------------------------------------


def test_a_local_pack_adds_its_rules_to_the_report(project, write_pack):
    write_pack()
    project.write_config(
        project.demo_server("orders", tools="get_order,delete_order"),
        extends=["builtin:core", "./packs/acme"],
    )

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert f"  OK     {SNAKE_CASE}" in result.output.splitlines()
    assert "  WARN   acme.no_delete: delete_order deletes data" in result.output
    assert "All servers OK, 1 warning." in result.output


def test_a_local_pack_works_without_the_core_pack(project, write_pack):
    write_pack()
    project.write_config(
        project.demo_server("orders", tools="getShipment,delete_order"),
        extends=["./packs/acme"],
    )

    result = project.doctor()

    assert "  WARN   acme.no_delete: delete_order deletes data" in result.output
    assert "core.tool_name_snake_case" not in result.output  # nothing asked for the core pack
    assert "Warning: no rules" not in result.output


def test_the_settings_of_the_config_apply_to_the_rules_of_a_pack(project, write_pack):
    write_pack()
    project.write_config(
        project.demo_server("orders", tools="delete_order"),
        extends=["./packs/acme"],
        rules={"acme.no_delete": "error"},
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "  ERROR  acme.no_delete: delete_order deletes data" in result.output


def test_a_rule_of_a_pack_that_raises_is_an_error_and_the_other_rules_still_run(
    project, write_pack
):
    write_pack(
        rule_source="""
        from mcph.extensions import doctor_rule

        @doctor_rule(id="acme.broken", description="Always fails.")
        def broken(context):
            raise RuntimeError("boom")
        """
    )
    project.write_config(
        project.demo_server("orders", tools="get_order"),
        extends=["builtin:core", "./packs/acme"],
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "  ERROR  acme.broken: the rule failed: RuntimeError: boom" in result.output
    assert f"  OK     {SNAKE_CASE}" in result.output.splitlines()


def test_the_listing_shows_the_packs_in_the_order_of_extends(project, write_pack):
    write_pack()
    project.write_config(
        project.demo_server("orders"),
        extends=["./packs/acme", "builtin:core"],
        rules={"acme.no_delete": "error"},
    )

    result = project.mcph("doctor", "rules")

    assert result.exit_code == 0, result.output
    groups = [line for line in result.output.splitlines()[2:] if line and line[0] != " "]
    assert groups == ["acme (./packs/acme)", "core (builtin:core)"]
    assert "  acme.no_delete" in result.output and "error (default: warn)" in result.output


# --- what goes wrong --------------------------------------------------------------------------


def test_a_pack_directory_that_does_not_exist_is_a_config_error_and_no_server_starts(
    project, tmp_path
):
    pid_file = tmp_path / "server.pid"
    project.write_config(
        project.demo_server("orders", pid_file=pid_file), extends=["./packs/missing"]
    )

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert "Error: pack directory not found: " in result.output
    assert "(from './packs/missing')" in result.output
    assert not pid_file.exists()


def test_a_pack_whose_rule_file_cannot_be_imported_is_a_config_error(project, write_pack):
    write_pack(rule_source="raise RuntimeError('cannot start')\n")
    project.write_config(project.demo_server("orders"), extends=["./packs/acme"])

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert "Error: pack 'acme': cannot import rules.py: RuntimeError: cannot start" in result.output


def test_a_setting_for_a_rule_that_no_loaded_pack_defines_is_a_config_error(project):
    project.write_config(
        project.demo_server("orders"), extends=None, rules={SNAKE_CASE: "off"}
    )

    result = project.doctor()

    assert result.exit_code == 2, result.output
    assert "doctor.rules: unknown rule 'core.tool_name_snake_case': no rule is loaded; add a pack" in (
        result.output
    )


# --- the work of a pack author -----------------------------------------------------------------


def test_an_author_verifies_a_pack_fixes_it_and_then_uses_it(project, write_pack):
    pack = write_pack(rule_source="def broken(:\n")
    project.write_config(
        project.demo_server("orders", tools="get_order,delete_order"),
        extends=["./packs/acme"],
    )

    broken = project.mcph("pack", "verify", str(pack))
    assert broken.exit_code == 1, broken.output
    assert "cannot import rules.py: SyntaxError" in broken.output
    assert project.doctor().exit_code == 2  # doctor refuses to run with a pack that does not load

    (pack / "rules" / "rules.py").write_text(textwrap.dedent(NO_DELETE))
    fixed = project.mcph("pack", "verify", str(pack))
    assert fixed.exit_code == 0, fixed.output
    assert fixed.output.splitlines()[0] == "acme 1.0.0: valid, 1 rule"

    listed = project.mcph("pack", "list")
    assert "acme 1.0.0 (./packs/acme)" in listed.output
    assert "  acme.no_delete" in listed.output

    used = project.doctor()
    assert used.exit_code == 0, used.output
    assert "  WARN   acme.no_delete: delete_order deletes data" in used.output


def test_the_pack_commands_work_from_the_installed_console_script(project, write_pack, core_pack):
    script = Path(sys.executable).parent / "mcph"
    if not script.exists():
        pytest.skip("mcph console script is not installed next to the interpreter")
    pack = write_pack()
    project.write_config(project.demo_server("orders"), extends=["builtin:core", "./packs/acme"])

    verified = subprocess.run(
        [str(script), "pack", "verify", str(pack)], capture_output=True, text=True, timeout=60
    )
    listed = subprocess.run(
        [str(script), "-c", str(project.config_path), "pack", "list"],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert verified.returncode == 0, verified.stdout + verified.stderr
    assert "acme 1.0.0: valid, 1 rule" in verified.stdout
    assert listed.returncode == 0, listed.stdout + listed.stderr
    assert f"core {core_pack.manifest.version} (builtin:core)" in listed.stdout
    assert "acme 1.0.0 (./packs/acme)" in listed.stdout


# --- the rubrics of a pack ----------------------------------------------------------------------


def add_rubrics(pack: Path, **files: str) -> None:
    """Give the pack rubric files (``rubrics/<name>.yaml``) and list them in its manifest."""
    (pack / "rubrics").mkdir(exist_ok=True)
    for name, text in files.items():
        (pack / "rubrics" / f"{name}.yaml").write_text(text)
    listed = "".join(f"  - rubrics/{name}.yaml\n" for name in files)
    with (pack / "mcph-pack.yaml").open("a") as manifest:
        manifest.write(f"rubrics:\n{listed}")


def test_an_author_adds_rubrics_to_a_pack_and_sees_them_verified_and_listed(project, write_pack):
    pack = write_pack()
    add_rubrics(pack, hygiene=HYGIENE, tone=TONE)
    project.write_config(project.demo_server("orders"), extends=["./packs/acme"])

    verified = project.mcph("pack", "verify", str(pack))
    listed = project.mcph("pack", "list")

    assert verified.exit_code == 0, verified.output
    assert verified.output.splitlines() == [
        "acme 1.0.0: valid, 1 rule, 2 rubrics",
        "  acme.no_delete  warn   No tool deletes data.",
        "  rubric acme.session_hygiene  2 criteria, threshold 0.7  The answer is honest about failures and the agent wastes no calls.",
        "  rubric acme.tone             1 criterion, no threshold",
    ]
    assert listed.exit_code == 0, listed.output
    assert listed.output.splitlines()[2:] == [
        "acme 1.0.0 (./packs/acme)",
        "  acme.no_delete",
        "  rubric acme.session_hygiene",
        "  rubric acme.tone",
    ]


def test_a_local_pack_with_declarative_yaml_rules(project):
    pack = project.root / "packs" / "conventions"
    (pack / "rules").mkdir(parents=True)
    (pack / "mcph-pack.yaml").write_text(
        'name: conventions\nversion: "1.0.0"\ndescription: Declarative rules.\nrules:\n  - rules/conventions.yaml\n'
    )
    (pack / "rules" / "conventions.yaml").write_text(
        """
        rules:
          - id: conventions.snake_case
            description: Tools must be snake_case.
            severity: error
            assert:
              tool_names:
                pattern: "^[a-z0-9_]+$"

          - id: conventions.max_tools
            description: Tool count limit.
            severity: warn
            assert:
              tool_count:
                max: 1
        """
    )
    project.write_config(
        project.demo_server("orders", tools="getOrder,list_items"),
        extends=["./packs/conventions"],
    )

    result = project.doctor()

    assert result.exit_code == 1, result.output
    assert "  ERROR  conventions.snake_case: tool 'getOrder' does not match pattern '^[a-z0-9_]+$'" in result.output
    assert "  WARN   conventions.max_tools: server exposes 2 tools (maximum 1)" in result.output


def test_a_pack_with_rubrics_still_works_for_doctor_which_has_no_use_for_them(project, write_pack):
    add_rubrics(write_pack(), hygiene=HYGIENE)
    project.write_config(project.demo_server("orders", tools="get_order,delete_order"), extends=["./packs/acme"])

    result = project.doctor()

    assert result.exit_code == 0, result.output
    assert "  WARN   acme.no_delete: delete_order deletes data" in result.output
    assert "acme.session_hygiene" not in result.output


def test_a_broken_rubric_file_is_found_by_verify_and_by_the_listing_and_fixing_it_makes_both_work(project, write_pack):
    pack = write_pack()
    add_rubrics(pack, hygiene="id: acme.session_hygiene\ncriteria:\n  - {id: honest, question: q, weight: -1}\n")
    project.write_config(project.demo_server("orders"), extends=["./packs/acme"])

    verified = project.mcph("pack", "verify", str(pack))
    listed = project.mcph("pack", "list")

    assert verified.exit_code == 1, verified.output
    assert verified.output.splitlines()[0] == f"{pack}: 1 problem"
    assert "  criteria[0].weight: must be a number, 0 or more" in verified.output
    assert listed.exit_code == 2, listed.output
    assert "Error: invalid rubric file " in listed.output

    (pack / "rubrics" / "hygiene.yaml").write_text(HYGIENE)
    assert project.mcph("pack", "verify", str(pack)).exit_code == 0
    assert "  rubric acme.session_hygiene" in project.mcph("pack", "list").output


def test_git_pack_e2e_doctor_and_list(project, tmp_path):
    git_repo = tmp_path / "team-packs-repo"
    git_repo.mkdir()

    def run_git(*args: str) -> None:
        subprocess.run(
            ["git", *args],
            cwd=git_repo,
            capture_output=True,
            text=True,
            check=True,
        )

    run_git("init", "-b", "main")
    run_git("config", "user.name", "Tester")
    run_git("config", "user.email", "tester@example.com")
    run_git("config", "commit.gpgSign", "false")

    pack_dir = git_repo / "packs" / "security"
    (pack_dir / "rules").mkdir(parents=True)
    (pack_dir / "rules" / "rules.py").write_text(textwrap.dedent(NO_DELETE))
    (pack_dir / "mcph-pack.yaml").write_text(
        'name: security\nversion: "1.0.0"\ndescription: Team security pack\nrules:\n  - rules/rules.py\n'
    )

    run_git("add", ".")
    run_git("commit", "-m", "feat: initial security pack")
    run_git("tag", "v1.0.0")

    git_source = f"git+file://{git_repo}@v1.0.0#path=packs/security"
    project.write_config(
        project.demo_server("orders", tools="get_order,delete_order"),
        extends=["builtin:core", git_source],
    )

    doctor_res = project.doctor()
    assert doctor_res.exit_code == 0, doctor_res.output
    assert "  WARN   acme.no_delete: delete_order deletes data" in doctor_res.output

    list_res = project.mcph("pack", "list")
    assert list_res.exit_code == 0, list_res.output
    assert f"security 1.0.0 ({git_source})" in list_res.output

    rules_res = project.mcph("doctor", "rules")
    assert rules_res.exit_code == 0, rules_res.output
    assert f"security ({git_source})" in rules_res.output

