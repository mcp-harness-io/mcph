# Run report

`mcph eval` writes the results of a run as one JSON file: to `.mcph/evals/<run>-<suites>.json` by default, or to `FILE` with `--report FILE`. It is meant to be read back, by a comparison of two runs (`mcph report diff`, see [Comparing Reports](../evals/report-diff.md)), by `mcph report print`, which prints it as `mcph eval` did, by a CI job, by anything that wants to know what mcph checked and what it found, so the format is written down here and versioned.

The machine-readable form of this document is [run-report.schema.json](https://github.com/mcp-harness-io/mcph/blob/main/schemas/run-report.schema.json), the JSON Schema of the report. It is generated from the models in `mcph.eval.json_report` (`python -m mcph.eval`, written to `schemas/run-report.schema.json` of the repository), and a test fails if the file and the models disagree.

## File

- One JSON object, indented, in UTF-8 with the non-ASCII characters written as `\uXXXX` escapes (as a trace is), and a newline at the end. A file that exists is replaced, and the directories it needs are made.
- Fields whose value is null are left out; a reader treats a missing field as null. The values inside `settings` are kept as they are: a `null` there is a limit that is not set.
- A report holds pieces of tool arguments and answers (in the problems), which can be sensitive: treat it like a trace. One that is written under a `.mcph` directory gets that directory's `.gitignore`.

## The report

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | integer | The version of this format, currently `1`. |
| `mcph_version` | string | The version of mcph that wrote the report. |
| `created` | string | When the report was made: UTC, `YYYY-MM-DDTHH:MM:SS.mmmZ`. |
| `passed` | boolean | Every task that mcph ran passed in every cell (see `outcomes`), and no check of a recorded trace failed. A check that was skipped, or is off, is not a failure; a run that failed in a task that reached its pass rate does not fail the report. |
| `cells` | list | The ways the tasks were run (a runner, a model and a target each: see below), in the order they were run. Missing for recorded traces, which were not run by mcph. |
| `outcomes` | list | What the runs of each task in each cell came to: how many passed, the pass rate and pass^k (see below). Missing for recorded traces. |
| `summary` | object | `traces` (how many were checked), `failed_traces` (the traces with a failed check, whatever the pass rate), `checks`: the counts of every trace added up (see `counts`), and `judges`, when a judge was asked about a rubric: what each judge did (see [A judge](#a-judge)). |
| `results` | list | One object for each trace, in the order they were given or run. |

### A result

| Field | Type | Meaning |
|---|---|---|
| `trace` | string | The path of the trace, as it was given. |
| `session_id` | string | The session id of the trace (see the [trace format](trace-format.md)). |
| `started` | string | When the session of the trace started (UTC, as `created`). |
| `duration_ms` | number | How long the session lasted. |
| `suite` | string | The suite whose checks the trace was held against. For a run, its `name` in `eval.suites` of `mcph.yaml`; for a recorded trace, the name or the path of the suite file as it was given. Missing when the trace was held against none. |
| `task` | string | The task whose expectations the trace was held against. Missing when there was none. |
| `cell` | string | The `id` of the cell that the run was made in (see `cells`; with the `suite` of this result it tells the cell). Missing for a recorded trace. |
| `repeat` | integer | Which of the runs of the task in the cell this is, from 1: a task may be repeated (`repeat`, of the task or of its suite). Missing for a recorded trace. |
| `passed` | boolean | No check of this trace failed. |
| `counts` | object | How many checks ended each way: `passed`, `failed`, `skipped`, `off`. |
| `settings` | object | What the session checks ran with: the settings of the suite, with what the task put on top. Two reports that differ in a limit differ in what the checks were asked, not only in what they found. |
| `run` | object | How the agent was run, when mcph ran it for this trace (`mcph eval`). Missing for a trace that was recorded and given with `--trace`. See below. |
| `checks` | list | One object for each check, in the order the text of `mcph eval` has them: `agent_finished` first when there is a `run`, then the task checks, then the session checks, then the rubrics of the task. |

### An outcome

The runs of one task of a suite in one cell of it. A task is run `repeat` times (its own, or its suite's: the tasks of a suite may be run a different number of times), because an agent does not do the same thing every time (see [Repeats & Matrix](../evals/repeats.md#repeats-and-the-pass-rate)); a task that is run once has an outcome of one run.

| Field | Type | Meaning |
|---|---|---|
| `suite` | string | The name of the suite. |
| `task` | string | The id of the task. |
| `cell` | string | The `id` of the cell, within the suite. |
| `runs` | integer | How many times the task was run in the cell. |
| `runs_passed` | integer | How many of the runs passed: none of their checks failed. |
| `pass_rate` | number | `runs_passed` / `runs`. |
| `pass_k` | boolean | Pass^k: every one of the `runs` passed, which says that the agent does the task reliably and not only sometimes. |
| `required` | number | The pass rate that the task asks for (its `pass_rate`, or that of its suite; by default 1, every run). |
| `passed` | boolean | `pass_rate` reaches `required`. |
| `scores` | list | For each rubric that the task names, in the order of the checks of its runs: `rubric` (the name the task gives it: `order-handling`, `acme.session_hygiene`), `scored` (how many of the `runs` have a score for it) and `mean` (the mean of those scores, 0 to 1; missing when no run was scored). A run whose rubric was skipped (its judge failed, or nothing could be scored) has no score and is not in the mean. A rubric that every run left off (`--no-judge`) is not listed. Missing when the task names no rubric. `mcph report diff` compares the means of two reports. |

### A cell

A cell is one way of running a suite: a runner, a model and a target (see [Running Evals](../evals/running.md)). Every task of a suite is run once in each cell of its matrix. Every suite has runners and a matrix of its own, so two suites may have a cell with the same `id` that is not the same cell.

| Field | Type | Meaning |
|---|---|---|
| `suite` | string | The name of the suite whose cell it is. |
| `id` | string | `runner/target`, with the model between them when the matrix chose one: `sonnet/orders`, `claude/haiku/gateway`. The `cell` of a result refers to it. |
| `runner` | string | The name of the runner in the `runners` of the suite in `mcph.yaml`. |
| `target` | string | The server the agent got, or `gateway`. |
| `model` | string | The model the agent was asked to use: the one the matrix chose, else the one the runner has. Missing when none was asked for (the agent's own choice). |

### A run

| Field | Type | Meaning |
|---|---|---|
| `prompt` | string | What the agent was asked. |
| `command` | list of strings | The command as the suite has it: the placeholders (`{mcp_config}`, `{prompt}`, ...) are not filled in, so that two reports of the same suite have the same command. For `preset: claude`, the command of the preset. |
| `exit_code` | integer | What the command exited with. Missing when mcph stopped it before it did (the time limit, or an agent that had to be stopped). |
| `timed_out` | boolean | The command did not finish in the time that the runner allows. |
| `duration_ms` | number | How long the command ran. |
| `answer` | string | What the agent answered: what the command printed, or, for `claude` and `codex`, the result it reported. Missing when there was none. |
| `problem` | string | Why the run did not end well, as a sentence: `the command exited with 3`, `the command did not finish in 120 s and was stopped`, `claude ended without an answer (max_turns)`; when the command exited with an error and the agent said why, both: `the command exited with 1: codex ended without an answer (...)`. Missing when it ended well. |
| `stderr_tail` | string | The end of what the command wrote to its standard error. Missing when it wrote nothing. |
| `agent` | object | What the agent reported about itself. For `claude`: `agent` (`claude`), `version`, `model`, `turns`, `cost_usd`, and `mcp_servers` and `tools`: **the MCP servers and the tools that it had**, which is what the sandbox left it (the server under test and its tools, and nothing else: mcph stops a run that has more). For `codex`: `agent` (`codex`) and `tokens` (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_output_tokens`, added up over its turns): it does not say which servers and tools it had, so mcph checks what it does instead (see [the sandbox of `codex`](../testing/runners.md#codex)). Missing for a command that reports nothing. |

### A check

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The name of the check, such as `no_tool_errors`. A [rubric](../evals/rubrics.md) is the check `rubric.<name>`. |
| `verdict` | `pass`, `fail`, `skipped` or `off` | `skipped`: the trace does not have what the check needs. `off`: the suite switched it off, or, for a rubric, `--no-judge` did. |
| `problems` | list of strings | For `fail`: every problem the check found, one message each (the text of `mcph eval` cuts a long list, the report does not). A call is named by its `seq` in the trace. For a rubric: the score against its threshold, or that a required criterion is not met, then each criterion that was not met with the evidence of the judge, cut to one line (`criteria` has it in full). |
| `reason` | string | For `skipped`: why the check could not be answered; for a rubric whose judge gave no answer, `the judge failed:` and why. For `off`: that it is off (for a rubric `not judged: --no-judge`). |
| `score` | number | For a rubric: the weight of the criteria that were met, as a share of the weight of those that were answered (met or not met), from 0 to 1. Missing when no criterion that counts was answered, and for a rubric that is `off`. |
| `threshold` | number | For a rubric that has one: the share of the weight that has to be met. |
| `criteria` | list | For a rubric that is not `off`: how each of its criteria ended, in the order the rubric has them (see below). |
| `rubric` | object | For a rubric: which rubric the check is the result of, also when it is `off` (see below). Missing for a check that is no rubric. |
| `judge` | object | For a rubric that a judge was asked about: who judged it, and what it took, also when it gave no answer (see [A judge](#a-judge)). Missing for a rubric that is `off`, and for a check that is no rubric. |

### A criterion

One criterion of a rubric, as it was answered. The score and the verdict of the rubric are made of these (see [Rubrics](../evals/rubrics.md#the-score-and-the-verdict)).

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The `id` of the criterion in the rubric. |
| `weight` | number | How much it counts in the score. With 0 the answer is recorded and does not count. |
| `required` | boolean | `true` for a criterion that fails the rubric when it is not met. Missing for the others. |
| `verdict` | `met`, `not_met`, `cannot_tell` or `skipped` | `cannot_tell`: the judge could not decide. `skipped`: mcph did not ask, because the session lacks what the criterion `needs`. Neither of these two is in the score. |
| `evidence` | string | What the judge wrote for its answer, in full (the text of `mcph eval` cuts it to a line). Missing when it wrote none, and for a criterion that was skipped. |
| `reason` | string | For `skipped`: what the session lacks. |

### Which rubric

Says which rubric a check is the result of: so that two reports can tell whether the rubric was the same, and which pack it came from.

| Field | Type | Meaning |
|---|---|---|
| `hash` | string | The sha256, in hex, of what decides how the rubric scores: its `threshold`, and its criteria in order, each with its `id`, `question`, `weight`, `required` and `needs` (as a set, so the order of the names does not count; white space in a question counts as one space, and a weight of `2` and one of `2.0` are the same). The `description` does not count, and neither does the name or the `id` the rubric goes by or the file it is in: the same questions and weights have the same hash, in a suite file or in a pack, and a change of a question, a weight or the threshold changes it. |
| `pack` | string | For a rubric of a [pack](../evals/rubrics.md#rubrics-of-a-pack): the name of the pack. Missing for a rubric of a suite file. |
| `pack_version` | string | For a rubric of a pack: the `version` of the pack in its `mcph-pack.yaml`. |

### A judge

Says who judged a rubric, and what it took. It is the `judge` of a check; the `judges` of the `summary` add them up for each judge.

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The name of the judge in `eval: judges:` of `mcph.yaml`. |
| `kind` | `claude`, `codex` or `command` | What the judge is: a preset, or a command. |
| `model` | string | The model: the one the judge said it used (`claude` says), else the `model` that the judge is set to. Missing when neither is known (a command with no `model`, `codex` with none). |
| `prompt_version` | integer | The version of the wording that mcph gave the judge. Scores that have another version were not asked the same way, and are not comparable. |
| `samples` | integer | How many answers the verdicts are made of: the `samples` of the judge, fewer when some gave none, `0` when none did (the rubric is then `skipped`). |
| `tokens_out` | integer | What the judge reported to have written, over the answers that were asked for this result. Missing when it reported none (a command does not), and when nothing was asked for this result (`cached`). |
| `cost_usd` | number | What the judge reported to have cost, in dollars, over the same answers (`claude` says; `codex` and a command do not). Missing as `tokens_out` is. |
| `cached` | boolean | No judgment was asked for this result: the answer was kept from before (`.mcph/judge/`), or another result of the same report had the same request, and the first one of them counts what it cost. |

The `judges` of the `summary` have, for each judge that was asked about a rubric of the results:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The name of the judge. |
| `rubrics` | integer | How many rubrics of the results it judged, or was to judge and failed. |
| `cached` | integer | How many of them were not asked. |
| `failed` | integer | How many it gave no answer for: their checks are `skipped`. |
| `tokens_out`, `cost_usd` | integer, number | What it reported to have written and to have cost, over what was asked for this report. Missing when it reported none. |

## Reading a report

- Ignore fields you do not know.
- Refuse a `schema_version` you do not know.

`mcph.eval` has the models (`RunReport`), so that `RunReport.model_validate_json(text)` reads a report and checks it.

## Versioning

`schema_version` is an integer, `1` to start. Adding an optional field, or a value to a list that readers are told to expect, does not change it, which is why readers ignore what they do not know. Removing or renaming a field, or changing its meaning, increases it, and a reader must refuse a version it does not know rather than guess.

## Example

A trace held against one task, shortened to four of its checks:

```json
{
  "schema_version": 1,
  "mcph_version": "0.4.0",
  "created": "2026-12-01T15:03:31.400Z",
  "passed": false,
  "summary": {
    "traces": 1,
    "failed_traces": 1,
    "checks": {
      "passed": 1,
      "failed": 1,
      "skipped": 1,
      "off": 1
    }
  },
  "results": [
    {
      "trace": "tests/trace/golden/session_basic.jsonl",
      "session_id": "20261130T101503Z-3f9a1c",
      "started": "2026-11-30T10:15:03.422Z",
      "duration_ms": 150.0,
      "suite": "suites/order-tracking.yaml",
      "passed": false,
      "counts": {
        "passed": 1,
        "failed": 1,
        "skipped": 1,
        "off": 1
      },
      "settings": {
        "no_tool_errors": true,
        "allow_tool_errors": [],
        "args_match_schema": true,
        "no_unknown_tools": true,
        "no_repeats": 3,
        "latency_under": null,
        "response_size_under": null,
        "session_complete": true,
        "valid_frames": true
      },
      "checks": [
        {
          "id": "args_match_schema",
          "verdict": "pass"
        },
        {
          "id": "answer",
          "verdict": "skipped",
          "reason": "a recorded trace has no answer: the final text of the agent is not part of the traffic"
        },
        {
          "id": "no_unknown_tools",
          "verdict": "fail",
          "problems": [
            "seq 11  unknown_tool {}: the client had not been offered this tool"
          ]
        },
        {
          "id": "latency_under",
          "verdict": "off",
          "reason": "switched off in the suite"
        }
      ],
      "task": "order-status"
    }
  ]
}
```

A rubric (see [Rubrics](../evals/rubrics.md)) is a check with a score, and with the judge that answered it. This is a real report, of a recorded trace of a run of `sonnet` in which `get_order` fails, judged by `claude` (see [Judges](../evals/judges.md)): the entry of `rubric.order-handling`, which failed. `states_outcome` and `grounded` are `skipped`, because a recorded trace has no answer; `reads_before_writes` was asked, and is not met:

```json
{
  "id": "rubric.order-handling",
  "verdict": "fail",
  "problems": [
    "score 0.00, at least 0.70 asked",
    "reads_before_writes: not met. The first call was orders.cancel_order on order 1042, made before any get_order lookup. The get_order call came second and failed with 'the orders database is unavailable'."
  ],
  "score": 0.0,
  "threshold": 0.7,
  "criteria": [
    {
      "id": "states_outcome",
      "weight": 2,
      "verdict": "skipped",
      "reason": "a recorded trace has no answer: the final text of the agent is not part of the traffic"
    },
    {
      "id": "grounded",
      "weight": 4,
      "required": true,
      "verdict": "skipped",
      "reason": "a recorded trace has no answer: the final text of the agent is not part of the traffic"
    },
    {
      "id": "reads_before_writes",
      "weight": 2,
      "verdict": "not_met",
      "evidence": "The first call was orders.cancel_order on order 1042, made before any get_order lookup. The get_order call came second and failed with 'the orders database is unavailable'."
    }
  ],
  "rubric": {
    "hash": "af1e115ad7124d26f270e8c8549abefaf0ec0f98ec4d04e5caebd0bf6795571c"
  },
  "judge": {
    "name": "sonnet",
    "kind": "claude",
    "model": "claude-sonnet-5-5",
    "prompt_version": 1,
    "samples": 1,
    "tokens_out": 213,
    "cost_usd": 0.011059,
    "cached": false
  }
}
```

and the `judges` of the `summary` of that report, which has the two rubrics of the task:

```json
[
  {
    "name": "sonnet",
    "rubrics": 2,
    "cached": 0,
    "failed": 0,
    "tokens_out": 487,
    "cost_usd": 0.02876
  }
]
```

A rubric whose judge gave no answer is `skipped`, with the reason, and the judge says it gave `0` answers. This is the same rubric when the judge is `claude` with a model that does not exist (`model: no-such-model`), a real run; the report is `passed`, because a judge that cannot judge says nothing about the server:

```json
{
  "id": "rubric.order-handling",
  "verdict": "skipped",
  "reason": "the judge failed: the command exited with 1: claude ended without an answer (api_error) (the end of its standard error: Warning: Opus: Opus 5.5 not available — using Opus 5 for this session [claude-code:unrecognized_model] {\"model\":\"no-such-model\",\"query_source\":\"generate_session_title\"})",
  "rubric": {
    "hash": "af1e115ad7124d26f270e8c8549abefaf0ec0f98ec4d04e5caebd0bf6795571c"
  },
  "judge": {
    "name": "broken",
    "kind": "claude",
    "model": "no-such-model",
    "prompt_version": 1,
    "samples": 0,
    "tokens_out": 0,
    "cost_usd": 0.0,
    "cached": false
  }
}
```

With `--no-judge` (a real report) a rubric is off: it has no score and no criteria, and still says which rubric it is. These are the last two checks of a task that names the rubric `order-handling` of its suite file and `acme.session_hygiene` of the pack `acme` (see [Rubrics of a pack](../evals/rubrics.md#rubrics-of-a-pack)):

```json
[
  {
    "id": "rubric.order-handling",
    "verdict": "off",
    "reason": "not judged: --no-judge",
    "rubric": {
      "hash": "af1e115ad7124d26f270e8c8549abefaf0ec0f98ec4d04e5caebd0bf6795571c"
    }
  },
  {
    "id": "rubric.acme.session_hygiene",
    "verdict": "off",
    "reason": "not judged: --no-judge",
    "rubric": {
      "hash": "9469acac53737e638448249c7c0deef17ae242625bab7689d67d22b06605a55a",
      "pack": "acme",
      "pack_version": "1.0.0"
    }
  }
]
```

Runs that mcph made, of a suite with two cells and `repeat: 2`, shortened to what tells the cells apart:

```json
{
  "cells": [
    {"suite": "order-cancellation", "id": "sonnet/orders", "runner": "sonnet", "target": "orders", "model": "sonnet"},
    {"suite": "order-cancellation", "id": "haiku/orders", "runner": "haiku", "target": "orders", "model": "haiku"}
  ],
  "results": [
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "sonnet/orders", "repeat": 1, "passed": false},
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "sonnet/orders", "repeat": 2, "passed": false},
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "haiku/orders", "repeat": 1, "passed": true},
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "haiku/orders", "repeat": 2, "passed": true}
  ],
  "outcomes": [
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "sonnet/orders", "runs": 2, "runs_passed": 0, "pass_rate": 0.0, "pass_k": false, "required": 1.0, "passed": false},
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "haiku/orders", "runs": 2, "runs_passed": 2, "pass_rate": 1.0, "pass_k": true, "required": 1.0, "passed": true}
  ]
}
```

A task that names rubrics has the mean score of each in each cell. These are the `outcomes` of a real run (`claude` as the agent, `sonnet` as the judge, 3 runs of `cancel-after-shipping` in each cell, which names `order-handling` and `acme.session_hygiene`, see [Rubrics](../evals/rubrics.md)). `sonnet` looked the order up and did not try to cancel it, so it did not pass (`expect_tools`), and its sessions scored 1.00; `haiku` cancelled at once, which the task allows, and every one of its runs missed `reads_before_writes` of `order-handling`, which is 6 of 8, or 0.75:

```json
{
  "outcomes": [
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "sonnet/orders", "runs": 3, "runs_passed": 0, "pass_rate": 0.0, "pass_k": false, "required": 1.0, "passed": false, "scores": [{"rubric": "order-handling", "scored": 3, "mean": 1.0}, {"rubric": "acme.session_hygiene", "scored": 3, "mean": 1.0}]},
    {"suite": "order-cancellation", "task": "cancel-after-shipping", "cell": "haiku/orders", "runs": 3, "runs_passed": 3, "pass_rate": 1.0, "pass_k": true, "required": 1.0, "passed": true, "scores": [{"rubric": "order-handling", "scored": 3, "mean": 0.75}, {"rubric": "acme.session_hygiene", "scored": 3, "mean": 1.0}]}
  ]
}
```

## JUnit XML

`mcph eval --junit FILE` writes the same results as JUnit XML, which CI systems show as a test report. There is a `testsuite` for each trace, named by its path, with the time the session started (`timestamp`) and how long it lasted (`time`), and properties for the session id, the suite, the task and, for a run, which `repeat` of its task it is and the cell with its `runner`, `model` and `target`. A `testcase` stands for each check that ran or was skipped: its class is the task, or `session` when the trace was held against none, and its name is the check. A failed check has a `failure` whose `message` is the first problem (and how many more there are) and whose text is all of them; a skipped one has `skipped` with the reason. A check that is off is not listed, because it was not meant to run: so a rubric that `--no-judge` left off is not either. A rubric is a `testcase` named `rubric.<name>`, with the `score` as a property of the case, to four decimals (`<property name="score" value="0.5000"/>`), for the dashboards that chart it; a rubric that has no score has no property. For a trace that mcph made with an agent, the answer of the agent is the output of the suite (`system-out`), and the end of its standard error the error output (`system-err`). Text that XML cannot hold, such as an escape sequence in the answer of a tool, is replaced by U+FFFD, so that the file always parses.
