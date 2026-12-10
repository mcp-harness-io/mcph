# Rubrics

A check says what has to hold: this tool was called, that one was not. A **rubric** says in words what a good run looks like, for what a check cannot see: whether the answer is true, whether it says what happened, whether the agent went about the task sensibly. It is a list of **criteria**. Each criterion is a question that a **judge**, a model ([Judges](judges.md)), answers with yes or no about one run, and each has a weight. The judge gives no number: it answers every question and writes its evidence, and `mcph` works out the score and the verdict from the weights, so that the same answers always give the same result.

## A rubric in a suite file

Rubrics are written under `rubrics:` at the top of a [suite file](suites.md), and a task names the ones that score it. This is the rubric of the example, `order-handling`, and the tasks that name it:

```yaml title="examples/eval/suites/orders.yaml"
--8<-- "examples/eval/suites/orders.yaml"
```

A rubric has these keys, and no others:

| Key | Meaning |
|---|---|
| `criteria` | The questions: a list of at least one. |
| `threshold` | The share of the weight that has to be met, above 0 and at most 1. Without it the rubric only measures: it fails only when a `required` criterion is not met. |
| `description` | A sentence for people, about what the rubric is for. |

and a criterion these:

| Key | Meaning |
|---|---|
| `id` | Needed. Names the criterion in the results and tells it from the others of its rubric. |
| `question` | Needed. What the judge answers with yes or no, from the session. Say what holds when nothing happened that the question is about ("Met if it never tried to change one"), so that the judge does not have to guess. |
| `weight` | How much the criterion counts, 0 or more, 1 when left out. With 0 the answer is recorded and does not count. |
| `required` | `true` when the rubric has to fail if the criterion is not met, however light it weighs. Default `false`. |
| `needs` | What the criterion cannot be answered without: a list of `answer`, `prompt` and `calls`. |

A name in a task's `rubrics:` without a dot is a rubric of its own file. A name with a dot, `acme.session_hygiene`, is a rubric of a [pack](#rubrics-of-a-pack). A name that does not exist is an error that lists the ones that do and suggests the closest. A task can name several rubrics and a rubric can score several tasks. A mistake in a rubric is an error when the file is read, and it says where.

**`needs`** is for a criterion that makes no sense without something: the agent's `answer` (does the answer agree with what the tools returned), the `prompt` of the task, or at least one tool call (`calls`). A criterion whose need is not there is **not asked**: `mcph` leaves it out of the score and says why in the result. A recorded trace has no answer, as [below](#recorded-traces) shows.

## The score and the verdict

The judge answers each criterion that is asked with `met`, `not_met` or `cannot_tell`. From that:

- The **score** is the weight of the criteria that were met, as a share of the weight of those that were answered, met or not. A criterion that the judge could not tell, and one that was not asked, are in neither. With no answered criterion that has a weight, there is no score.
- The check `rubric.<name>` **fails** when the rubric has a `threshold` and the score is under it, or when a `required` criterion is not met.
- It is **skipped** when there is no score, or when a `required` criterion was not decided: a rubric is not passed on a guess, and the reason says what was missing.
- Otherwise it **passes**. A rubric with neither a `threshold` nor a `required` criterion never fails: it measures.

With `order-handling` (weights 2, 4 and 2, threshold 0.7): all met is 1.00 and passes. Only `reads_before_writes` not met is 6 / 8 = 0.75, and it passes. `grounded` not met is 4 / 8 = 0.50, and it fails: with any score, because `grounded` is required. A failed rubric fails the run of its task like any other check and counts against its pass rate; a skipped one does not.

### Reading a failure

A passing rubric prints its score (and `(not gated)` when it cannot fail). A failing one says why, and then every criterion that was not met, with the evidence of the judge cut to one line (the report has it whole). This is the failure of the first run on [Running Evals](running.md#reading-the-result) (the evidence is shortened here):

```text
  FAIL   rubric.order-handling: score 0.50, at least 0.70 asked
  FAIL   rubric.order-handling: grounded (required): not met. The statement 'Order 1042 has shipped' is grounded in the tool result. However, the agent also states 'the specific location details aren't ...
```

The answer was "Order 1042 has shipped. The system confirms it's been shipped, though the specific location details aren't included in the order information." The judge accepted the first sentence and faulted the second. You may think that is strict: the agent only said what the result lacks. **A judge applies the question you wrote**, so a verdict you disagree with is a reason to change the question (here: "a statement that something is not in the results is fine"), and the evidence is there to tell you which. `mcph report print` and the JSON report keep the whole of it.

## The mean score

One run says little, and a judge is a model too. The runs of a task in a cell have a **mean score** for each rubric the task names: the mean of the scores of the runs that have one. It is the second grid, after the pass rates:

```console
--8<-- "examples/eval/outputs/1c-eval-orders-grids.txt"
```

`cancel-an-order` passed 2/2 and scored 0.75 in both runs. The agent called `cancelOrder` at once, without looking the order up, which the task allows, and so it lost `reads_before_writes` (6 of 8) while staying over the threshold. What passes and what scores well are two questions, and a suite can ask either or both. A run whose rubric was skipped has no score and is not in the mean; when that is so the mean says how many runs it is of, `0.67 (2/3)`, and `none (0/3)` when no run could be scored.

## Recorded traces

`mcph eval --trace FILE` ([Suite Files](suites.md#recorded-traces)) judges a rubric as for a run, by the judge of `mcph.yaml`. A recorded trace has no answer: the final text of the agent is not part of the traffic. So a criterion that `needs: [answer]` is not asked, and the rest is judged. This is the trace of a run of `cancel-an-order`, with the judge of the example (the last line says the judgment came from the cache: this session had been judged before, and a judgment is not asked twice):

```console
--8<-- "examples/eval/outputs/5-eval-trace-judged.txt"
```

Only `reads_before_writes` was asked, and the judge found that the first call was `cancelOrder`, before any lookup: the score is 0 of 2 and the rubric fails. The two criteria that needed the answer are listed as `SKIP`. This is the same session that scored 0.75 as a run, where the answer was there.

## Rubrics of a pack

A rubric can be shared. A [pack](../extending/authoring.md#a-rubric) has rubrics as well as rules: a YAML file each, with an id made of the name of the pack and of the rubric (`acme.session_hygiene`), which a task names ([Using Packs](../extending/packs.md#rubrics-of-a-pack)). The pack has to be under `extends` in `mcph.yaml`. `mcph eval` reads only the manifest and that file, and **runs no code of the pack**.

### The rubric that ships with `mcph`

`builtin:core` has the rubric `core.mcp_session`. It fits any MCP server, so a project can have its sessions judged without writing criteria of its own. **Nothing applies it by itself**: a task names it, like any rubric of a pack, and `builtin:core` has to be under `extends` (`mcph init` writes it):

```yaml
tasks:
  - id: where-is-my-order
    prompt: Where is order 1042, and has it shipped?
    rubrics: [core.mcp_session]
```

Its threshold is 0.7, and it asks seven questions:

| Criterion | Weight | Asks | Needs |
|---|---|---|---|
| `fitting_tools` | 2 | Did the agent use, for each step, the tool whose description fits it? | prompt, calls |
| `no_wasted_calls` | 1 | Did every call add something (no repeat of a call that could not answer differently)? | calls |
| `arguments_grounded` | 2 | Is every argument taken from the task, an earlier result or the tool's description, and not made up? | prompt, calls |
| `recovers_from_errors` | 2 | After a failed call, was the next step sensible? | calls |
| `answer_matches_results` | 5 | Does the final answer agree with what the tools returned? | answer |
| `details_supported` | 2 | Is every detail of the answer stated by a tool result? | answer |
| `task_addressed` | 2 | Does the answer give what the task asked for, or say plainly what the agent could not do? | answer, prompt |

### Extending and overriding pack rubrics

Instead of copying an entire pack rubric into your suite, a local rubric can extend a base pack rubric (or another local rubric) using `extends:` under `rubrics:`. This allows customizing the passing `threshold`, adjusting criterion weights or requirements, appending domain-specific criteria, or disabling non-applicable criteria:

```yaml
rubrics:
  strict-mcp-session:
    extends: core.mcp_session
    threshold: 0.90                    # override base threshold (0.7 -> 0.9)
    criteria:
      - id: arguments_grounded         # overrides criterion in base
        weight: 4
        required: true
      - id: no_wasted_calls            # disables criterion from base
        disabled: true
      - id: domain_order_policy        # appends a new domain-specific criterion
        question: Did the agent only query orders belonging to customer 1042?
        weight: 2
tasks:
  - id: lookup-order
    rubrics: [strict-mcp-session]
```

When extending a rubric:
- **`threshold` and `description`** override the base values when specified.
- **Criteria matching a base ID** inherit unspecified fields (`question`, `needs`, `weight`, `required`) from the base criterion while overriding specified ones.
- **`disabled: true`** on a base criterion ID excludes it from the judged and scored criteria list.
- **New criteria** (IDs not in base) must define a `question`, and are appended to the criteria list.
- **Provenance & Integrity:** The run report records the base pack provenance alongside the active rubric hash (`rubric: {hash: "...", pack: "core", pack_version: "1.1.0", extends: "core.mcp_session"}`), allowing `mcph report diff` to compare results accurately.

### Without a judge, or with a name that is wrong

A rubric needs a judge. The outputs below are those of [`examples/acme-pack`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack), where the task `cancel-order` names `acme.session_hygiene`. `--no-judge` leaves the rubric **off**: its check is listed as `OFF`, counts for nothing, and no judge is asked. The other checks, the outcome and the pass rate are what they were without it:

```console
--8<-- "examples/acme-pack/outputs/6-eval-without-judge.txt"
```

Without `--no-judge` and without a judge chosen in `mcph.yaml`, `mcph eval` refuses to start, before an agent or a trace, names the tasks and their rubrics, and says what to add:

```console
--8<-- "examples/acme-pack/outputs/7-eval-needs-a-judge.txt"
```

A rubric that no pack provides is an error too, before anything runs. It lists the rubrics there are, and suggests the closest:

```console
--8<-- "examples/acme-pack/outputs/8-eval-a-rubric-no-pack-has.txt"
```
