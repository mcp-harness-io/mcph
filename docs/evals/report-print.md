# Printing Reports

`mcph eval` prints its results once, when the runs are done. The report it writes ([Running Evals](running.md#what-mcph-writes); the format is on [Run Report](../reference/run-report.md)) holds the same, and **`mcph report print FILE` prints it again, as `mcph eval` printed it**: the same text, made by the same code. It is for reading a report later, from an artifact of CI or on another machine, without running anything and without an agent.

```console
$ mcph report print reports/base.json
```

There is a block for each run (how it went, what the agent answered, every check), then the grids of how each task did in each cell and of the mean scores of the rubrics, the line of each judge, and the count of the traces that failed. This is the report of the first run on [Running Evals](running.md), `reports/base.json` of the example. The first block and the end are shown; the whole output is below them:

```console
--8<-- "examples/eval/outputs/6a-report-print-one-run.txt"
```

```console
--8<-- "examples/eval/outputs/6b-report-print-grids.txt"
```

??? example "The whole output of `mcph report print reports/base.json`"

    ```console
    --8<-- "examples/eval/outputs/6-report-print.txt"
    ```

Two things differ from the run. The progress that `mcph eval` writes to the standard error while it runs is not in a report, so it is not printed. And a report that was made from recorded traces (`mcph eval --trace FILE --report FILE`) is printed as `mcph eval --trace` printed it.

`mcph report print` shows the results, it does not judge them: it exits with `0` whenever the report could be read, whatever it says. The exit code of `mcph eval` judges, and so does [`mcph report diff --fail-on-regression`](report-diff.md). It exits with `2` when it could not read the file: not a run report, or a version of the format that this `mcph` does not read.
