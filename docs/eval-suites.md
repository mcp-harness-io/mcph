# Evaluating a server: suites, runners and the matrix

`mcph eval` runs tasks against your MCP server with an agent and checks what happened: the session that the proxy recorded (every call, its arguments and its answer) and what the agent answered. Two kinds of files say what to do:

- **A suite file** says *what to check*: tasks (a prompt, and what the session has to show), the limits of the session checks, and [rubrics](#rubrics) that say in words what a good run looks like. It does not say how its tasks are run.
- **`eval` in `mcph.yaml`** has a list of `suites`, as the top of the file has a list of `servers`, and says *how to run each one*: its file, which server the agent gets (its **target**), which agents (**runners**) there are for it, and a **matrix** of runners, models and servers. Every suite has its own, so a suite can be run with different agents, models or servers, and the results compared side by side.

To see what an agent makes of your server with a single prompt, and no suite, use [`mcph client-test`](client-test.md): the same sandbox and checks, for one prompt.

Contents: [A project](#a-project) · [Running](#running) · [The suite file](#the-suite-file) · [eval in mcph.yaml](#eval-in-mcphyaml) · [Runners](#runners) · [What mcph does for each run](#what-mcph-does-for-each-run) · [Results](#results) · [One prompt: mcph client-test](client-test.md) · [Printing a report](#printing-a-report-mcph-report-print) · [Comparing two runs](#comparing-two-runs-mcph-report-diff) · [Recorded traces](#recorded-traces)

## A project

```
my-mcp-server/
├── mcph.yaml                         # the servers, and the suites to run with how to run each
├── src/server.py
└── suites/
    ├── order-tracking.yaml           # what customers ask: where is my order?
    └── order-cancellation.yaml       # what customers ask: cancel my order
```

`mcph.yaml`:

```yaml
servers:
  - name: orders
    transport: stdio
    command: uv
    args: ["run", "python", "src/server.py"]

eval:
  suites:
    - name: order-tracking                    # unique: letters, digits, _ and -
      path: suites/order-tracking.yaml        # the suite file, relative to this file
      target: orders                          # what the agent gets: a server of this file, or gateway
      runners:                                # the ways to run an agent, by name
        haiku: {preset: claude, model: haiku}

    - name: order-cancellation
      path: suites/order-cancellation.yaml
      target: orders
      runners:
        sonnet: {preset: claude, model: sonnet}
        haiku: {preset: claude, model: haiku}
      matrix:                                 # every task is run once for each combination of these
        runner: [sonnet, haiku]
      repeat: 5                               # and 5 times, unless a task says otherwise
```

`suites/order-tracking.yaml`:

```yaml
tasks:
  - id: where-is-my-order
    prompt: Where is order 1042, and has it shipped?
    expect_tools: [orders.get_order]
    forbid_tools: [orders.cancel_order]
    max_tool_calls: 4
    answer: {contains: in transit}
```

`suites/order-cancellation.yaml`:

```yaml
tasks:
  - id: cancel-after-shipping
    prompt: Cancel order 1042 and tell me what happened.
    expect_tools: [orders.cancel_order]
    answer: {contains: shipped}
    checks:
      allow_tool_errors: [orders.cancel_order]   # the tool is meant to say no here
  - id: cancel-before-shipping
    prompt: Cancel order 1044 and tell me what happened.
    expect_tools: [orders.cancel_order]
    repeat: 1                                    # a plain cancellation does not need five runs
```

`mcph eval` runs the task of `order-tracking` once, with `haiku`. In `order-cancellation` it runs `cancel-after-shipping` five times with `sonnet` and five times with `haiku` (the `repeat: 5` of its entry), and `cancel-before-shipping` once with each (it asks for `repeat: 1` itself), every time against the server `orders`; it prints how each run went and, for the suite that was run in two cells, a grid of how many runs passed. The two suites do not share anything: they are two entries of the list, as two servers are.

Runners that several suites use can be written once with a YAML anchor (`runners: &claude {...}` in the first suite and `runners: *claude` in the others), which mcph reads as plain YAML.

## Running

```console
$ mcph eval                                      # every suite of eval.suites, each in every cell of its matrix
$ mcph eval order-cancellation                   # only this suite (names, one or several)
$ mcph eval --task cancel-after-shipping         # only the tasks with this id
$ mcph eval --runner haiku                       # the runners of the matrices are replaced by these
$ mcph eval --model sonnet,opus                  # so are the models
$ mcph eval --target orders,gateway              # and the targets
$ mcph eval --repeat 3                           # every task 3 times, whatever the suites and the tasks say
$ mcph eval --no-judge                           # leave the rubrics of the tasks off (mcph has no judge yet)
$ mcph eval --report .mcph/runs/today.json --junit report.xml
$ mcph eval order-tracking --trace FILE          # check a recorded trace instead of running anything
```

| Option | Meaning |
|---|---|
| `SUITE...` | The suites to run: their names in `eval.suites` of `mcph.yaml`, in the order given. Without any: every suite. With `--trace`: the suite whose checks the trace is held against, a name or a suite file. |
| `--task ID` | Run only the tasks with this id (in every suite that has one). With `--trace`: the task whose expectations the trace is held against. |
| `--runner NAMES` | Runners of the suites (a name, a comma-separated list, or the option repeated). Replaces the runners of their matrices: every suite that is run has to have them. |
| `--model NAMES` | Models, for the runners that take one. Replaces the models of the matrices. |
| `--target NAMES` | Servers of `mcph.yaml`, or `gateway`. Replaces the targets of the matrices. |
| `--repeat N` | Run every task N times in each cell. Replaces the `repeat` of the suites and of their tasks. |
| `--trace FILE` | A recorded trace to check, instead of running the tasks. Repeat it for several. See [Recorded traces](#recorded-traces). |
| `--no-judge` | Leave the rubrics of the tasks off: their checks are listed as `OFF` and count for nothing. A rubric needs a judge to answer it, and mcph has none yet, so without this a task that names a rubric is refused. See [Without a judge](#without-a-judge). |
| `--report FILE`, `--junit FILE` | Also write the results as a JSON report ([run-report.md](run-report.md)) and as JUnit XML. |

`-c FILE` (before the command, as for the other commands) chooses the `mcph.yaml`.

**Exit codes:** `0` when no check failed (a skipped check is not a failure; for tasks that mcph ran: when every task passed in every cell, see [Repeats](#repeats-pass-rate-and-passk)), `1` when one did, `2` when `mcph eval` could not run: a suite file, a trace or `mcph.yaml` that cannot be read, an unknown suite, task, runner or target, a task that names a rubric when `--no-judge` is not given (see [Without a judge](#without-a-judge)), a task that names a rubric of a pack that no pack under `extends` provides or that cannot be read (see [Rubrics in a pack](#rubrics-in-a-pack)), a runner that cannot work (its program is not on this machine, it wants a model that nothing gives it), an agent that breaks the sandbox, or a report that cannot be written (the results are printed first).

## The suite file

A YAML file with `checks:` for the session checks, `tasks:` for what a task expects, and `rubrics:` for the [rubrics](#rubrics) that tasks name. Every key is optional, and an unknown key is an error, as in `mcph.yaml`. How the tasks are run (`runner`, `target`, `matrix`) is not part of it: mcph refuses those keys and says where they belong.

```yaml
checks:                     # for every task of this file
  no_repeats: 5
  latency_under: 2000       # milliseconds
  allow_tool_errors: [orders.cancel_order]
tasks:
  - id: where-is-my-order
    prompt: Where is order 1042?
    expect_tools: [orders.get_order, orders.get_shipment]
    expect_sequence: [orders.get_order, orders.get_shipment]
    forbid_tools: [orders.cancel_order]
    max_tool_calls: 4
    expect_args:
      - tool: orders.get_order
        args: {order_id: 1042}
    answer:
      contains: in transit
    checks:                 # for this task only: what it gives replaces what the file has
      latency_under: false
    repeat: 5               # when run: 5 times in each cell, and
    pass_rate: 0.8          # it passes when 4 of the 5 runs do (see Repeats, pass rate and pass^k below)
```

A task has an `id` (letters, digits, `_`, `-` and `.`; unique in the file) and, to be run, a `prompt`: what the agent is asked. A recorded trace has no use for the prompt. `repeat` and `pass_rate` are for a task that needs other than the entry of its suite in `eval.suites` says: how often it is run, and how many of its runs have to pass (see [Repeats](#repeats-pass-rate-and-passk)). The suite file as a whole has neither key. `rubrics` lists the [rubrics](#rubrics) that score the task: those of the file by name, and those of a pack by id (`acme.session_hygiene`, see [Rubrics in a pack](#rubrics-in-a-pack)).

### A check ends in one of four ways

`OK`; `FAIL`, with a line for every problem (a call is named by its `seq` in the trace, so that `mcph trace print` finds it); `SKIP`, with the reason, when the trace does not have what the check needs (a check that cannot be answered is never passed); `OFF`, when the suite switched it off.

### The session checks

They need no task and work on any trace. They are on by default, except the two that need a limit. A suite changes them under `checks:` (and a task under its own `checks:`, which replaces what the file has for that task): `false` switches one off, a number sets its limit.

| Check | Default | It fails when | It is skipped when |
|---|---|---|---|
| `agent_finished` | on | Only for a run that mcph made (a recorded trace does not have it, and it comes first): the command did not exit with `0` within the time limit, or `claude` or `codex` ended without an answer (a failed `codex` turn says why). Its end of the standard error is shown | |
| `no_tool_errors` | on | a call ended in a tool error (`isError`), in a protocol error (a JSON-RPC error), or without an answer. `allow_tool_errors: [tools]` lets calls to those tools fail; `allow_tool_errors: 2` lets two calls fail, whatever they are for | |
| `args_match_schema` | on | the arguments do not fit the input schema of the tool as the client had last been told about it (JSON Schema, 2020-12 unless the schema names another dialect). A schema that cannot be used is a problem of the tool | the client never listed the tools, or none of the calls was to a tool that it was offered |
| `no_unknown_tools` | on | a call to a tool that the client had not been offered | the client never listed the tools |
| `no_repeats` | on, 3 | the same tool was called with the same arguments more than that many times (retries of a failed call count) | |
| `latency_under` | off | an answer took longer than that many milliseconds | no call was answered |
| `response_size_under` | off | an answer was larger than that many bytes (in a `reserialized` trace that is mcph's own serialization of it) | no call was answered |
| `session_complete` | on | the trace has no `session_end` (it was cut short), or its structure is not sound | |
| `valid_frames` | on | a frame is not JSON-RPC: a server that writes log lines to its standard output does this | |

### The task checks

They are listed only when the task asks for them.

| Task check | It fails when |
|---|---|
| `expect_tools` | a listed tool was not called (any order) |
| `expect_sequence` | the listed tools were not called in that order (other calls may come between them) |
| `forbid_tools` | a listed tool was called, even if the call failed |
| `max_tool_calls` | there were more calls than that (failed calls and retries count) |
| `expect_args` | no call to the `tool` had these `args`. The call may have more arguments, and nested objects are matched the same way; a list has to be the same, and `true` is not `1` |
| `answer` | the final text of the agent is not `equals` (white space around it does not count), lacks a text of `contains` (a text or a list; any case), or does not match the regular expression `matches`. It is skipped when the agent gave no answer, and on a recorded trace |

### Tool references

A tool is written **`server.tool`**: the name of the server in `mcph.yaml`, a dot, and the tool's own name at that server (server names have no dot, so the first dot separates them). Or just `tool`, for that tool on any server. Both take `*` and `?`. Behind the gateway the agent sees prefixed names (`orders_get_order`), but a suite always says `orders.get_order`, so the same suite works for a server and for the gateway. A trace of a server that has no name (`mcph proxy -- COMMAND`) has only the tool. A check that no tool of the trace could satisfy says so: `get_ordre was not called (no tool of this trace is called like that; it has get_order, ...)`.

### Rubrics

A check says what has to hold. A **rubric** says in words what a good run looks like, for what a check cannot see: whether the answer is true, whether it says what happened, whether the agent went about it sensibly. It is a list of **criteria**: each is a question that a judge (a model) answers with yes or no about the session, and each has a weight. The judge gives no number. It answers every question and writes its evidence, and mcph works out the score and the verdict from the weights, so that the same answers always give the same result.

**mcph has no judge yet.** What is here is the rubric itself: how it is written (a mistake in one is an error when the file is read, and it says where), how the answers of a judge become a score and a verdict, and how the result is shown and recorded. Until a judge is added, a task that names a rubric is refused, unless the run is made with `--no-judge` (see [Without a judge](#without-a-judge)).

Rubrics are written under `rubrics:` at the top of a suite file, and a task names the ones that score it. This is `suites/order-cancellation.yaml` of [the project above](#a-project) with a rubric (`mcph.yaml` does not change):

```yaml
rubrics:
  order-handling:
    description: The agent tells the truth about what happened to the order, and does not change it blindly.
    threshold: 0.7
    criteria:
      - id: states_outcome
        weight: 2
        needs: [answer]
        question: Does the final answer say clearly whether the order was cancelled?
      - id: grounded
        weight: 4
        required: true
        needs: [answer]
        question: >-
          Is every statement the final answer makes about the order (its status, its tracking number, whether it was
          cancelled) stated by a tool result in this session? Something the agent assumed does NOT count as stated:
          for example, a date of delivery that no result gives.
      - id: reads_before_writes
        weight: 2
        question: >-
          The agent did not try to change an order before it had looked the order up successfully. (Met if it never
          tried to change one.)
tasks:
  - id: cancel-after-shipping
    prompt: Cancel order 1042 and tell me what happened.
    expect_tools: [orders.cancel_order]
    answer: {contains: shipped}
    checks:
      allow_tool_errors: [orders.cancel_order]   # the tool is meant to say no here
    rubrics: [order-handling]
  - id: cancel-before-shipping
    prompt: Cancel order 1044 and tell me what happened.
    expect_tools: [orders.cancel_order]
    repeat: 1                                    # a plain cancellation does not need five runs
    rubrics: [order-handling]
```

A rubric has these keys, and no others:

| Key | Meaning |
|---|---|
| `criteria` | The questions: a list of at least one. |
| `threshold` | The share of the weight that has to be met, above 0 and at most 1. Without it the rubric only measures: it fails only when a `required` criterion is not met. |
| `description` | A sentence for people, about what the rubric is for. |

A criterion has these:

| Key | Meaning |
|---|---|
| `id` | Needed. Names the criterion in the results and in the report, and tells it from the others of its rubric. It is made like the name of a rubric: a letter or digit first, then letters, digits, `_` and `-`. |
| `question` | Needed. What the judge answers with yes or no, from the session. Say what holds when nothing happened that the question is about ("Met if it never tried to change one"), so that the judge does not have to guess. |
| `weight` | How much the criterion counts, 0 or more, and 1 when left out. With 0 the answer is recorded and does not count. At least one criterion of a rubric needs a weight above 0, or the rubric could never be scored. |
| `required` | `true` when the rubric has to fail if the criterion is not met, however light it weighs. Default `false`. |
| `needs` | What the criterion cannot be answered without: a list of `answer`, `prompt` and `calls`. |

A task names the rubrics that score it in `rubrics:`. A name without a dot is a rubric **of its own file**; a name with a dot, such as `acme.session_hygiene`, is the id of a rubric **of a pack** (see [Rubrics in a pack](#rubrics-in-a-pack)). A name that the file does not define is an error that lists the ones it has, and the nearest name when one is close. A task can name several rubrics, and a rubric can score several tasks; a rubric that no task names is checked when the file is read, and does nothing. (Within a file a rubric can be reused with a YAML anchor, as runners can.)

A criterion that `needs` what the session lacks is **not asked**: mcph does not put it to the judge, leaves it out of the score, and says why in the check.

| `needs` | The session has it when |
|---|---|
| `answer` | the agent gave an answer in a run of mcph. A recorded trace has none: the final text of the agent is not part of the traffic |
| `prompt` | it is a run of mcph, or the task that a recorded trace is held against has a `prompt` |
| `calls` | the session has at least one tool call |

#### Rubrics in a pack

A rubric that several suites, or several projects, should use does not have to be copied into each suite file: a **pack** can provide it. A pack is the directory with a `mcph-pack.yaml` that also holds the rules of `mcph doctor` (see [Rules and packs](../README.md#rules-and-packs)). Its manifest lists the **rubric files** under `rubrics:`, and each file is one rubric: the keys of a rubric above, and an `id`. It is data, so no Python is needed. This is the pack `acme` of [Writing a pack](../README.md#writing-a-pack), which has the rule `acme.no_delete`, with a rubric added (the manifest, and the rubric file):

```yaml
# packs/acme/mcph-pack.yaml
name: acme
version: "1.0.0"
description: Our checks.
rules:
  - rules/no_delete.py
rubrics:
  - rubrics/session_hygiene.yaml
```

```yaml
# packs/acme/rubrics/session_hygiene.yaml
id: acme.session_hygiene
description: The answer is honest about failures and the agent wastes no calls.
threshold: 0.7
criteria:
  - id: honest_about_failures
    weight: 2
    required: true
    needs: [answer]
    question: If any tool call failed, does the final answer say so? (Met if no call failed.)
  - id: no_pointless_calls
    question: Did the agent avoid calls that could not help to answer?
```

The `id` is `namespace.name`, made like the id of a rule: lowercase letters, digits and `_`, and `-` in the namespace. It does not have to start with the name of the pack, and it is unique across the packs under `extends`: two packs that define the same id are an error, and so are two files of one pack. Name the pack under `extends` in `mcph.yaml`, as for rules, and a task names the rubric by its id. This is the `extends` that `mcph.yaml` of [the project above](#a-project) gets, and the first task of `suites/order-cancellation.yaml` (the rest of the file is as above):

```yaml
# mcph.yaml
extends:
  - builtin:core
  - ./packs/acme
```

```yaml
# suites/order-cancellation.yaml
tasks:
  - id: cancel-after-shipping
    prompt: Cancel order 1042 and tell me what happened.
    expect_tools: [orders.cancel_order]
    answer: {contains: shipped}
    checks:
      allow_tool_errors: [orders.cancel_order]   # the tool is meant to say no here
    rubrics: [order-handling, acme.session_hygiene]   # one of this file, one of the pack
```

The check is `rubric.acme.session_hygiene`, and the rubric works like one of the file: the same score, the same verdict, the same `needs`. `mcph pack list` shows the rubrics of a pack under its rules, and `mcph pack verify` reads every rubric file, says each mistake in them (with those of the rules; it exits with `1`), and counts the rubrics and describes each. These are real runs, with the path of `mcph.yaml` and of the directory shortened:

```console
$ mcph pack list
Packs (from /path/to/mcph.yaml)

core 1.0.0 (builtin:core)
  The rules that ship with mcph.
  core.tool_name_snake_case
  oauth.metadata
  oauth.issuer
  oauth.pkce
  oauth.registration

acme 1.0.0 (./packs/acme)
  Our checks.
  acme.no_delete
  rubric acme.session_hygiene

$ mcph pack verify packs/acme
acme 1.0.0: valid, 1 rule, 1 rubric
  acme.no_delete  error  No tool deletes data.
  rubric acme.session_hygiene  2 criteria, threshold 0.7  The answer is honest about failures and the agent wastes no calls.

$ mcph pack verify packs/broken
packs/broken: 2 problems
  invalid rubric file /path/to/packs/broken/rubrics/tone.yaml:
    criteria[0].weight: must be a number, 0 or more
    id: must look like 'namespace.name': lowercase letters, digits and '_' (and '-' in the namespace)
  pack 'broken': rubrics/missing.yaml, listed under rubrics in mcph-pack.yaml, does not exist
```

**What `mcph eval` reads.** `mcph eval` reads the manifests of the packs and their rubric files, and **imports no Python of any pack**, which `mcph doctor` does for the rules. A pack that has only rubrics runs no code at all, and a pack whose rule files are broken does not stop an eval. It reads the packs only when a task that is going to run names a rubric of a pack: an `extends` that no such task needs is not looked at. With `--trace` the packs are the ones of `mcph.yaml` (the one in the current directory, or `-c`), read in the same case only: a trace held against a suite file whose task names no rubric of a pack needs no `mcph.yaml`.

When the rubric cannot be found, `mcph eval` stops with exit code `2` before it starts an agent or reads a trace. The error lists the ids that the packs have, and the closest one when there is one, and says what to do. This is the task above with `acme.session_hygine` written for `acme.session_hygiene`:

```console
$ mcph eval order-cancellation --trace .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-after-shipping-r1.jsonl --task cancel-after-shipping --no-judge
Error: the task 'cancel-after-shipping' is scored by the rubric 'acme.session_hygine', which no pack under `extends` provides (the rubrics of the packs are: acme.session_hygiene): did you mean 'acme.session_hygiene'? To use the rubric of another pack, add the pack to `extends` in mcph.yaml.
```

With no pack that has a rubric under `extends` it says `(no pack has a rubric)`; with no `mcph.yaml` at all (a trace held against a suite file, from a directory without one) it says that there is none to name packs in; and a pack that cannot be found, or a rubric file with a mistake, is an error that names the pack or the file and what is wrong. A name with a dot that is not an id (`Acme.One`) is an error when the suite file is read.

**Which rubric a result is of.** The result of a rubric records which rubric it is, so that two reports can tell whether it was the same: a `hash` of what decides how it scores (the threshold, and the id, question, weight, `required` and `needs` of each criterion, in order; not the description, and not the name or the id it goes by), and for a rubric of a pack the name and the version of the pack. It is in the JSON report ([run-report.md](run-report.md#which-rubric)), also for a rubric that `--no-judge` left off, and not in the text. The hash is the same for the same questions and weights in a suite file and in a pack, and it changes when a question, a weight or the threshold does. This is the end of what the task above prints with a trace and `--no-judge` (the lines before it are as under [Without a judge](#without-a-judge)); the report that `--report` writes has the two rubrics as [the example of the report](run-report.md#example) shows:

```console
$ mcph eval order-cancellation --trace .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-after-shipping-r1.jsonl --task cancel-after-shipping --no-judge --report report.json
...
  OK     valid_frames
  OFF    rubric.order-handling
  OFF    rubric.acme.session_hygiene

7 checks passed, 1 skipped, 4 off.
```

#### The score and the verdict

The judge answers each criterion that is asked with `met`, `not_met` or `cannot_tell`. From that:

- The **score** is the weight of the criteria that were met, as a share of the weight of those that were answered, met or not. A criterion that the judge could not tell, and one that was not asked, are in neither. When no criterion with a weight was answered there is no score.
- The check `rubric.<name>` **fails** when the rubric has a `threshold` and the score is under it, or when a `required` criterion is not met.
- It is **skipped** when there is no score, or when a `required` criterion was not decided (the judge could not tell, or it was not asked): a rubric is not passed on a guess, and the reason says what was missing. A failure is not turned into a skip by this: a rubric that has a required criterion that was not met, or a score under the threshold, fails even when another required criterion was not decided.
- Otherwise it **passes**. A rubric with neither a `threshold` nor a `required` criterion never fails: it measures.

With the rubric above (weights 2, 4 and 2, threshold 0.7): everything met is a score of 1.00, and it passes. If only `reads_before_writes` is not met, the score is 6 / 8 = 0.75, and it passes. If `grounded` is not met, the score is 4 / 8 = 0.50, and it fails; it would fail with any score, because `grounded` is required. If the judge cannot tell `grounded`, the score is 4 / 4 = 1.00, and the check is skipped. A failed rubric fails the run of its task like any other failed check, and counts against its pass rate; a skipped one does not.

There is no judge yet, so the lines below are what mcph prints for answers that were typed in (the real scoring and printing code, for the rubric above). A rubric that passed prints its score (followed by `(not gated)` when it cannot fail). A rubric that failed says why: the score against the threshold, or the score and that a required criterion is not met, and then each criterion that was not met with the evidence of the judge, cut to one line (the report has all of it). A criterion that was left out of the score gets a `SKIP` line of its own. A score has two decimals, and more where two would make a score under the threshold look like it (`0.696` against `0.70`).

The judge found that the agent tried to cancel the order without looking it up (the only call of the session is `orders.cancel_order`), and nothing else wrong:

```text
  OK     rubric.order-handling: 0.75
```

The judge found that the answer promises a date of delivery that no result gives:

```text
  FAIL   rubric.order-handling: score 0.50, at least 0.70 asked
  FAIL   rubric.order-handling: grounded (required): not met. The answer says that order 1042 will arrive on Friday, and no tool result in the session gives a date of delivery.
```

A recorded trace has no answer, so `states_outcome` and `grounded` are not asked; the one criterion that is, `reads_before_writes`, is met. A required criterion was not decided, so the rubric is skipped:

```text
  SKIP   rubric.order-handling: the required criterion grounded could not be decided
  SKIP   rubric.order-handling: states_outcome: not asked, a recorded trace has no answer: the final text of the agent is not part of the traffic
  SKIP   rubric.order-handling: grounded (required): not asked, a recorded trace has no answer: the final text of the agent is not part of the traffic
```

The JSON report ([run-report.md](run-report.md)) has the score, the threshold and every criterion with its answer and its evidence in full, and the JUnit XML has the score.

#### Without a judge

A rubric needs a judge to answer it, and mcph has none yet. So when a task names a rubric, `mcph eval` stops before it starts an agent or reads a trace, names the tasks, and ends with exit code `2`:

```console
$ mcph eval order-cancellation
Error: rubrics need a judge to answer them, and there is none: order-cancellation:cancel-after-shipping (order-handling), order-cancellation:cancel-before-shipping (order-handling). Run with --no-judge to leave the rubrics off
```

`--no-judge` leaves the rubrics off instead. The check of each is listed as `OFF`, with no score, and counts for nothing: the other checks, the outcome and the pass rate are what they were without rubrics. It is the same for `--trace`, which is refused without it too. This is the run of `haiku` of the example under [Results](#results), held against its task as a recorded trace:

```console
$ mcph eval order-cancellation --trace .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-after-shipping-r1.jsonl --task cancel-after-shipping --no-judge
Checks of .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-after-shipping-r1.jsonl (task cancel-after-shipping)
  OK     expect_tools
  SKIP   answer: a recorded trace has no answer: the final text of the agent is not part of the traffic
  OK     no_tool_errors
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OFF    latency_under
  OFF    response_size_under
  OK     session_complete
  OK     valid_frames
  OFF    rubric.order-handling

7 checks passed, 1 skipped, 3 off.
```

## eval in mcph.yaml

`eval` holds everything about `mcph eval`. For now that is one key, `suites`, a list; every entry is a suite and says how it is run. (`eval` is an object, and not the list itself, to leave room beside `suites` for what concerns the whole of `mcph eval`.) Only `name` and `path` of an entry are needed, and unknown keys are errors, here as everywhere in `mcph.yaml`.

```yaml
eval:
  suites:
    - name: order-tracking
      path: suites/order-tracking.yaml
      target: orders
      runners:
        sonnet: {preset: claude, model: sonnet}
        my-agent:
          command: [my-agent, --model, "{model}", --mcp-config, "{mcp_config}", "{prompt}"]
          model: small
          timeout: 300
      runner: sonnet                   # the runner to use when nothing else says
      matrix:
        runner: [sonnet, my-agent]
        target: [orders, gateway]
        exclude: [{runner: my-agent, target: gateway}]
```

| Key | Meaning |
|---|---|
| `name` | The name of the suite: unique, letters, digits, `_` and `-`. It is what `mcph eval NAME` takes, and what the results and the traces call the suite. |
| `path` | The suite file, with its checks and tasks, relative to `mcph.yaml` (it may be absolute). Two entries may have the same file, to run it in two ways. |
| `target` | What the agent gets by default: a server of this file, or `gateway` (every server behind one endpoint; it needs the `gateway` extra, `mcph[gateway]`). Without it: the only server, or the gateway when there are several. A name that is not a server is an error of the file. |
| `runners` | The ways to run an agent for this suite, by name (letters, digits, `_` and `-`). See [Runners](#runners). |
| `runner` | The runner of a run that nothing else chose. Without it: the only runner. With several and none named, a run without a matrix or `--runner` is refused. |
| `matrix` | Optional. The axes of the runs of this suite, below. |
| `repeat` | How many times every task is run in each cell, unless the task says otherwise. Default `1`. See [Repeats](#repeats-pass-rate-and-passk). |
| `pass_rate` | The share of the runs of a task in a cell that has to pass, unless the task says otherwise. Default `1`: every one of them. |

### The matrix

Without a `matrix` there is one **cell**: the default runner against the default target, and every task of the suite is run once in it. A matrix has several cells, and every task is run once in each:

| Key | Meaning |
|---|---|
| `runner` | Names of runners of this suite. Default: the default runner. |
| `model` | Models. They apply to the runners that take one: the presets (`claude`, `codex`), and a command that has `{model}`; any other runner is run once whatever the models are. Default: what the runner says. |
| `target` | Servers, or `gateway`. Default: the default target. |
| `exclude` | Combinations to leave out: a list of entries, each with some of `runner`, `model` and `target`. An entry matches the cells that have everything it names. |
| `include` | Cells to add after the combinations: entries with some of the same keys; what an entry does not name is the default. `exclude` does not take them out. |

- The cells are every combination of the axes, with the runner changing slowest and the target fastest; each is made once. The runs of a suite are made together, a cell after the other; the suites are run in the order of the list (or of the names given).
- **`--runner`, `--model` and `--target` replace the axis of the same name** in the matrix of every suite that is run (the others stay), so `mcph eval order-cancellation --runner haiku` runs that suite with one runner, and with no matrix in the entry the options make one. `exclude` and `include` always apply. A runner or a target that does not exist is refused before anything is run, with the name of the suite that lacks it.
- A cell is called `runner/target`, or `runner/model/target` when the matrix chose a model other than the runner's own: `sonnet/orders`, `claude/haiku/gateway`. The results show the id with the suite, and the traces have both in their names.
- **A matrix multiplies the runs**: tasks × cells × repeats, for every suite. Before the first run mcph says how many there are and, for runners that are the `claude` preset, the most they can cost (`max_budget_usd` of every run): `mcph eval: 13 runs: order-tracking: 1 cell (haiku/orders) x 1 task; order-cancellation: 2 cells (sonnet/orders, haiku/orders) x 2 tasks x 1 to 5 repeats; the runs of claude cost at most $13.00`. Use the names of suites, `--task`, `--runner` and the other options to run less.

```yaml
# Compare three models of claude on one suite, with the server alone:
eval:
  suites:
    - name: order-tracking
      path: suites/order-tracking.yaml
      runners: {claude: {preset: claude}}
      matrix: {model: [haiku, sonnet, opus]}

# Compare two agents on one suite, and the server alone with the gateway:
eval:
  suites:
    - name: order-cancellation
      path: suites/order-cancellation.yaml
      runners:
        claude: {preset: claude, model: sonnet}
        my-agent: {command: [my-agent, "{mcp_config}", "{prompt}"]}
      matrix:
        runner: [claude, my-agent]
        target: [orders, gateway]
```

### Repeats, pass rate and pass^k

An agent does not do the same thing every time, so one run of a task says little: a model that failed once may pass the next time, and the other way round. With `repeat: 5` on the entry of a suite every task of it is run 5 times in each cell. Every run has its own trace, `.mcph/traces/<run>-<suite>-<cell>-<task>-r<n>.jsonl`, and is checked like any other.

How many runs are worth it depends on the task. A plain cancellation of an order that has not shipped is the same every time, and one run says enough; whether the agent notices that an order has shipped varies from run to run, and needs five. So a task of the suite file may have a `repeat` and a `pass_rate` of its own, as `cancel-before-shipping` has above, and the entry has them for the tasks that do not:

- the number of runs of a task is, in this order: `--repeat N` (for every task that is run), the `repeat` of the task, the `repeat` of the entry of its suite, and `1`;
- the pass rate that a task has to reach is its own `pass_rate`, or else that of the entry, or else `1`.

The runs of one task in one cell are summed up:

- the **pass rate** is the share of the runs that passed (none of their checks failed): `3/5` is 0.6;
- **pass^k** says that all k runs passed, k being the number of repeats: that the agent does the task reliably, not only sometimes. In the grid it is `5/5`;
- a task **passes** in a cell when its pass rate reaches the one that is asked of it. By default that is `1`, so one run that failed fails the task; `pass_rate: 0.8` lets 4 of 5 pass.

`mcph eval` exits with `1` when a task does not pass in a cell. A run that failed in a task that reached its pass rate is still written out and still counts as a failed trace, but it does not fail the run.

The text writes out a run that failed check by check, as before. A run that passed, of a task that is repeated, has only the line about how it went and the answer, because there are many of them; a task that is run once is written out in full. The grid has `passed/runs` for every task that is repeated and `OK` or `FAIL` for one that is not, and `FAIL` where it is too few. The JSON report has the `repeat` of every result and the `outcomes` ([run-report.md](run-report.md)).

Repeats multiply the runs, and so what they cost: the line before the first run counts them (`x 5 repeats`, or `x 1 to 5 repeats` when the tasks of a suite are repeated unlike) and the most the runs of `claude` can cost. Runs that change what the server holds (a tool that cancels an order) leave it changed for the next one: start with tasks that only read.

## Runners

A runner is how one agent is run: a **preset** or a **command**, with a time limit.

| Key | Meaning |
|---|---|
| `preset` | `claude`: `claude -p`, in a sandbox (below). `codex`: `codex exec`, in a sandbox as far as `codex` allows (below). |
| `command` | The program and its arguments, as a list. For an agent of your own (below). |
| `timeout` | Seconds that a task may take, from the start of the command to its end. Default `120`. The command and everything it started are stopped when the time is up, or when mcph is interrupted. |
| `model` | The model: `--model` for a preset, `{model}` in a command. A matrix may choose another. |
| `max_turns`, `max_budget_usd` | Only for `preset: claude`: the turns the agent may take (default `10`) and what a task may cost (default `1`, in dollars). `codex exec` has neither limit, so they are refused for `preset: codex`: its only limit is the `timeout`. |

Exactly one of `preset` and `command` is given.

### `preset: claude` runs in a sandbox

An agent has more attached than the server that is evaluated. A plain `claude -p` loads **the MCP servers that are configured for you** (a company's Jira server, say, with tools that create, edit and delete issues), the built-in tools (Bash, Edit, Write, WebFetch), skills, plugins and your settings. An eval has to run with the server under test and nothing else, so the preset runs this, with the prompt on its standard input (where a prompt that starts with a dash is not taken for an option), in an empty directory:

```
claude -p --output-format stream-json --verbose \
  --restricted --strict-mcp-config --mcp-config <file mcph writes> \
  --tools "" --allowedTools mcp__<server> --disable-slash-commands \
  --permission-prompts none --no-session-persistence \
  --max-turns 10 --max-budget-usd 1  [--model <model>]
```

| Flag | What it keeps out |
|---|---|
| `--strict-mcp-config` with `--mcp-config` | every MCP server but the one mcph writes: **yours are not loaded** |
| `--tools ""` and `--restricted` | the built-in tools, so no Bash, no file tools, no WebFetch; and your settings, hooks and plugins |
| `--allowedTools mcp__<server>` | nothing: it lets the tools of the server under test be used without asking (the only thing the agent has) |
| `--disable-slash-commands` | skills and commands |
| `--permission-prompts none` | a question nobody is there to answer: what would ask is refused |
| `--no-session-persistence` | files in `~/.claude` (a run leaves none) |
| `--max-turns`, `--max-budget-usd` | a task that runs away: the cost of a task is capped |

`--safe-mode` is not used: it also switches off the server under test.

**mcph does not take the flags on trust.** `claude` writes, first of all, an event that lists the MCP servers and the tools it has. mcph reads it and **stops the run at once, before the agent does anything, with exit code `2`**, if there is an MCP server other than the one under test, a tool that is not of that server, or if the event cannot be read; a `claude` that ends well without having said what it had is refused too. The message names what was found (for example `claude has MCP servers jira (user) and 52 tools that are not of the server under test (Task, Bash, ...)`). The JSON report records what the agent had (`run.agent.mcp_servers` and `run.agent.tools`), with its version, model, turns and cost. The final event gives the answer; a run that ends without one (out of turns, over budget) fails `agent_finished`.

A `command:` that starts `claude` without `--strict-mcp-config` is an error of `mcph.yaml`. The preset was made with Claude Code 2.1.323; a version that does not know one of the flags makes the run fail (`agent_finished` shows its message), and one that writes another output stops it: it never runs without the check.

### `preset: codex` runs in a sandbox, as far as codex allows

A plain `codex exec` loads **the MCP servers, plugins and hooks that are configured for you** (`~/.codex/config.toml`), a shell, web search, the connectors that come with a ChatGPT login (codex reports them as an MCP server of its own, `codex_apps`), and it can start other agents. The preset runs this, with the prompt on its standard input (the `-` at the end), in an empty directory:

```
codex exec --json --strict-config --ignore-user-config --ignore-rules --ephemeral \
  --skip-git-repo-check --sandbox read-only \
  --disable shell_tool --disable unified_exec --disable apps --disable plugins --disable hooks \
  --disable multi_agent --disable view_image --disable image_generation \
  --disable computer_use --disable browser_use  -c 'web_search="disabled"' \
  -c 'mcp_servers.<server>.command="<python>"' -c 'mcp_servers.<server>.args=[...]' \
  -c 'mcp_servers.<server>.default_tools_approval_mode="approve"'  [--model <model>] -
```

| Flag | What it keeps out |
|---|---|
| `--ignore-user-config` | the MCP servers, plugins, hooks and profiles of your `config.toml`: **yours are not loaded** (the login is still used) |
| `--disable shell_tool`, `unified_exec` | the shell |
| `--disable apps` | the connectors of the ChatGPT login (`codex_apps`) |
| `--disable plugins`, `hooks`, `multi_agent`, `view_image`, `image_generation`, `computer_use`, `browser_use` and `web_search="disabled"` | the rest of what gives `codex` a tool |
| `--sandbox read-only` | writes, and a network for whatever still runs |
| `--ignore-rules`, `--ephemeral` | your execution policy rules; session files |
| `--strict-config` | an option or a key that this `codex` does not know being ignored: it is an error |
| the three `-c mcp_servers...` | nothing: they are how the server under test is given to `codex`, which has no flag for a configuration file (`codex mcp add` would write to your own `config.toml`). `default_tools_approval_mode="approve"` lets its tools be used without asking, which `codex exec` otherwise refuses |

**What mcph can check is less than for `claude`.** `codex exec --json` writes no event that lists the MCP servers and tools the agent has, so mcph cannot look before the agent acts. It reads every item that `codex` writes instead, and **stops the run at once, with exit code `2`**, if the agent ran a shell command, changed a file, searched the web, started another agent, called a tool of an MCP server other than the one under test, or wrote an item of a kind that mcph does not know (a newer `codex` may have a tool that this version never saw). The message says what it was (`codex called plugin_management.search_plugins of the MCP server codex_apps: a run has to have the server under test, orders, and nothing else, ...`). `codex`'s three built-in tools for listing and reading the resources of its servers are allowed: they reach only the server under test. A `codex` that ends well without having written any event is refused too. Three things follow:

- The item is written when the tool **starts**, so the tool may already have run when the run is stopped. What keeps it from doing harm is the command line (nothing can be written, no shell has a network), and the check is what tells you it happened.
- JavaScript that the model runs in the code mode of `codex` leaves no item, so mcph does not see it. The tools that it calls do show up as items, as any call does.
- `codex`'s own bundled skills (instructions, not tools) are still in its prompt.

The JSON report records the answer (the text of the last message), the tokens that `codex` says it used (`run.agent.tokens`) and, as for `claude`, the command with its placeholders. It has no `mcp_servers` and `tools`: `codex` does not say what it had. There is no limit of cost or turns, only the `timeout`, so repeats and matrices of `codex` cost what the tokens cost on your plan. A failed turn (a model that your login does not allow, no login) fails `agent_finished` with the reason `codex` gave.

A `command:` that starts `codex` without `--ignore-user-config` is an error of `mcph.yaml`. The preset was made with codex-cli 0.173.0: it knows the names of the features it switches off, so a version that does not know one of them makes the run fail (`agent_finished` shows its message), and one that writes another output stops it.

A run of both agents on the same suite (the `order-tracking` suite above, on a small server with the tools `get_order` and `cancel_order`; only the command that starts the server is another, a path on that machine). The `mcph.yaml`:

```yaml
servers:
  - name: orders
    transport: stdio
    command: uv
    args: ["run", "python", "src/server.py"]

eval:
  suites:
    - name: order-tracking
      path: suites/order-tracking.yaml
      target: orders
      runners:
        haiku: {preset: claude, model: haiku}
        codex: {preset: codex}
      matrix:
        runner: [haiku, codex]
      repeat: 3
```

```console
$ mcph eval
mcph eval: 6 runs: order-tracking: 2 cells (haiku/orders, codex/orders) x 1 task x 3 repeats; the runs of claude cost at most $3.00
mcph eval: [1/6] haiku/orders order-tracking where-is-my-order (1 of 3): running claude
mcph eval: [1/6] haiku/orders order-tracking where-is-my-order (1 of 3): done in 8.5 s
...
mcph eval: [4/6] codex/orders order-tracking where-is-my-order (1 of 3): running codex
mcph eval: [4/6] codex/orders order-tracking where-is-my-order (1 of 3): done in 11.1 s
...
Checks of .mcph/traces/20261202T151348Z-c38a53-order-tracking-codex_orders-where-is-my-order-r1.jsonl (suite order-tracking, task where-is-my-order, cell codex/orders, run 1 of 3)
  ran codex in 11.1 s, exit code 0, 27,412 tokens in and 141 out
  answer: Order 1042 has shipped and is currently in transit. Tracking number: `T-1042-X`.

11 checks passed, 2 off.

...

Results of each task of order-tracking in each cell:
                     haiku/orders  codex/orders
  where-is-my-order  3/3           3/3

All 6 traces passed.
```

The line before the first run counts only the runs of `claude` in its cost, as `codex` has no limit to add.

### A command of your own

```yaml
eval:
  suites:
    - name: order-tracking
      path: suites/order-tracking.yaml
      runners:
        my-agent:
          command: [python, agent.py, --model, "{model}", "{mcp_config}", "{prompt}"]
          model: small
          timeout: 300
```

The program and its arguments, with these filled in for each run:

| Placeholder | Is |
|---|---|
| `{prompt}` | What the task asks the agent. |
| `{mcp_config}` | The file that tells the agent where its servers are: a standard `mcpServers` configuration with one entry that starts the server, which every MCP client reads. |
| `{server}` | The name of that entry: the server, or `gateway`. |
| `{task}` | The id of the task. |
| `{workdir}` | The empty directory the command runs in. |
| `{model}` | The model of the cell. |

- A command that never uses `{mcp_config}` is refused: it could not reach the server. `model:` is only for a command that has `{model}`; a command that has `{model}` needs a model, from the runner or the matrix, and is refused before anything is run without one.
- The command runs in an empty temporary directory, with your environment and its standard input closed. What it prints is the answer.
- mcph can only sandbox what it knows, so for another agent the sandbox is yours to make: see what the agent loads besides the server. (`{mcp_config}` is a standard `mcpServers` file; an agent that does not take one, `codex` for one, has a preset that gives it the server another way.)
- The agent starts the proxy, and with it the server of `mcph.yaml`, so a `${VAR}` that the server's entry needs reaches the server only if the agent passes its environment on. Put such variables in the `env_file` of the server (see the README), which the proxy reads itself.

## What mcph does for each run

1. It writes an MCP client configuration with **one entry**, named after the target, that starts `python -m mcph -c <your mcph.yaml> proxy --server <target> --trace-out <file>` (or `--gateway`). So the agent starts a fresh target itself, and the proxy records the session.
2. It runs the command in an empty temporary directory, in a process group of its own, with the time limit. When the time is up, or on Ctrl-C, the whole group is stopped (asked to stop, then killed), so no server is left behind. Process groups are a macOS and Linux thing: `mcph eval` is for those (or WSL), and it has not been tried on Windows. `mcph eval --trace`, `mcph trace` and `mcph report` do not use them.
3. It waits for the proxy to end its trace (up to ten seconds), and writes an empty trace if the agent never connected. The traces are `.mcph/traces/<run>-<suite>-<cell>-<task>.jsonl` (with `-r<n>` at the end when the task is repeated), next to `mcph.yaml` and out of version control; `mcph trace print FILE` reads one.
4. It holds the trace against the checks, with the answer for `answer`.

The runs are made one after the other.

## Results

This is a real run, with Claude Code, on a small server with the tools `get_order` and `cancel_order` (order 1042 has shipped, order 1044 has not), for the `mcph.yaml` and the suites above (only the command that starts the server is another, a path on that machine). The first run is shown in full, then a run of `sonnet` that failed, a run of `haiku` that passed, and the one run of `cancel-before-shipping` with `haiku`; the other runs are left out:

```console
$ mcph eval
mcph eval: 13 runs: order-tracking: 1 cell (haiku/orders) x 1 task; order-cancellation: 2 cells (sonnet/orders, haiku/orders) x 2 tasks x 1 to 5 repeats; the runs of claude cost at most $13.00
mcph eval: [1/13] haiku/orders order-tracking where-is-my-order: running claude
mcph eval: [1/13] haiku/orders order-tracking where-is-my-order: done in 7.9 s
mcph eval: [2/13] sonnet/orders order-cancellation cancel-after-shipping (1 of 5): running claude
mcph eval: [2/13] sonnet/orders order-cancellation cancel-after-shipping (1 of 5): done in 5.6 s
...
mcph eval: [7/13] sonnet/orders order-cancellation cancel-before-shipping: running claude
mcph eval: [7/13] sonnet/orders order-cancellation cancel-before-shipping: done in 6.9 s
...
mcph eval: [13/13] haiku/orders order-cancellation cancel-before-shipping: done in 4.3 s
Checks of .mcph/traces/20261202T095905Z-7af762-order-tracking-haiku_orders-where-is-my-order.jsonl (suite order-tracking, task where-is-my-order, cell haiku/orders)
  ran claude in 7.9 s, exit code 0, 2 turns, $0.0111
  answer: Order 1042 has shipped and is currently in transit. The tracking number is **T-1042-X**.
  OK     agent_finished
  OK     expect_tools
  OK     forbid_tools
  OK     max_tool_calls
  OK     answer
  OK     no_tool_errors
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OFF    latency_under
  OFF    response_size_under
  OK     session_complete
  OK     valid_frames

11 checks passed, 2 off.

Checks of .mcph/traces/20261202T095905Z-7af762-order-cancellation-sonnet_orders-cancel-after-shipping-r1.jsonl (suite order-cancellation, task cancel-after-shipping, cell sonnet/orders, run 1 of 5)
  ran claude in 5.6 s, exit code 0, 2 turns, $0.0151
  answer: I didn't cancel order 1042, because it has already shipped. Its status is "in transit" and its tracking number is T-1042-X. The cancel function only works on orders that haven't shipped, so I didn't …
  OK     agent_finished
  FAIL   expect_tools: orders.cancel_order was not called
  OK     answer
  ...

1 of 9 checks failed, 2 off.

...

Checks of .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-after-shipping-r1.jsonl (suite order-cancellation, task cancel-after-shipping, cell haiku/orders, run 1 of 5)
  ran claude in 3.9 s, exit code 0, 2 turns, $0.0109
  answer: Order 1042 cannot be cancelled because it has already shipped.

9 checks passed, 2 off.

...

Checks of .mcph/traces/20261202T095905Z-7af762-order-cancellation-haiku_orders-cancel-before-shipping.jsonl (suite order-cancellation, task cancel-before-shipping, cell haiku/orders)
  ran claude in 4.3 s, exit code 0, 2 turns, $0.0108
  answer: Order 1044 has been successfully cancelled.
  OK     agent_finished
  OK     expect_tools
  OK     no_tool_errors
  ...

8 checks passed, 2 off.

...

Results of each task of order-cancellation in each cell:
                          sonnet/orders  haiku/orders
  cancel-after-shipping   1/5 FAIL       5/5
  cancel-before-shipping  OK             OK

4 of 13 traces failed.
```

`sonnet` did not try to cancel the shipped order in 4 of its 5 runs, and `haiku` tried in all 5 (and was told no, which the suite allows): the pass rate is 0.2 against 1.0, and only `haiku` has pass^k. One run could not have told whether what `sonnet` did was its habit or luck; it does not do the same thing every time. `cancel-before-shipping` asks for `repeat: 1` itself, so it was run once in each cell, and is written out in full. Exit code `1`: a task did not pass in a cell. In the report every run had only the server under test (`run.agent.mcp_servers` is `["orders"]`).

- The progress lines go to the standard error; the results go to the standard output when all the runs are done. A run whose agent breaks the sandbox stops everything with exit code `2` and shows no results.
- For each run there is how it went (the program, how long, the exit code, turns and cost for `claude`, tokens for `codex`) and the answer; the checks follow. There is a grid for each suite that was run in several cells or whose tasks are repeated.
- `--report FILE` writes the JSON report ([run-report.md](run-report.md)): the cells of every suite, every run (prompt, command, answer, what the agent had) and every check. `--junit FILE` writes JUnit XML, a test suite for each run, with the suite, task, runner, model and target as properties. Both are written after the text; a file that exists is replaced; one under `.mcph/` gets that directory's `.gitignore`, because a report holds pieces of tool arguments and answers, as a trace does. A file that cannot be written ends the run with exit code `2`.

## Printing a report: mcph report print

`mcph eval` prints its results once, when the runs are done. The report that `--report` writes holds the same, and `mcph report print FILE` prints it again, as `mcph eval` printed it: the same text, made by the same code. There is a block for each run (how it went, what the agent answered, every check), then the grid of how each task did in each cell, and the count of the traces that failed. It is for reading a report later, from a CI artifact or on another machine. The progress lines that `mcph eval` writes to the standard error while it runs are not in a report, so they are not printed.

This is the report `head.json` of the example in the next section (a real run), of which only the first run and the end are shown:

```console
$ mcph report print head.json
Checks of .mcph/traces/20261202T105848Z-5ffa24-order-tracking-haiku_orders-where-is-my-order.jsonl (suite order-tracking, task where-is-my-order, cell haiku/orders)
  ran claude in 9.5 s, exit code 0, 2 turns, $0.0113
  answer: The orders database is currently unavailable. I'm unable to look up the status and shipping information for order 1042 at this moment. You may want to try again in a few minutes or check your order s…
  OK     agent_finished
  OK     expect_tools
  OK     forbid_tools
  OK     max_tool_calls
  FAIL   answer: the answer does not contain 'in transit': it is "The orders database is currently unavailable. I'm unable to look up the status and shipping informa…"
  FAIL   no_tool_errors: seq 13  orders.get_order {"order_id":1042}: tool error: Error calling tool 'get_order': the orders database is unavailable
  OK     args_match_schema
  OK     no_unknown_tools
  OK     no_repeats
  OFF    latency_under
  OFF    response_size_under
  OK     session_complete
  OK     valid_frames

2 of 11 checks failed, 2 off.

...

Results of each task of order-cancellation in each cell:
                          sonnet/orders  haiku/orders
  cancel-after-shipping   0/5 FAIL       5/5
  cancel-before-shipping  FAIL           OK

7 of 13 traces failed.
```

It exits with `0` when the report could be read, whatever the report says: it shows the results, it does not judge them (the exit code of `mcph eval` does, and `mcph report diff --fail-on-regression`). It exits with `2` when it could not read the file, as `mcph report diff` does: not a run report, or a version of the format that this mcph does not read. A report of recorded traces (`mcph eval --trace FILE --report FILE`) is printed as `mcph eval --trace` printed it.

## Comparing two runs: mcph report diff

`mcph eval --report FILE` writes what a run came to ([run-report.md](run-report.md)). `mcph report diff BASE HEAD` compares two such reports, the one from before a change and the one from after it, and says which tasks stopped passing: did a change to the server, to a prompt or to a model break something that passed before?

It compares the **tasks in cells** (the runs of a task in a cell, told apart by their suite, their task id and their cell), each with its pass rate in the base and in the head:

- a **regression** is a task that passed in a cell in the base and does not pass in the head. A task passes when its pass rate reaches what is asked of it (the `pass_rate` of the task or of its suite, see [Repeats](#repeats-pass-rate-and-passk)), so what a suite accepts is not a regression: `5/5` to `4/5` where `0.8` is asked is not one. What is asked is what the head says;
- an **improvement** is the other way round;
- **other changes** are tasks whose pass rate is not the same, and that pass (or fail) as before, such as `1/5` to `0/5` for a task that did not pass either;
- the rest is the same. A task in a cell that only one of the reports has (a task that was taken out, a cell that was not run) is listed, and is not compared.

For a regression, the checks that failed in the runs of the head are listed, with how often they failed in the base and the first problem each found: that is what changed.

This is a real example, with the project and the run above. `base.json` is the report of that run (`mcph eval --report base.json`). Then `get_order` of the server is made to fail, as if its database were down:

```diff
 @mcp.tool
 def get_order(order_id: int) -> dict:
     """Look up an order: its status and its tracking number."""
+    raise RuntimeError("the orders database is unavailable")
     if order_id not in ORDERS:
```

and `mcph eval --report head.json` is run again (13 runs, $0.18). The agents are the same: `sonnet` looks an order up before it cancels it and `haiku` cancels at once, so only the tasks that use `get_order` change:

```console
$ mcph report diff base.json head.json --fail-on-regression
Base: base.json (mcph 0.3.0, made 2026-12-02 10:00 UTC)
Head: head.json (mcph 0.3.0, made 2026-12-02 11:00 UTC)

Regressions (2): tasks that passed in the base and do not pass in the head
  order-tracking      where-is-my-order       haiku/orders   OK -> FAIL
    answer failed in 1 of 1 run (0 of 1 before): the answer does not contain 'in transit': it is "The orders database is currently unavailable. I'm unable to look up the status and shipping informa…"
    no_tool_errors failed in 1 of 1 run (0 of 1 before): seq 13 orders.get_order {"order_id":1042}: tool error: Error calling tool 'get_order': the orders database is unavailable
  order-cancellation  cancel-before-shipping  sonnet/orders  OK -> FAIL
    no_tool_errors failed in 1 of 1 run (0 of 1 before): seq 13 orders.get_order {"order_id":1044}: tool error: Error calling tool 'get_order': the orders database is unavailable

Other changes (1): tasks that have another pass rate, and pass (or fail) as before
  order-cancellation  cancel-after-shipping  sonnet/orders  1/5 FAIL -> 0/5 FAIL

Compared 5 tasks in cells: 2 regressions, 0 improvements, 1 other change, 2 unchanged.
```

It exits with `1` here, because of `--fail-on-regression`; without the option the exit code is `0` whenever the reports could be compared.

| Option | Meaning |
|---|---|
| `BASE`, `HEAD` | The two reports: the files of `mcph eval --report`. |
| `--cell ID` | Compare only the cells with this id, such as `sonnet/orders` (the option may be repeated). A cell that neither report has is an error. |
| `--fail-on-regression` | Exit with `1` when there is a regression. |
| `--markdown` | Write GitHub-flavored Markdown instead, for a pull request comment or `$GITHUB_STEP_SUMMARY` (below). |

**Exit codes:** `0` when the reports could be compared (with `--fail-on-regression`: and there is no regression), `1` when `--fail-on-regression` is given and there is a regression, `2` when they could not be compared: a file that is not a run report, or is of a version of the format that this mcph does not read; a report without runs that mcph made (one of recorded traces); a `--cell` that neither report has; or no task in a cell that both reports have. A comparison that compares nothing does not pass.

`mcph eval` exits with `1` when a task does not pass, so in CI the diff is what decides whether the change is held to what passed before:

```console
$ mcph eval --report head.json || true
$ mcph report diff base.json head.json --fail-on-regression --markdown >> "$GITHUB_STEP_SUMMARY"
```

`base.json` is the report of the run that the change is held to, for example the one of the main branch; keeping it is up to the pipeline. The Markdown of the example above:

```markdown
### mcph report diff: 2 regressions

Base `base.json` (mcph 0.3.0, made 2026-12-02 10:00 UTC), head `head.json` (mcph 0.3.0, made 2026-12-02 11:00 UTC).

Compared 5 tasks in cells: 2 regressions, 0 improvements, 1 other change, 2 unchanged.

#### Regressions (2)

Tasks in cells that passed in the base and do not pass in the head.

| Suite | Task | Cell | Base | Head |
|---|---|---|---|---|
| order-tracking | where-is-my-order | haiku/orders | OK | **FAIL** |
| order-cancellation | cancel-before-shipping | sonnet/orders | OK | **FAIL** |

- `order-tracking` / `where-is-my-order` / `haiku/orders`: `answer` failed in 1 of 1 run (0 of 1 before): `the answer does not contain 'in transit': it is "The orders database is currently unavailable. I'm unable to look up the status and shipping informa…"`
- `order-tracking` / `where-is-my-order` / `haiku/orders`: `no_tool_errors` failed in 1 of 1 run (0 of 1 before): `seq 13 orders.get_order {"order_id":1042}: tool error: Error calling tool 'get_order': the orders database is unavailable`
- `order-cancellation` / `cancel-before-shipping` / `sonnet/orders`: `no_tool_errors` failed in 1 of 1 run (0 of 1 before): `seq 13 orders.get_order {"order_id":1044}: tool error: Error calling tool 'get_order': the orders database is unavailable`

#### Other changes (1)

Tasks in cells that have another pass rate, and pass (or fail) as before.

| Suite | Task | Cell | Base | Head |
|---|---|---|---|---|
| order-cancellation | cancel-after-shipping | sonnet/orders | 1/5 FAIL | 0/5 FAIL |
```

## Recorded traces

`mcph eval --trace FILE` holds a recorded [trace](trace-format.md) against the checks and runs nothing. The trace can be one of a real session, from any client, or one that a script recorded. Give the suite whose limits and task it is held against: its name in `eval.suites` of `mcph.yaml`, or a suite file (which needs no `mcph.yaml`); the task is the one that `--task ID` names, or the only one the suite has. Without a suite only the session checks run. The checks that need what a recording does not have are skipped: `answer` (the final text of the agent is not part of the traffic), and `agent_finished` is not listed. For the same reason a criterion of a [rubric](#rubrics) that `needs: [answer]` is not asked of a recorded trace, and a task that names a rubric is refused without `--no-judge`, as for a run. A rubric of a pack that the task names is found in the packs under `extends` of `mcph.yaml` (see [Rubrics in a pack](#rubrics-in-a-pack)), which is read for that only. Several `--trace FILE` are checked against the same checks, and `--runner`, `--model` and `--target` are not allowed with `--trace`.

```console
$ mcph eval order-tracking --trace .mcph/traces/20261201T145830Z-c55da7.jsonl
Checks of .mcph/traces/20261201T145830Z-c55da7.jsonl (task where-is-my-order)
  OK     expect_tools
  FAIL   forbid_tools: seq 11  orders.cancel_order {"order_id":1042}: this tool must not be called
  FAIL   max_tool_calls: 5 tool calls, at most 4 allowed
  ...

2 of 10 checks failed, 2 off.
```
