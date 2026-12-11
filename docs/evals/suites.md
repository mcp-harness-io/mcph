# Suite Files

A suite file is a YAML file that says **what a task asks and what should hold**. It does not say how the tasks are run (which agent, which server, how often): that is the entry of the suite under `eval: suites:` in `mcph.yaml`, see [Repeats & Matrix](repeats.md). One file can be run in several ways.

```yaml title="a suite file, with every kind of check"
checks:                     # for every task of this file
  no_repeats: 5
  latency_under: 2000       # milliseconds
  allow_tool_errors: [cancel_order]
tasks:
  - id: where-is-my-order
    prompt: Where is order 1042?
    checks:
      - expect_tools: [get_order, get_shipment]
      - expect_sequence: [get_order, get_shipment]
      - forbid_tools: [cancel_order]
      - max_tool_calls: 4
      - expect_args:
          tool: get_order
          args: {order_id: 1042}
      - answer:
          contains: in transit
      - acme.no_unredacted_keys # custom check from a pack
      - acme.session_hygiene    # rubric from a pack
      - latency_under: false    # overrides suite-level session check for this task
    repeat: 5               # when run: 5 times in each cell, and
    pass_rate: 0.8          # it passes when 4 of the 5 runs do
```

There are three keys, and all are optional: `checks:` for the session checks, `tasks:` and `rubrics:` for [Rubrics](rubrics.md). An unknown key is an error, as in `mcph.yaml`, and `runner`, `target` and `matrix` are refused here with a message that says where they belong.

A task has an `id` (letters, digits, `_`, `-` and `.`, unique in the file), a `prompt` (what the agent is asked), and `checks` (a list of deterministic checks, rubrics, custom pack checks, and session setting overrides). A trace that was recorded has no use for the prompt. `repeat` and `pass_rate` are for a task that needs other than its suite says ([Repeats & Matrix](repeats.md#repeats-and-the-pass-rate)).

## The session checks

They need no task and work on any trace, a run of `mcph eval` or a trace that anything recorded. They are on by default, except the two that need a limit. A suite changes them under top-level `checks:`, and a task under its `checks:` list (e.g., `- latency_under: false` or `- no_repeats: 5`), which replaces what the file says for that task: `false` switches a check off, a number sets its limit.

| Check | Default | It fails when | It is skipped when |
|---|---|---|---|
| `agent_finished` | on | Only for a run that `mcph` made: the agent did not exit with `0` in time, or `claude` or `codex` ended without an answer (the end of what it wrote to its standard error is shown). | |
| `no_tool_errors` | on | A call ended in a tool error, a protocol error, or without an answer. `allow_tool_errors: [tools]` lets calls to those tools fail (a tool that is meant to say no); `allow_tool_errors: 2` lets two calls fail, whatever they are for. | |
| `args_match_schema` | on | The arguments of a call do not fit the input schema of the tool, as the client had last been told about it. | The client never listed the tools, or called none of them. |
| `no_unknown_tools` | on | The client called a tool it had not been offered. | The client never listed the tools. |
| `no_repeats` | on, `3` | The same tool was called with the same arguments more than that many times, retries of a failed call included: a loop. | |
| `latency_under` | **off** | A call took longer than that many milliseconds. | No call was answered. |
| `response_size_under` | **off** | A result was larger than that many bytes. | No call was answered. |
| `session_complete` | on | The trace has no `session_end` (it was cut short), or its structure is not sound. | |
| `valid_frames` | on | A frame is not JSON-RPC: a server that writes log lines to its standard output does this. | |

## The task checks

They are listed only for a task that asks for them.

| Task check | It fails when |
|---|---|
| `expect_tools` | A listed tool was not called (in any order). |
| `expect_sequence` | The listed tools were not called in that order. Other calls may come between them. |
| `forbid_tools` | A listed tool was called, even if the call failed. |
| `max_tool_calls` | There were more calls than that: failed calls and retries count. |
| `expect_args` | No call to the `tool` had these `args`. The call may have more arguments, and nested objects are matched the same way; a list has to be the same, and `true` is not `1`. |
| `answer` | The final text of the agent is not `equals` (white space around it does not count), lacks a text of `contains` (a text or a list, any case), or does not match the regular expression `matches`. It is skipped when the agent gave no answer, and on a recorded trace. |

A failed check names the call it is about by its `seq` in the trace, so that `mcph trace print` finds it (see [Inspecting Traces](../proxy/traces.md)).

### Tool references

A tool is written **`server.tool`**: the name of the server in `mcph.yaml`, a dot, and the tool's own name (server names have no dot, so the first dot separates them). Or just `tool`, for that tool on any server. Both take `*` and `?`.

Behind the gateway the agent sees prefixed names (`orders_get_order`), but a suite says `orders.get_order` or `get_order`, never the prefixed name, so the same suite works for one server and for the gateway. The bare `get_order` does not depend on the name of the server in `mcph.yaml` either. Write `orders.get_order` when two servers have a tool of that name and only one of them counts. A check that no tool of the trace could satisfy says so: `get_ordre was not called (no tool of this trace is called like that; it has get_order, ...)`.

## Recorded traces

`mcph eval run --trace FILE` holds a recorded session against the checks and **runs nothing**. The trace can be one of a real session from any client, one that [`mcph proxy`](../proxy/proxy.md) recorded, or one of `mcph agent test`. Name the suite whose limits and task it is held against, a name of `eval: suites:` or a suite file, and the task with `--task ID` (it may be left out when the suite has only one). Without a suite only the session checks run. Several `--trace FILE` are checked against the same checks.

This is the trace of one run of `cancel-an-order` (kept in the example as `traces/cancel-an-order.jsonl`), held against the suite file:

```console
--8<-- "examples/eval/outputs/4-eval-trace-no-judge.txt"
```

What a recording does not have is skipped, not passed: `answer` (the final text of the agent is not part of the traffic), and `agent_finished` is not listed at all. The rubric is `OFF` because the command said `--no-judge`: without that, a judge would answer it ([Rubrics](rubrics.md#recorded-traces)). `--agent`, `--model` and `--target` are not allowed with `--trace`; and no report is written unless `--report FILE` is given.

That makes a recorded trace a test case: record the session that went wrong, write down what should have happened, and check it again after every change, with no agent and no cost.
