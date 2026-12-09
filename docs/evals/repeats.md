# Repeats & Matrix

The entry of a suite under `eval: suites:` in `mcph.yaml` says **how** a [suite file](suites.md) is run: against which server, with which agent, how many times, and how many of the runs have to pass. An agent does not do the same thing every time, so one run of a task says little: a model that failed once may pass the next time, and the other way round. This page is about asking more than once, and about asking several agents.

```yaml title="examples/eval/mcph.yaml (cut)"
agents:
  haiku: {preset: claude, model: haiku}
  luna: {preset: codex, model: gpt-6-luna}

eval:
  suites:
    - name: orders
      path: suites/orders.yaml
      target: orders
      runner: haiku
      repeat: 2
      pass_rate: 0.5
```

| Key | Meaning |
|---|---|
| `name` | The name of the suite: unique, letters, digits, `_` and `-`. It is what `mcph eval NAME` takes, and what the results and the traces call the suite. |
| `path` | The suite file, relative to `mcph.yaml`. Two entries may have the same file, to run it in two ways. |
| `target` | What the agent gets: a server of the file, or `gateway` for every server behind one endpoint (it needs `mcph[gateway]`, see [The Gateway](../proxy/gateway.md)). Without it: the only server, or the gateway when there are several. |
| `runners` | The agents, by name: [Eval Runners](runners.md). |
| `runner` | The runner of a run that nothing else chose. Without it: the only runner. |
| `matrix` | The axes of the runs, [below](#the-matrix). |
| `repeat`, `pass_rate` | How often every task is run, and how many of the runs have to pass: [below](#repeats-and-the-pass-rate). |
| `judge` | The judge of the rubrics of this suite: [Judges](judges.md#which-judge). |

`eval` is an object with `suites` under it, and not the list itself, to leave room beside it for what concerns all of `mcph eval`: that is where `judges` and `judge` are.

## Repeats and the pass rate

With `repeat: 2` every task of the suite is run twice in each cell. Every run has its own trace and is checked like any other. How many runs are worth it depends on the task: a plain cancellation of an order is the same every time and one run says enough; whether the agent reads a result carefully varies, and needs more. So a task of the suite file may have a `repeat` and a `pass_rate` of its own, and the entry has them for the tasks that do not:

- The number of runs of a task is, in this order: `--repeat N` (for every task that is run), the `repeat` of the task, the `repeat` of the entry, and `1`.
- The pass rate a task has to reach is its own `pass_rate`, or else that of the entry, or else `1`.

The runs of one task in one cell are summed up. The **pass rate** is the share of the runs that passed (none of their checks failed): `3/5` is 0.6. A task **passes** in a cell when its pass rate reaches the one asked of it. The default is `1`: every run has to pass, which is **pass^k**, the agent does the task reliably and not only sometimes. `pass_rate: 0.8` lets 4 of 5 pass, and `pass_rate: 0.5` is what `orders` asks above, so that one of the two runs of `where-is-my-order` failing does not fail the task:

```console
--8<-- "examples/eval/outputs/1c-eval-orders-grids.txt"
```

`mcph eval` exits with `1` when a task does not pass in a cell. A run that failed in a task that reached its pass rate is still written out and counts as a failed trace (the last line), but it does not fail the command. Choose the pass rate for what you want to know: `1` for "never fails" (a gate for a change), less for "mostly works" (a measure of how good an agent is at it).

Repeats multiply the runs and so what they cost: the plan line counts them (`x 2 repeats`, or `x 1 to 5 repeats` when the tasks are repeated unlike), and `claude` runs are bounded by their `max_budget_usd`. A server that keeps its state somewhere (a database, a remote service) keeps what a run changed for the next one, so begin with tasks that only read.

## The matrix

Without a `matrix` there is one **cell**: the default runner against the default target, and every task is run in it. A matrix makes several cells, and every task is run in each:

| Key | Meaning |
|---|---|
| `runner` | Names of runners of this suite. Default: the default runner. |
| `model` | Models. They apply to the runners that take one: the presets, and a command that has `{model}` (see [Eval Runners](runners.md)). |
| `target` | Servers, or `gateway`. Default: the default target. |
| `exclude` | Combinations to leave out: a list of entries, each with some of `runner`, `model` and `target`. An entry matches the cells that have everything it names. |
| `include` | Cells to add after the combinations, with some of the same keys. `exclude` does not take them out. |

The cells are every combination of the axes, each made once. A cell is called `runner/target`, or `runner/model/target` when the matrix chose a model other than the runner's own (`sonnet/orders`, `claude/haiku/gateway`); the results and the traces show it.

The second suite of the example runs the same file with **two agents side by side**, `claude` on `haiku` and `codex` on `gpt-6-luna`, for the one task:

```yaml title="examples/eval/mcph.yaml (cut)"
agents:
  haiku: {preset: claude, model: haiku}
  luna: {preset: codex, model: gpt-6-luna}

eval:
  suites:
    - name: orders-compare                    # the same file, run in a matrix of two agents
      path: suites/orders.yaml
      target: orders
      matrix:
        runner: [haiku, luna]
```

```console
--8<-- "examples/eval/outputs/2a-eval-compare-grids.txt"
```

There is a column for each cell, and the second grid scores the same rubric in each. Both agents answered "shipped" and called the right tool; the judge faulted both on a statement that no result gave. ([Rubrics](rubrics.md#reading-a-failure) looks at such a verdict.) The progress lines and the block of each run are in the whole output:

??? example "The whole output"

    ```console
    --8<-- "examples/eval/outputs/2-eval-compare.txt"
    ```

Other matrices (these are not in the example: they would call more models):

```yaml
eval:
  suites:
    # Three models of claude on one suite, with the server alone:
    - name: orders-models
      path: suites/orders.yaml
      runners: {claude: {preset: claude}}
      matrix: {model: [haiku, sonnet, opus]}

    # Two agents, the server alone and behind the gateway, without one combination:
    - name: orders-agents
      path: suites/orders.yaml
      runners:
        claude: {preset: claude, model: sonnet}
        my-agent: {command: [my-agent, "{mcp_config}", "{prompt}"]}
      matrix:
        runner: [claude, my-agent]
        target: [orders, gateway]
        exclude: [{runner: my-agent, target: gateway}]
```

### Choosing cells from the command line

`--runner`, `--model` and `--target` **replace the axis of the same name** in the matrix of every suite that is run, so `mcph eval orders-models --model haiku` runs that suite with one model, and with no matrix in the entry the options make one. `exclude` and `include` always apply. A runner or a target that does not exist is refused before anything runs, with the name of the suite that lacks it. `--task` and the names of suites also run less.

**A matrix multiplies the runs**: tasks, times cells, times repeats, for every suite. Read the plan line before the first run: it counts them.
