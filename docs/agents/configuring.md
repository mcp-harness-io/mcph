# Configuring Agents

Define reusable, named agents under the top-level `agents:` section in `mcph.yaml`.

Named agents provide a single, unified agent definition shared across:

- **Interactive testing:** `mcph agent test --agent <name>`
- **Eval suite runners:** `eval.suites[].runner` and test matrices `matrix.runner: [...]`
- **Rubric judges:** `eval.judge`, suite-level `judge:`, and `mcph eval run --judge <name>`

```yaml title="mcph.yaml"
agents:
  haiku:
    preset: claude
    model: haiku
  luna:
    preset: codex
    model: gpt-6-luna
  sonnet:
    preset: claude
    model: sonnet
    max_budget_usd: 0.50
  custom:
    command: [my-agent, --model, "{model}", --mcp-config, "{mcp_config}", "{prompt}"]
    model: small
    timeout: 300
```

## Syntax & Formats

The `agents:` section supports both map and list formats:

=== "Map syntax"
    ```yaml
    agents:
      haiku: {preset: claude, model: haiku}
      luna: {preset: codex, model: gpt-6-luna}
    ```

=== "List of single-key mappings"
    ```yaml
    agents:
      - haiku: {preset: claude, model: haiku}
      - luna: {preset: codex, model: gpt-6-luna}
    ```

=== "List of named objects"
    ```yaml
    agents:
      - name: haiku
        preset: claude
        model: haiku
      - name: luna
        preset: codex
        model: gpt-6-luna
    ```

Agent names must start with a letter or digit and contain only letters, digits, `_` and `-`.

---

## Agent Configuration Options

| Option | Type | Default | Description |
|---|---|---|---|
| `preset` | `claude` \| `codex` \| `replay` \| `openai` \| `anthropic` \| `ollama` | `None` | Use a built-in runner/judge preset (see [The Sandbox & Presets](sandbox.md), [Eval Runners](../evals/runners.md), and [Judges](../evals/judges.md)). Required if `command` is not set. |
| `command` | `list[str]` | `None` | Custom agent command and arguments. Required if `preset` is not set. |
| `trace` | `string` | `None` | For `preset: replay`: file, directory, or path pattern (`{task}`) containing recorded traces to evaluate offline. |
| `model` | `string` | `None` | Model passed to `--model` for presets or filled into `{model}` in `command`. |
| `url` | `string` | `None` | Custom endpoint base URL for API presets (`openai`, `anthropic`, `ollama`). |
| `api_key` | `string` | `None` | Environment variable reference for API authentication (`${NAME}`). |
| `batch` | `boolean` | `false` | When used as a judge with API presets: use provider Batch APIs for a 50% token cost discount. |
| `timeout` | `float` | `120.0` | Maximum time in seconds for an execution or judgment. |
| `max_turns` | `integer` | `10` | Only for `preset: claude`: maximum interaction turns (`--max-turns`). |
| `max_budget_usd` | `float` | `None` | Only for `preset: claude`: maximum budget in dollars (`--max-budget-usd`). |
| `samples` | `integer` | `1` | When used as a judge: how many samples to collect for consensus voting. |
| `concurrency` | `integer` | `4` | When used as a judge: maximum concurrent judgment requests. |
| `max_result_chars` | `integer` | `2000` | When used as a judge: maximum characters of tool output provided. |

---

## Custom Command Agents

When defining a custom agent with `command:`, `mcph` fills in placeholders when starting the process:

- `{prompt}`: What the agent is asked to do.
- `{mcp_config}`: Path to the generated MCP configuration file containing the target server/gateway.
- `{server}`: Name of the server entry in the configuration.
- `{model}`: The model name (from the agent definition, test matrix, or CLI option).
- `{task}`: The evaluation task ID.
- `{workdir}`: Temporary working directory for the task run.

```yaml
agents:
  my-runner:
    command: [my-agent, --model, "{model}", --config, "{mcp_config}", "{prompt}"]
    model: deepseek-coder
    timeout: 180
```

When used as an eval runner or with `mcph agent test`, a custom `command` must contain `{mcp_config}` so the agent knows how to connect to the MCP server.

---

## Using Agents Across mcph

### 1. Interactive Testing (`mcph agent test`)

Run single-prompt checks with any defined agent by name:

```console
$ mcph agent test --agent haiku --prompt "Cancel order 1042"
$ mcph agent test --agent luna --prompt "Where is order 1042?"
```

See [Interactive Testing](client-test.md) for full options.

### 2. Eval Runners & Test Matrices

Suites in `eval.suites` reference agents from `agents:` as their runners or matrix axes:

```yaml
agents:
  haiku: {preset: claude, model: haiku}
  luna: {preset: codex, model: gpt-6-luna}

eval:
  suites:
    - name: orders
      path: suites/orders.yaml
      target: orders
      runner: haiku

    - name: orders-matrix
      path: suites/orders.yaml
      target: orders
      matrix:
        runner: [haiku, luna]
        model: [fast, standard]
```

Suite-local `runners:` are still supported for suite-specific runner definitions or overrides. See [Eval Runners](../evals/runners.md).

### 3. Rubric Judges

Judges reference agents directly by name:

```yaml
agents:
  haiku: {preset: claude, model: haiku}
  sonnet: {preset: claude, model: sonnet}

eval:
  judge: haiku
  suites:
    - name: orders
      path: suites/orders.yaml
      judge: sonnet
```

See [Judges](../evals/judges.md) for how judgments are scored and cached.
