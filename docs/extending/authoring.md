# Authoring Packs

A pack is a directory with a manifest (`mcph-pack.yaml`). It bundles diagnostic rules, evaluation rubrics, and custom eval checks into a reusable package for teams and organizations.

An example pack is provided in [`examples/acme-pack/packs/acme`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack/packs/acme):

```text
packs/acme/
  mcph-pack.yaml
  rules/conventions.yaml
  rules/no_delete.py
  rules/documentation.py
  rules/transport.py
  rubrics/session_hygiene.yaml
  checks/security.py
```

## The manifest

`mcph-pack.yaml` names the pack and lists the files that define its rules, rubrics, and eval checks:

```yaml title="examples/acme-pack/packs/acme/mcph-pack.yaml"
--8<-- "examples/acme-pack/packs/acme/mcph-pack.yaml"
```

- **`name`** and **`version`** are required.
- **`description`** is displayed by `mcph pack list`.
- Paths are relative to the manifest directory.
- A pack can have rules, rubrics, eval checks, or any combination.
- The `# yaml-language-server:` comment enables JSON schema validation and autocomplete in your editor.

## Pack components

Packs can provide three types of capabilities:

1. **[Diagnostic Rules](rules.md)**: Python functions marked with `@doctor_rule` or declarative YAML files (`rules/conventions.yaml`) evaluated by `mcph doctor run` during server pre-flight checks.
2. **[Evaluation Rubrics](rubrics.md)**: YAML rubric definitions (`rubrics/session_hygiene.yaml`) scored by LLM judges during `mcph eval`.
3. **[Custom Eval Checks](checks.md)**: Python trace assertion hooks marked with `@eval_check` (`checks/security.py`) executed during `mcph eval`.

## Checking a pack

While developing a pack, `mcph pack verify` validates its structure, rules, rubrics, and checks without needing a server or an `mcph.yaml`:

```console
--8<-- "examples/acme-pack/outputs/4-pack-verify.txt"
```

It checks the manifest, imports Python rule and check files, verifies IDs and descriptions, and validates rubric YAML syntax. It reports any problems and exits with code `1` if invalid:

```console
--8<-- "examples/acme-pack/outputs/5-pack-verify-broken.txt"
```

Because `mcph pack verify` requires no server runtime, it fits cleanly into CI workflows for pack repositories.

## Sharing a pack

A pack is a directory, distributed via:

- **Local path**: referenced directly in `mcph.yaml` (`extends: [./packs/acme]`).
- **Git repository**: referenced via `git+https://...` (see [Using Packs](packs.md#git-packs)).
- **Built-in / Core**: bundled with `mcph` (`extends: [builtin:core]`).

Version your pack using the `version` field in `mcph-pack.yaml`. `mcph pack list` displays versions, and `mcph eval` records rubric provenance hashes so reports can track pack revisions over time.
