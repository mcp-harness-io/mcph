# Comparing Reports

You changed something: the server, the description of a tool, the model, the prompt of a task. Did it break anything that passed before? `mcph eval` writes what a run came to into a report ([Running Evals](running.md#what-mcph-writes)), and **`mcph report diff BASE HEAD` compares two of them**, the one from before the change and the one from after, and says which tasks stopped passing.

The example has the two. `reports/base.json` is the run of [Running Evals](running.md): the `orders` server as it is. For `reports/head.json` the server was made to fail, as if its database were down: `broken-server.py` is the same server whose `get_order` raises an error, and `broken.yaml` is the same `mcph.yaml` with that server in place of the good one. The run is the same suite, with the same agent:

```console
$ mcph -c broken.yaml eval orders --report reports/head.json
```

```console
--8<-- "examples/eval/outputs/3a-eval-broken-server-grids.txt"
```

`where-is-my-order` passed 1 of 2 before (enough, the suite asks for half) and now 0 of 2, and its rubric scores 0.50. `cancel-an-order` is as before. The progress and the blocks of the runs are in the whole output:

??? example "The whole output"

    ```console
    --8<-- "examples/eval/outputs/3-eval-broken-server.txt"
    ```

## The comparison

```console
--8<-- "examples/eval/outputs/7-report-diff.txt"
```

The tasks of the two reports are compared, a task being told by its suite, its id and its cell. What the comparison says:

- **Regressions:** a task that passed in the base and does not pass in the head. A task passes when its pass rate reaches what is asked of it, so what a suite accepts is not a regression: a fall from `2/2` to `1/2` that the suite allows is listed as another change. For a regression the checks that failed are listed, with how often (`failed in 2 of 2 runs (0 of 2 before)`) and the reason, and for a rubric the criteria that were not met.
- **Improvements:** a task that did not pass and now does.
- **Other changes:** the pass rate changed and the task passes or fails as before. 
- **Score changes:** the mean score of a rubric changed ([below](#scores)).

The last lines count them. The command exits with `0` when the reports could be compared, whatever they say. `--fail-on-regression` makes it **exit with `1` when there is a regression**, which is what a job of CI wants:

```console
--8<-- "examples/eval/outputs/8-report-diff-fail.txt"
```

That is `--fail-on-regression` with `--score-drop 0.2`, here with exit code `1`.

| Option | What it does |
|---|---|
| `--fail-on-regression` | Exit with `1` when a task that passed does not pass now (and, with `--score-drop`, when a mean score fell that much). |
| `--score-drop X` | Count a fall of the mean score of a rubric by `X` or more (a share of its weight: `0.1` is a tenth) as a regression, though the task still passes. |
| `--require-scores` | Exit with `1` when a rubric in a run of the head was skipped, so that it has no score. |
| `--cell ID` | Compare only the cells with this id, such as `haiku/orders` (repeat it for several). |
| `--markdown` | Write GitHub-flavored Markdown, for a comment of a pull request or `$GITHUB_STEP_SUMMARY`. |

## Scores

A task that names rubrics has a mean score for each in each cell ([Rubrics](rubrics.md#the-mean-score)), and the comparison puts the two reports' means side by side, for every rubric of every task in a cell that both have. The means that are not the same are listed under **Score changes**, with the change; the others are only counted. Here `order-handling` fell from 0.75 to 0.50 in `where-is-my-order`. A mean of fewer runs is not the same either: `1.00 (1/3)` is not `1.00`.

**A score is the word of a judge, and two scores mean the same only when they were made the same way.** When the judge (its kind and model), the version of the judge prompt or the rubric is not the same in the two reports, the scores of that rubric are **not comparable**: a line above everything says why, the means that differ are listed marked `(not comparable)` and not weighed, and pass and fail are compared as usual. The hash of a rubric covers its threshold and criteria (what they ask, their weights, `required` and `needs`), not its description; the name that `mcph.yaml` gives a judge does not matter.

- **`--score-drop X`** marks a fall of `X` or more as `DROP`, and with `--fail-on-regression` it fails the command like a regression: a rubric can say that a session got worse where no check can. A rise is no drop, and neither are scores that cannot be compared. When no mean can be compared at all, `--score-drop` is an error with exit code `2`: a gate that compares nothing must not pass.
- **`--require-scores`** lists the rubrics of the head that were skipped, with their runs and why, and exits with `1`. A rubric skipped in the base is not listed: it is the head that is held to something.
- A rubric that only one of the reports has a score for (a task that stopped naming it, or ran with `--no-judge`) is listed as *Scores only in the base* or *only in the head* and not compared.

## In a pull request

`--markdown` writes the same as GitHub-flavored Markdown, to paste into a comment of a pull request or to append to the summary of a job:

```console
--8<-- "examples/eval/outputs/9-report-diff-markdown.txt"
```

In a workflow it is one line, and the job fails when something regressed:

```bash
mcph report diff base.json head.json --markdown --fail-on-regression >> "$GITHUB_STEP_SUMMARY"
```

Where `base.json` comes from is yours to decide: the report of the run on `main`, kept as an artifact, is the usual choice.

## When it cannot compare

It exits with `2` when it could not compare: a file that is not a run report, or of a version this `mcph` does not read; a report without runs that `mcph` made (a report of recorded traces has none); a `--cell` that neither report has; no task in a cell that both have; or a `--score-drop` that is not between 0 and 1.
