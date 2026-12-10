# Pack Eval Checks

Packs can define custom Python assertion hooks that inspect recorded or live `SessionTrace` events during `mcph eval` and `mcph eval --trace`.

## Defining an eval check

To define a custom check, mark a Python function with `@eval_check`:

```python title="examples/acme-pack/packs/acme/checks/security.py"
--8<-- "examples/acme-pack/packs/acme/checks/security.py"
```

- **`id`** is `namespace.name`: lowercase letters, digits and `_`, and `-` in the namespace. Use your pack name as the namespace.
- **`description`** is an optional summary displayed in `mcph pack list` and `mcph pack verify`.

### Function signature & return types

The check function receives a `SessionTrace` (or `Analysis` / `Subject`) with trace facts:

- `trace.tool_calls` / `trace.calls`: tuple of tool call objects (`call.name`, `call.arguments`, `call.outcome`, `call.latency_ms`, `call.result`, `call.text`).
- `trace.tools`: offered tools.
- `trace.complete`: whether the trace reached session end.
- `trace.duration_ms`: duration of the session.

A check can return:

1. **`CheckResult(passed=True)`** or **`CheckResult(passed=False, message="...")`**: explicitly specifies pass/fail status and failure message.
2. **`list[str]`**: returns problem messages (empty list means `OK`, non-empty fails).
3. **`bool`**: `True` passes, `False` fails.
4. **`SkipCheck("reason")`**: raises `SkipCheck` (from `mcph.eval.checks`) to skip the check with a reason.

## Listing checks in the manifest

List the Python check files under `checks:` in `mcph-pack.yaml`:

```yaml title="mcph-pack.yaml"
name: acme
version: "1.0.0"
checks:
  - checks/security.py
```

## Using pack checks in a suite

Task suites reference custom pack checks by their id in the `checks:` list alongside built-in checks:

```yaml title="suites/hygiene.yaml"
tasks:
  - id: cancel-order
    prompt: Cancel order 1043 and tell me what happened.
    checks:
      - expect_tools: [cancelOrder]
      - acme.no_unredacted_keys
```

When evaluated, custom checks appear in the report alongside built-in checks:

```console
$ mcph eval suites/hygiene.yaml --task cancel-order --trace traces/cancel-order.jsonl --no-judge
Checks of traces/cancel-order.jsonl (task cancel-order)
  OK     expect_tools
  OK     acme.no_unredacted_keys
  OK     no_tool_errors
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OK     session_complete
  OK     valid_frames
  OFF    rubric.acme.session_hygiene
```
