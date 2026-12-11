# AGENTS.md

Rules for AI agents working in this repository (`mcp-harness-io/mcph`).

## Issue tracking

- All work is tracked in GitHub issues. Use the `gh` CLI for all GitHub interactions (issues, PRs, merges).
- Do not start work without an issue. If none exists for the task, create one first with `gh issue create`.
- **Refining `idea` issues**: The `idea` label indicates an issue created during the ideation process. Before implementing it, onboard the ticket by:
  1. Refining the requirements and design with a human.
  2. Checking how it fits into the overall architecture and current codebase state.
  3. Updating the issue title/description (`gh issue edit`).
  4. Removing the `idea` label (`gh issue edit <id> --remove-label "idea"`).
  5. Setting the issue `Type` (e.g. `--type Feature` or `--type Bug`) and moving it into "Todo" status.

## Workflow

1. **Pick an issue** (or create one first). If marked with the `idea` label, refine and onboard it first with the human before starting implementation.
2. **Create a branch** from an up-to-date `main`. Reference the issue number in the branch name, e.g. `123-short-description`.
3. **Do the work** on that branch. Never commit directly to `main`.
   - Run targeted test subsets during development to iterate quickly.
   - Run `make coverage` before committing to verify all tests and coverage pass.
4. **Create a pull request** with `gh pr create`. Link the issue in the description (e.g. `Closes #123`).
5. **Wait for the user's approval.** Never merge a PR until the user has explicitly approved it. Stop after creating the PR and ask for approval.
6. **Merge the PR to `main`** with `gh pr merge` only after approval, then sync local `main` and delete the branch.

## Testing

- **Development runs**: The full test suite takes up to 5 minutes to run even with parallel cores. During active development, run only individual test files or test functions (e.g. `uv run pytest tests/test_cli.py`).
- **Single test or debugger**: Tests run in parallel by default (`pytest-xdist`; see `addopts` in `pyproject.toml`). To run a single test, or under a debugger, pass `-n0`: `uv run pytest -n0 tests/test_cli.py::test_name`.
- **Pre-commit verification**: Always run `make coverage` before committing. This executes the full test suite and verifies code coverage against configured thresholds.
- **Mutation testing**: Do not run mutation tests (breaking the code in small ways to see whether the tests notice) unless the user asks for them. `mcph` is a CLI tool for development, not software that has to be bulletproof: a test suite that passes in CI, with its coverage, is the bar. A mutation run takes about an hour and many tokens, and the ones so far found weak tests, not bugs in the code.

## Commit and PR style

- Use [Conventional Commits](https://www.conventionalcommits.org/) for commit messages: `<type>: <description>`. Do not use scopes.
- Common types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`, `build`, `perf`.
- Use the imperative mood and keep the subject line short, e.g. `feat: add tool listing endpoint`.
- Mark breaking changes with `!` after the type (e.g. `feat!: ...`) or a `BREAKING CHANGE:` footer.
- Use the same style for PR titles, since they become the squash-merge commit message.
- Use `docs:` only for a PR that changes documentation and nothing else: CI skips the `coverage` job for a PR whose title starts with `docs:` (the `test` jobs still run).

## Releasing

When the user asks to "do release X.Y.Z", follow this procedure. Releases are published by the `Release` GitHub Actions workflow ([.github/workflows/release.yml](.github/workflows/release.yml)) when a version tag is pushed. It builds the package, publishes to PyPI via trusted publishing, then creates a GitHub Release. The same tag starts the `Docs` workflow ([.github/workflows/docs.yml](.github/workflows/docs.yml)), which publishes the documentation of that release to GitHub Pages with `mike` (version `X.Y`, alias `latest`); the docs are published only this way, never from a PR or a push to `main`.

1. **Check preconditions.** `main` is clean and up to date, CI is green, and tag `X.Y.Z` does not already exist (`git ls-remote --tags origin`). PyPI versions cannot be reused.
2. **Create an issue** titled `Release X.Y.Z` and a branch `<issue>-release-X.Y.Z` from `main`.
3. **Bump the version** in both places, which must stay in sync:
   - `pyproject.toml` and `uv.lock`: run `uv version X.Y.Z`
   - `src/mcph/__init__.py`: set `__version__ = "X.Y.Z"`
4. **Run `make test`** and make sure it passes.
5. **Open a PR** titled `chore: release X.Y.Z` with `Closes #<issue>`. Wait for the user's approval, then squash-merge it as usual.
6. **Tag the merge commit on `main`.** After syncing local `main`, run `git tag X.Y.Z` and `git push origin X.Y.Z`. Tags have **no `v` prefix** (e.g. `0.0.2`). The tag must exactly match the version in `pyproject.toml`, or the workflow fails.
7. **Watch the workflow** with `gh run watch` (find the run with `gh run list --workflow release.yml`). Jobs: `build`, `publish`, `github-release`. The `publish` job may wait for approval if the `pypi` environment has required reviewers; tell the user if it does. Watch the `Docs` run of the same tag too (`gh run list --workflow docs.yml`): its `deploy (mike)` job pushes to the `gh-pages` branch.
8. **Verify and report.** Confirm the version is on https://pypi.org/project/mcph/ the GitHub Release exists (`gh release view X.Y.Z`), and the docs of `X.Y` are on https://mcp-harness-io.github.io/mcph/ (the version selector lists it, and `latest` points to it). If any step fails, report the failure with the log output. Do not delete or move a pushed tag without asking the user.

Pushing the tag publishes to PyPI and is irreversible, so only do it as part of an explicit release request, after the version bump PR is merged.

## Notes

- Keep one issue per branch and one branch per PR.
- Keep PRs focused on the issue they close.
- The community and official Harness Packs repository is [`mcp-harness-io/mcph-packs`](https://github.com/mcp-harness-io/mcph-packs) (cloned locally at `../mcph-packs`).
