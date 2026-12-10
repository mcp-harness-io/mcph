# Authoring Packs

A pack is a directory with a manifest. This page writes one: [`examples/acme-pack/packs/acme`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack/packs/acme), which has nine rules and a rubric, and shows how to check it. [Using Packs](packs.md) is about naming a pack in `mcph.yaml` and running it. The outputs below are files of [`examples/acme-pack`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack), recorded by its `record.sh`.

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

`mcph-pack.yaml` names the pack and lists the files that define its rules and its rubrics:

```yaml title="examples/acme-pack/packs/acme/mcph-pack.yaml"
--8<-- "examples/acme-pack/packs/acme/mcph-pack.yaml"
```

`name` and `version` are needed. `description` is shown by `mcph pack list`. The paths are relative to the directory of the manifest. A pack can have rules, rubrics or both, and the lists may be left out. The `# yaml-language-server:` comment enables schema validation and autocompletion in your editor.

## A rule

What a rule is, what its id, description and severity mean, and how a user changes them, is on [Rules](../checks/rules.md#what-a-rule-is). To write one, mark a Python function with `@doctor_rule`. The function gets what the server exposes, and returns a message for every problem it finds. This is a whole file:

```python title="examples/acme-pack/packs/acme/rules/no_delete.py"
--8<-- "examples/acme-pack/packs/acme/rules/no_delete.py"
```

- `id` is `namespace.name`: lowercase letters, digits and `_`, and `-` in the namespace. It is unique across all the packs that are loaded, and two packs with the same name are an error too. Use the name of your pack as the namespace.
- `description` is needed.
- `severity` is `warn` (the default) or `error`: the default of the rule, until the user sets it under `doctor.rules`.
- The function returns a list of messages, or is a generator that yields them. Nothing returned means the rule found nothing, and it is listed as `OK`.

### What a rule can look at

The function gets one argument, the **context** of one server:

| Attribute | Is |
|---|---|
| `server` | The entry of `mcph.yaml` that is being checked: its `name`, `transport`, `command`, `url`, and so on. |
| `snapshot` | What the server exposes: `server_name`, `server_version`, `protocol_version`, `startup_seconds` and `tools`. It is `None` when `mcph` could not connect. |
| `error` | Why it could not connect, when `snapshot` is `None`. |
| `timeout` | The seconds a rule may spend on one network request, if it makes any. |
| `cache` | A dictionary shared by the rules that check this server, for a lookup that several of them need. |

Each tool of `snapshot.tools` is as the server sent it:

| Field | Is |
|---|---|
| `name`, `title`, `description` | Text. `title` and `description` may be `None`. |
| `input_schema` | The JSON Schema of the arguments, a dictionary. |
| `output_schema` | The JSON Schema of the result, or `None`. |
| `annotations` | `title`, `read_only_hint`, `destructive_hint`, `idempotent_hint` and `open_world_hint`, each `None` when the server did not say. |

Do not change what you receive: every rule of a server sees the same objects. The rules of `documentation.py` look at annotations and at the schema of the arguments:

```python title="examples/acme-pack/packs/acme/rules/documentation.py"
--8<-- "examples/acme-pack/packs/acme/rules/documentation.py"
```

`tool_count` shows the other way to report: `Issue(message, severity)` (from `mcph.rules`) gives one problem a severity of its own, and a bare message has the severity of the rule.

### Rules for some servers only

`@doctor_rule` has two more arguments, and `rules/transport.py` uses both. The project of the example has two servers, `orders` (a `stdio` server that `mcph` starts) and `partner` (an `http` server that is not there), so one run shows what they do:

```python title="examples/acme-pack/packs/acme/rules/transport.py"
--8<-- "examples/acme-pack/packs/acme/rules/transport.py"
```

```console
--8<-- "examples/acme-pack/outputs/3-doctor-run.txt"
```

- **`transports=["http"]`** (or `["stdio"]`) is for a rule that applies to one kind of server. For the other kind it does not run and is not listed: `acme.https_only` is not under `orders`. The default is both.
- **`needs_connection=False`** is for a rule that is useful when the server could not be reached, because it reads `mcph.yaml`, or asks the network itself. Without it, a rule is skipped when there is no snapshot, and the report says so, as it does for the other rules under `partner`, while `acme.https_only` ran. A rule that sets it must not use `snapshot`, which may be `None`. (The message of the connection error is the one of this machine's resolver, so it reads differently on another system.)
- **`SkipRule("why")`** (from `mcph.rules`), raised from the function, says there is nothing to check on this server. The rule is listed as `SKIP` with the reason, which is not a failure. Here a server on this machine needs no `https`: with the address of `partner` changed to `http://localhost:8099/mcp` (`local.yaml` of the example), the output is

    ```console
    --8<-- "examples/acme-pack/outputs/9-doctor-run-local.txt"
    ```

The function may be `async`, which a rule that asks the network needs.

### When a rule goes wrong

A rule that raises an exception is reported as an error finding, and the other rules still run. A pack file is imported on its own, so it can import `mcph` and the packages that are installed, but **not the other files of the pack**: put what several rules share in a package that you install, or in the file that needs it.

## Declarative YAML rules

For simple conventions and static assertions (naming patterns, maximum tool budgets, required annotations, or schema nesting depth), packs can declare rules directly in YAML files (e.g., `rules/conventions.yaml`) without writing any Python code:

```yaml title="examples/acme-pack/packs/acme/rules/conventions.yaml"
--8<-- "examples/acme-pack/packs/acme/rules/conventions.yaml"
```

List the `.yaml` file under `rules:` in `mcph-pack.yaml` alongside or in place of Python rule files:

```yaml title="mcph-pack.yaml"
name: acme
version: "1.0.0"
rules:
  - rules/conventions.yaml
  - rules/no_delete.py
```

### Supported assertions

| Assertion | Keys | Description |
|---|---|---|
| `tool_names` | `pattern` | Regular expression string that every tool name must match. |
| `tool_count` | `min`, `max` | Bounds on the total number of tools exposed by the server. |
| `tool_annotations` | `require_any`, `require_all` | List of annotation hints (e.g., `read_only_hint`, `destructive_hint`, `title`) that tools must declare. |
| `schema_depth` | `min`, `max` | Bounds on the maximum JSON Schema nesting depth of tool input schemas. |

Declarative rules support the same optional fields as Python rules: `severity` (`warn` or `error`), `transports` (`["stdio", "http"]`), and `needs_connection` (`true` by default).

## A rubric

What a rubric is, its keys (`criteria`, `threshold`, and `weight`, `required` and `needs` of a criterion) and how it is scored is on [Rubrics](../evals/rubrics.md). A rubric of a pack is the same thing in a file of its own: a YAML file with those keys, and an `id` made like the id of a rule (`namespace.name`):

```yaml title="examples/acme-pack/packs/acme/rubrics/session_hygiene.yaml"
--8<-- "examples/acme-pack/packs/acme/rubrics/session_hygiene.yaml"
```

The file is listed under `rubrics:` in the manifest, and a task names the rubric by its id, as [Using Packs](packs.md#rubrics-of-a-pack) shows. It is data: `mcph eval` runs no code of the pack to read it. The judge that answers it is chosen by the project that uses the pack ([Judges](../evals/judges.md)).

## Custom eval checks

Packs can define custom Python assertion hooks that inspect `SessionTrace` events during `mcph eval` (such as scanning tool arguments for secrets, validating responses against domain schemas, or custom metrics).

Mark a check function with `@eval_check`:

```python title="examples/acme-pack/packs/acme/checks/security.py"
--8<-- "examples/acme-pack/packs/acme/checks/security.py"
```

List the check file under `checks:` in `mcph-pack.yaml`:

```yaml title="mcph-pack.yaml"
name: acme
version: "1.0.0"
checks:
  - checks/security.py
```

Task suites can reference custom checks alongside built-in checks under `checks:`:

```yaml title="suites/hygiene.yaml"
tasks:
  - id: cancel-order
    checks:
      - expect_tools: [cancelOrder]
      - acme.no_unredacted_keys
```

The check function receives a `SessionTrace` (with `.tool_calls`, `.calls`, `.tools`, `.complete`, `.duration_ms`) and returns a `CheckResult(passed=True/False, message=...)`, a list of problem strings, a `bool`, or raises `SkipCheck("reason")`.

## Checking a pack

While you write a pack, `mcph pack verify` checks it without a `mcph.yaml` and without a server:

```console
--8<-- "examples/acme-pack/outputs/4-pack-verify.txt"
```

It checks the manifest, that every listed file exists, imports and defines rules, that no rule id is used twice, and that each rubric file is valid (a rubric file is only read, never run). It lists every problem it finds, and exits with `1` when there are any:

```console
--8<-- "examples/acme-pack/outputs/5-pack-verify-broken.txt"
```

Here the manifest of [`packs/broken`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack/packs/broken) lists a file that does not exist and a file that does not parse. `pack verify` is cheap and has no side effects of a server, so it fits a CI job of the repository that holds the pack.

## Sharing a pack

A pack is a directory, so you share it as one: in the repository of the project that uses it (`./packs/acme`), in a repository of its own that you check out, or in a directory that every project of a team names by its path. A source is a directory or `builtin:NAME`: `mcph` does not install packs from a registry. Version it with the `version` of the manifest, which `mcph pack list` shows, and which `mcph eval` records with a rubric of the pack, so that two results can tell whether the pack changed.
