# Pack Rules

Packs can provide custom diagnostic rules checked by `mcph doctor`. Rules can be written as Python functions marked with `@doctor_rule` or as declarative YAML files.

## Python rules

To write a Python rule, mark a function with `@doctor_rule`. The function gets what the server exposes, and returns a message for every problem it finds.

```python title="examples/acme-pack/packs/acme/rules/no_delete.py"
--8<-- "examples/acme-pack/packs/acme/rules/no_delete.py"
```

- **`id`** is `namespace.name`: lowercase letters, digits and `_`, and `-` in the namespace. It is unique across all loaded packs. Use your pack name as the namespace.
- **`description`** is required and shown by `mcph doctor rules` and `mcph pack verify`.
- **`severity`** is `warn` (default) or `error`: the default severity, until overridden by `doctor.rules` in `mcph.yaml`.
- The function returns a list of messages, yields them, or returns nothing when all is well (`OK`).

### What a rule can look at

The function receives one argument, a `RuleContext` describing one server:

| Attribute | Description |
|---|---|
| `server` | The entry of `mcph.yaml` being checked: `name`, `transport`, `command`, `url`, etc. |
| `snapshot` | What the server exposes: `server_name`, `server_version`, `protocol_version`, `startup_seconds` and `tools`. `None` if mcph could not connect. |
| `error` | Why it could not connect, when `snapshot` is `None`. |
| `timeout` | Seconds a rule may spend on one network request. |
| `cache` | A dictionary shared across rules checking this server, for caching expensive lookups. |

Each tool in `snapshot.tools` has:

| Field | Description |
|---|---|
| `name`, `title`, `description` | Text. `title` and `description` may be `None`. |
| `input_schema` | The JSON Schema of the arguments as a dictionary. |
| `output_schema` | The JSON Schema of the result, or `None`. |
| `annotations` | `title`, `read_only_hint`, `destructive_hint`, `idempotent_hint` and `open_world_hint`. |

Do not mutate the objects received. The rules in `documentation.py` inspect annotations and input schemas:

```python title="examples/acme-pack/packs/acme/rules/documentation.py"
--8<-- "examples/acme-pack/packs/acme/rules/documentation.py"
```

`Issue(message, severity)` (from `mcph.rules`) allows reporting individual problems with custom severities.

### Rule options

`@doctor_rule` accepts additional parameters:

```python title="examples/acme-pack/packs/acme/rules/transport.py"
--8<-- "examples/acme-pack/packs/acme/rules/transport.py"
```

```console
--8<-- "examples/acme-pack/outputs/3-doctor-run.txt"
```

- **`transports=["http"]`** (or `["stdio"]`): limits the rule to specific server transports. For other transports, it does not run and is not listed. Default is both.
- **`needs_connection=False`**: for rules that check `mcph.yaml` configuration or make their own network requests even if the server failed to start.
- **`SkipRule("reason")`**: raises a reason to skip the rule on this server (listed as `SKIP`).

```console
--8<-- "examples/acme-pack/outputs/9-doctor-run-local.txt"
```

The function may be `async` if it performs asynchronous I/O.

### Failure isolation

A rule that raises an unexpected exception is reported as an error finding, and other rules continue to run. Each rule file is imported in isolation.

## Declarative YAML rules

For simple conventions and static assertions (naming patterns, maximum tool budgets, required annotations, or schema nesting depth), packs can declare rules directly in YAML files without writing any Python:

```yaml title="examples/acme-pack/packs/acme/rules/conventions.yaml"
--8<-- "examples/acme-pack/packs/acme/rules/conventions.yaml"
```

List the `.yaml` file under `rules:` in `mcph-pack.yaml`:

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
| `tool_tokens` | `max`, `per_tool_max` | Bounds on estimated token footprint across all tools (`max`) or for an individual tool (`per_tool_max`). |

Declarative rules support the same optional fields as Python rules: `severity` (`warn` or `error`), `transports` (`["stdio", "http"]`), and `needs_connection` (`true` by default).
