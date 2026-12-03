# Rules

What `mcph doctor run` checks is a list of **rules**. This page says what a rule is, which rules `mcph` has, and how to choose which of them matter. How to run `doctor` and read its output is on [Running Doctor](doctor.md); the rules of your own are written as described in [Authoring Packs](../extending/authoring.md).

## What a rule is

A **rule** is one check of what a server exposes. It has:

- an **id**, `namespace.name`, such as `core.tool_name_snake_case`, which is how you refer to it in `mcph.yaml` and how a finding is labelled. Ids are unique across all the packs that are loaded.
- a **description**, the sentence `mcph doctor rules` shows.
- a **severity**: `warn` or `error`, what a finding of the rule counts as. The default is the rule's own, and you can change it for any rule (see below).
- the **check** itself, which looks at what the server listed (its name, its protocol version, its tools with their descriptions, schemas and annotations) and says what is wrong, one message for each problem. Nothing to say means `OK`. A rule never calls a tool.

Some rules apply to one kind of server only (the `oauth.*` rules to `http` servers, see [Authentication & OAuth](auth.md#oauth-checks)), and most need a connection, which is why they are `SKIP` for a server that could not be reached. A rule that reads only `mcph.yaml` still runs then.

Rules come from **packs**: `builtin:core` ships with `mcph`, and a project can add packs of its own, see [Using Packs](../extending/packs.md) and, to write a rule, [Authoring Packs](../extending/authoring.md).

## Choosing the rules

The rules come from the packs under `extends`. `builtin:core` is the pack that ships with `mcph`; `mcph doctor rules` lists what it has, with the severity each rule has now, and starts no server:

```console
--8<-- "examples/orders-server/outputs/6-doctor-rules.txt"
```

With more packs under `extends`, each rule is listed under the pack it comes from, in the order of `extends`. This is the project of [`examples/acme-pack`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack), which adds a pack of its own, `acme` (see [Using Packs](../extending/packs.md)):

```console
--8<-- "examples/acme-pack/outputs/2-doctor-rules.txt"
```

To change how serious a rule is, name it under `doctor.rules`, with `error`, `warn` or `off`:

```yaml title="mcph.yaml"
doctor:
  rules:
    core.tool_name_snake_case: error
    oauth.registration: off
```

The example has this section in `rules.yaml` (its `mcph.yaml` with the section added), so the commands below name it with `-c`. An unquoted `off` is fine, even though YAML itself would read it as `false`, and the words may be written in any case. `mcph doctor rules` now shows the default next to a setting that changed:

```console
--8<-- "examples/orders-server/outputs/7-doctor-rules-set.txt"
```

A rule that is `error` fails the run, and one that is `off` is listed as `OFF` and does not run:

```console
--8<-- "examples/orders-server/outputs/8-doctor-run-rules.txt"
```

```console
--8<-- "examples/docs-server/outputs/6-doctor-rules-off.txt"
```

(The second output is the [`docs-server`](https://github.com/mcp-harness-io/mcph/tree/main/examples/docs-server) example, with `core.tool_name_snake_case: off` and `oauth.registration: off`: `rules-off.yaml` of the example. The `oauth.*` rules only apply to an `http` server, and [Authentication & OAuth](auth.md#oauth-checks) says what they check.)

A rule id is checked against the loaded packs when the file is read, so a typo does not silently turn a rule off, and neither does a value that is not a severity (`invalid-unknown-rule.yaml` of the example has `oauth.registrations: off`, and `invalid-severity.yaml` has `core.tool_name_snake_case: strict`):

```console
--8<-- "examples/orders-server/outputs/12-config-unknown-rule.txt"
```

```console
--8<-- "examples/orders-server/outputs/13-config-bad-severity.txt"
```

Both exit with `2`.
