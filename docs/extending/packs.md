# Using Packs

Everything `mcph doctor run` checks comes from **packs**. A pack is a directory that adds to `mcph`:

- **Rules** for `mcph doctor run`: Python functions that look at what a server exposes and say what is wrong with it. `mcph` has the rule that tool names are `snake_case`; you may want one that says every tool has a description, or that no tool deletes data.
- **Rubrics** for `mcph eval`: yes-or-no questions, in a YAML file, about how an agent used your server, which a judge answers.

`mcph` ships one pack, `builtin:core`, and you can write your own (see [Authoring Packs](authoring.md)). This page is about using them: naming them in `mcph.yaml`, seeing what they hold, and running them. It uses [`examples/acme-pack`](https://github.com/mcp-harness-io/mcph/tree/main/examples/acme-pack), a project with a pack of its own, `acme`, next to `builtin:core`. **Every output on the page is a file of that folder**, recorded by its `record.sh` (no model is called: it reads the packs and starts the example server).

## Naming the packs

The packs go under `extends` in `mcph.yaml`:

```yaml title="examples/acme-pack/mcph.yaml"
--8<-- "examples/acme-pack/mcph.yaml"
```

A source is:

| Source | Is |
|---|---|
| `builtin:core` | A pack that ships with `mcph`: `builtin:` and its name. |
| `./packs/acme` | A directory, relative to the directory of `mcph.yaml`. |
| `/opt/packs/acme`, `~/packs/acme` | A directory by its absolute path, or in your home directory. |

**Without any pack there is no rule.** Even the rules that ship with `mcph` are the pack `builtin:core`, so a `mcph.yaml` with no `extends` makes `mcph doctor run` reach the servers and warn that nothing is checked (and the warning fails a `--strict` run). `mcph init` writes `extends: [builtin:core]` for you, and `mcph init --extend SOURCE` (repeatable) writes the packs you name instead: add `--extend builtin:core` to keep the core rules next to your own.

## What a pack holds

`mcph pack list` shows the packs that are loaded, with the rules and rubrics each one defines:

```console
--8<-- "examples/acme-pack/outputs/1-pack-list.txt"
```

A pack has a name and a version (`acme 1.0.0`), where it came from in parentheses, and its description. Rule ids and rubric ids look like `namespace.name`, and are unique across all the packs that are loaded. What the rules do, and how to list them and change how serious they are, is on [Rules](../checks/rules.md); `mcph doctor run` runs them (see [Running Doctor](../checks/doctor.md)).

### The core pack

`builtin:core` holds:

| Rule | Severity | Checks |
|---|---|---|
| `core.tool_name_snake_case` | warning | Tool names are `snake_case`, like `get_order` rather than `getOrder`. |
| `oauth.metadata`, `oauth.issuer`, `oauth.pkce`, `oauth.registration` | error, and a warning for `oauth.registration` | The OAuth setup a server announces. See [Authentication & OAuth](../checks/auth.md#oauth-checks). |

and one rubric, `core.mcp_session`, for `mcph eval`: questions about how an agent used the tools of a server (did it choose fitting tools and make no call for nothing, did it make up no argument, did it go on sensibly after a failure, does its answer agree with what the tools returned). A task names it, and a judge answers. Nothing applies it on its own.

## Rubrics of a pack

A rubric of a pack is **data**: a YAML file. A task of a suite names it by its id, and the pack has to be under `extends`:

```yaml title="examples/acme-pack/suites/hygiene.yaml"
--8<-- "examples/acme-pack/suites/hygiene.yaml"
```

`mcph eval` reads the manifest and the file, and **runs no code of the pack**: it reads the packs only when a task names a rubric of one. A rubric needs a judge to answer it. Here the recorded session of [Testing with a Real Client](../testing/client-test.md) is held against the suite without one, so the rubric is listed as `OFF` and counts for nothing:

```console
--8<-- "examples/acme-pack/outputs/6-eval-without-judge.txt"
```

Without `--no-judge` and without a judge chosen under `eval:` in `mcph.yaml`, `mcph eval` refuses to start, and says how to choose one:

```console
--8<-- "examples/acme-pack/outputs/7-eval-needs-a-judge.txt"
```

A rubric that no pack provides is an error too, before anything runs. It lists the ids there are, and suggests the closest:

```console
--8<-- "examples/acme-pack/outputs/8-eval-a-rubric-no-pack-has.txt"
```

## Trust

**The Python of a pack runs with your privileges,** like the `command` of a `stdio` server in the same file: `mcph doctor run` imports it. List only packs you trust, as you would only run servers you trust. A rubric is not code, and reading it runs nothing.
