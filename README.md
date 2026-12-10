# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/mcp-harness-io/mcph/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                                     |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------------- | -------: | -------: | ------: | --------: |
| src/mcph/\_\_init\_\_.py                                                 |        3 |        0 |    100% |           |
| src/mcph/\_\_main\_\_.py                                                 |        2 |        0 |    100% |           |
| src/mcph/auth\_probe.py                                                  |       88 |        0 |    100% |           |
| src/mcph/cli.py                                                          |      441 |        1 |     99% |       382 |
| src/mcph/config.py                                                       |      531 |       11 |     98% |330, 403, 407, 434, 446-447, 449, 453, 457-458, 460 |
| src/mcph/doctor.py                                                       |      167 |        0 |    100% |           |
| src/mcph/environment.py                                                  |       58 |        0 |    100% |           |
| src/mcph/eval/\_\_init\_\_.py                                            |       17 |        0 |    100% |           |
| src/mcph/eval/\_\_main\_\_.py                                            |        3 |        0 |    100% |           |
| src/mcph/eval/agent.py                                                   |      140 |        0 |    100% |           |
| src/mcph/eval/cell.py                                                    |       26 |        0 |    100% |           |
| src/mcph/eval/checks.py                                                  |      302 |        0 |    100% |           |
| src/mcph/eval/claude.py                                                  |      109 |        0 |    100% |           |
| src/mcph/eval/codex.py                                                   |      119 |        0 |    100% |           |
| src/mcph/eval/config.py                                                  |      153 |        0 |    100% |           |
| src/mcph/eval/diff.py                                                    |      267 |        0 |    100% |           |
| src/mcph/eval/diff\_text.py                                              |      184 |        0 |    100% |           |
| src/mcph/eval/http\_judge.py                                             |      246 |       28 |     89% |95, 103-104, 176-177, 181, 238, 250, 269, 304, 310, 317-318, 333-334, 375, 377-378, 386-387, 442, 463, 508, 514, 531-532, 544-545 |
| src/mcph/eval/json\_report.py                                            |      304 |        0 |    100% |           |
| src/mcph/eval/judge.py                                                   |       83 |        0 |    100% |           |
| src/mcph/eval/judge\_answer.py                                           |       78 |        0 |    100% |           |
| src/mcph/eval/judge\_backend.py                                          |      169 |       18 |     89% |172, 191, 194-195, 208-219, 232-233 |
| src/mcph/eval/judge\_cache.py                                            |       49 |        0 |    100% |           |
| src/mcph/eval/judge\_request.py                                          |       75 |        0 |    100% |           |
| src/mcph/eval/judge\_totals.py                                           |       31 |        0 |    100% |           |
| src/mcph/eval/judging.py                                                 |      347 |       52 |     85% |278-280, 282-283, 310-312, 317-318, 325, 368, 375-376, 378-379, 391, 411-412, 425, 429, 435-437, 463-468, 477-480, 508-525, 560 |
| src/mcph/eval/junit.py                                                   |       55 |        0 |    100% |           |
| src/mcph/eval/live.py                                                    |      334 |       11 |     97% |237, 398-399, 447-460 |
| src/mcph/eval/outcome.py                                                 |       66 |        0 |    100% |           |
| src/mcph/eval/output.py                                                  |       16 |        0 |    100% |           |
| src/mcph/eval/packs.py                                                   |       18 |        0 |    100% |           |
| src/mcph/eval/record.py                                                  |       20 |        0 |    100% |           |
| src/mcph/eval/report.py                                                  |      168 |        0 |    100% |           |
| src/mcph/eval/rubric.py                                                  |       92 |        0 |    100% |           |
| src/mcph/eval/run.py                                                     |       69 |        0 |    100% |           |
| src/mcph/eval/runner.py                                                  |       55 |        0 |    100% |           |
| src/mcph/eval/score.py                                                   |      104 |        0 |    100% |           |
| src/mcph/eval/suite.py                                                   |      246 |        0 |    100% |           |
| src/mcph/extensions/\_\_init\_\_.py                                      |        7 |        0 |    100% |           |
| src/mcph/extensions/builtin\_packs/core/rules/oauth.py                   |       53 |        0 |    100% |           |
| src/mcph/extensions/builtin\_packs/core/rules/tool\_name\_snake\_case.py |       22 |        0 |    100% |           |
| src/mcph/extensions/loading.py                                           |       39 |        0 |    100% |           |
| src/mcph/extensions/pack.py                                              |       83 |        0 |    100% |           |
| src/mcph/extensions/registry.py                                          |      142 |        0 |    100% |           |
| src/mcph/extensions/report.py                                            |       52 |        0 |    100% |           |
| src/mcph/extensions/resolver/\_\_init\_\_.py                             |       23 |        0 |    100% |           |
| src/mcph/extensions/resolver/base.py                                     |       10 |        0 |    100% |           |
| src/mcph/extensions/resolver/builtin.py                                  |       22 |        0 |    100% |           |
| src/mcph/extensions/resolver/directory.py                                |       21 |        0 |    100% |           |
| src/mcph/extensions/resolver/git.py                                      |      102 |        4 |     96% |28, 95, 119, 178 |
| src/mcph/extensions/rubrics.py                                           |       99 |        0 |    100% |           |
| src/mcph/mcp\_client.py                                                  |      172 |        0 |    100% |           |
| src/mcph/oauth\_audit.py                                                 |       72 |        0 |    100% |           |
| src/mcph/oauth\_login.py                                                 |       82 |        0 |    100% |           |
| src/mcph/oauth\_m2m.py                                                   |      139 |        0 |    100% |           |
| src/mcph/oauth\_refresh.py                                               |      126 |        0 |    100% |           |
| src/mcph/proxy/\_\_init\_\_.py                                           |        3 |        0 |    100% |           |
| src/mcph/proxy/asgi.py                                                   |       58 |        0 |    100% |           |
| src/mcph/proxy/clientside.py                                             |       61 |        0 |    100% |           |
| src/mcph/proxy/configured.py                                             |      166 |        1 |     99% |        49 |
| src/mcph/proxy/events.py                                                 |       43 |        0 |    100% |           |
| src/mcph/proxy/frames.py                                                 |       21 |        0 |    100% |           |
| src/mcph/proxy/gateway.py                                                |      250 |        3 |     99% |412-413, 422 |
| src/mcph/proxy/listener.py                                               |      228 |        0 |    100% |           |
| src/mcph/proxy/log.py                                                    |        7 |        0 |    100% |           |
| src/mcph/proxy/raw.py                                                    |       84 |        0 |    100% |           |
| src/mcph/proxy/recorder.py                                               |       53 |        0 |    100% |           |
| src/mcph/proxy/relay.py                                                  |      129 |        0 |    100% |           |
| src/mcph/proxy/reverse.py                                                |      206 |        0 |    100% |           |
| src/mcph/proxy/stdio.py                                                  |       73 |        0 |    100% |           |
| src/mcph/proxy/tap.py                                                    |       39 |        0 |    100% |           |
| src/mcph/proxy/upstream.py                                               |      155 |        0 |    100% |           |
| src/mcph/rules/\_\_init\_\_.py                                           |        3 |        0 |    100% |           |
| src/mcph/rules/base.py                                                   |       84 |        0 |    100% |           |
| src/mcph/rules/settings.py                                               |       15 |        0 |    100% |           |
| src/mcph/scaffold.py                                                     |       68 |        0 |    100% |           |
| src/mcph/schema.py                                                       |       26 |        0 |    100% |           |
| src/mcph/server\_process.py                                              |      147 |        7 |     95% |153-155, 163, 167-169 |
| src/mcph/token\_store.py                                                 |      107 |        0 |    100% |           |
| src/mcph/trace/\_\_init\_\_.py                                           |        6 |        0 |    100% |           |
| src/mcph/trace/\_\_main\_\_.py                                           |        3 |        0 |    100% |           |
| src/mcph/trace/analysis.py                                               |      322 |        0 |    100% |           |
| src/mcph/trace/redact.py                                                 |       54 |        0 |    100% |           |
| src/mcph/trace/schema.py                                                 |       78 |        0 |    100% |           |
| src/mcph/trace/show.py                                                   |      110 |        0 |    100% |           |
| src/mcph/trace/storage.py                                                |      197 |        0 |    100% |           |
| src/mcph/trace/text.py                                                   |       39 |        0 |    100% |           |
| **TOTAL**                                                                | **9336** |  **136** | **99%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/mcp-harness-io/mcph/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/mcp-harness-io/mcph/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/mcp-harness-io/mcph/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/mcp-harness-io/mcph/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Fmcp-harness-io%2Fmcph%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/mcp-harness-io/mcph/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.