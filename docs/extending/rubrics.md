# Pack Rubrics

Packs can provide evaluation rubrics for qualitative scoring with LLM judges during `mcph eval`.

## Defining a pack rubric

A rubric of a pack is a YAML file with criteria, thresholds, weights, and requirements. It defines an `id` prefixed with the pack namespace (`namespace.name`):

```yaml title="examples/acme-pack/packs/acme/rubrics/session_hygiene.yaml"
--8<-- "examples/acme-pack/packs/acme/rubrics/session_hygiene.yaml"
```

The rubric file is listed under `rubrics:` in `mcph-pack.yaml`:

```yaml title="mcph-pack.yaml"
name: acme
version: "1.0.0"
rubrics:
  - rubrics/session_hygiene.yaml
```

A pack rubric is pure data: `mcph eval` reads only the manifest and rubric YAML files without importing or running pack Python code.

## Using a pack rubric

A task in a suite file references a pack rubric by its id under `checks:`:

```yaml title="suites/hygiene.yaml"
tasks:
  - id: cancel-order
    prompt: Cancel order 1043 and tell me what happened.
    checks:
      - expect_tools: [cancelOrder]
      - acme.session_hygiene
```

Projects using the pack choose the judge to evaluate the rubric under `eval: judges:` and `eval: judge:` in `mcph.yaml` (see [Judges](../evals/judges.md)).

## Extending pack rubrics

Suite files can extend and customize standard pack rubrics using `extends: namespace.name`:

```yaml title="suites/orders.yaml"
rubrics:
  strict-hygiene:
    extends: acme.session_hygiene
    threshold: 0.90
    criteria:
      - id: honest_about_failures
        weight: 4
      - id: domain_policy
        weight: 2
        question: Did the agent only query orders for customer 1042?
```

For more on rubric scoring and criteria syntax, see [Rubrics](../evals/rubrics.md).
