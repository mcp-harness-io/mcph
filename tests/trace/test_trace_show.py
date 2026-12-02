"""What ``mcph trace print`` prints."""

import json
from pathlib import Path

import pytest
from trace_builders import (
    analysis_of,
    answered,
    c2s,
    call,
    error,
    gateway,
    request,
    result,
    s2c,
    servers_of,
    text,
    tool,
)
from trace_scenarios import C2S, S2C

from mcph.trace import Upstream, analyze, format_analysis, read_trace
from mcph.trace.text import clip, format_duration, format_ms, format_size

GOLDEN = Path(__file__).parent / "golden"


def shown(name: str, path: str | None = "trace.jsonl") -> str:
    return format_analysis(analyze(read_trace(GOLDEN / f"{name}.jsonl")), path=path)


def shown_of(tmp_path, frames, **options) -> str:
    return format_analysis(analysis_of(tmp_path, frames, **options))


# --- the golden sessions, in full -----------------------------------------------------------------------------------


def test_a_gateway_session_is_shown_with_its_servers_and_the_name_the_client_used():
    assert shown("session_gateway") == (
        "Trace 20261130T101503Z-3f9a1c (trace.jsonl)\n"
        "  recorded by mcph 0.0.0-test (reserialized); complete: 23 messages in 240 ms\n"
        "  gateway of 2 servers, tool names prefixed with the server\n"
        "    orders   uv run python orders.py (stdio, calls itself orders 1.0)\n"
        "    billing  https://billing.example/mcp (http, calls itself billing 1.0)\n"
        "  client: demo-client 1.0, MCP 2025-06-18\n"
        "  messages: 7 between the client and the gateway, 7 with orders, 9 with billing\n"
        "\n"
        "Tools offered to the client (3): orders_get_order, billing_get_order, billing_pay\n"
        "Requests of the client: initialize 1, tools/list 1, tools/call 1\n"
        "\n"
        "Tool calls (1: 1 ok):\n"
        '  seq 20  billing.pay {"amount":5}  (called as billing_pay)\n'
        "          ok, 30 ms, 79 B: paid 5\n"
        "\n"
        "Problems: none"
    )


def test_a_session_of_one_server_is_shown_with_its_failed_call_and_its_problems():
    assert shown("session_basic") == (
        "Trace 20261130T101503Z-3f9a1c (trace.jsonl)\n"
        "  recorded by mcph 0.0.0-test (passthrough); complete: 14 messages in 150 ms, exit code of the server 0\n"
        "  server: uv run python src/server.py (stdio, calls itself orders 1.2.3)\n"
        "  client: demo-client 1.0, MCP 2025-11-25\n"
        "\n"
        "Tools offered to the client (1): get_order\n"
        "Requests of the client: initialize 1, tools/list 1, tools/call 2\n"
        "Requests of the servers to the client: sampling/createMessage 1\n"
        "\n"
        "Tool calls (2: 1 ok, 1 protocol error):\n"
        '  seq 6  get_order {"order_id":7}\n'
        "         ok, 40 ms, 103 B: Zażółć gęślą jaźń ☃\n"
        "  seq 11  unknown_tool {}\n"
        "          protocol error -32602, 10 ms, 87 B: Unknown tool: unknown_tool\n"
        "          (the client had not been offered this tool)\n"
        "\n"
        "Problems:\n"
        "  - 1 frame not JSON-RPC (seq 13)\n"
        "  - 1 batch frame not analysed (seq 14): batching is not part of the current MCP specification"
    )


def test_a_session_of_the_newer_protocol_shows_the_client_and_the_server_from_the_meta():
    assert shown("session_discover") == (
        "Trace 20261130T101503Z-3f9a1c (trace.jsonl)\n"
        "  recorded by mcph 0.0.0-test (passthrough); complete: 10 messages in 110 ms, exit code of the server 0\n"
        "  server: uv run python src/server.py (stdio, calls itself orders 1.2.3)\n"
        "  client: demo-client 1.0, MCP 2026-07-28\n"
        "\n"
        "Tools offered to the client (1): get_order\n"
        "Requests of the client: server/discover 1, subscriptions/listen 1, tools/list 1, tools/call 2\n"
        "\n"
        "Tool calls (2: 1 ok, 1 tool error):\n"
        '  seq 7  get_order {"order_id":7}\n'
        "         ok, 10 ms, 212 B: order 7: shipped\n"
        '  seq 9  get_order {"order_id":0}\n'
        "         tool error, 10 ms, 205 B: no order 0\n"
        "\n"
        "Problems: none"
    )


def test_a_session_that_was_cut_short_says_so():
    assert shown("session_cut_short", path=None) == (
        "Trace 20261130T101503Z-3f9a1c\n"
        "  recorded by mcph 0.0.0-test (passthrough); cut short, there is no session_end: 2 messages in 20 ms so far\n"
        "  server: uv run python src/server.py (stdio, calls itself orders 1.2.3)\n"
        "  client: demo-client 1.0, MCP 2025-11-25\n"
        "\n"
        "Tools offered to the client: none\n"
        "Requests of the client: initialize 1\n"
        "\n"
        "Tool calls: none\n"
        "\n"
        "Problems: none"
    )


# --- the session ------------------------------------------------------------------------------------------------------------


def test_a_gateway_that_leaves_the_names_as_they_are_says_so(tmp_path):
    out = format_analysis(
        gateway(tmp_path, announced={"orders": ["get_order"]}, listed=["get_order"], namespace_tools=False)
    )

    assert "  gateway of 1 server, tool names as the servers have them\n" in out


def test_a_gateway_trace_that_does_not_say_how_names_are_made_says_nothing_about_it(tmp_path):
    out = format_analysis(
        gateway(tmp_path, announced={"orders": ["get_order"]}, listed=["get_order"], namespace_tools=None)
    )

    assert "  gateway of 1 server\n" in out


def test_a_server_that_has_a_name_has_it_in_front_and_one_that_has_not_a_command_or_a_url_has_only_its_transport(
    tmp_path,
):
    named = Upstream(transport="http", name="docs", url="https://docs.example/mcp")
    bare = Upstream(transport="stdio")

    assert "  server: docs  https://docs.example/mcp (http)\n" in shown_of(tmp_path, [], upstream=named)
    assert "  server: stdio\n" in shown_of(tmp_path, [], upstream=bare)


def test_a_long_command_is_cut_and_the_clients_are_listed_when_there_are_several(tmp_path):
    long = Upstream(transport="stdio", command=["python", "x" * 200])
    frames = [
        c2s(request(1, "initialize", {"clientInfo": {"name": "alpha", "version": "1"}})),
        s2c(result(1, {"protocolVersion": "2025-11-25"})),
        c2s(request(2, "initialize", {"clientInfo": {"name": "beta"}})),
        s2c(result(2, {"protocolVersion": "2025-11-25"})),
    ]

    out = shown_of(tmp_path, frames, upstream=long)

    assert "  server: python " + "x" * 72 + "… (stdio)\n" in out
    assert "  clients: alpha 1, beta, MCP 2025-11-25\n" in out


def test_without_a_hello_there_is_no_line_about_the_client(tmp_path):
    out = shown_of(tmp_path, answered(1, "t"))

    assert "  client" not in out


def test_the_protocol_is_shown_even_when_the_client_did_not_say_who_it_is(tmp_path):
    frames = [c2s(request(1, "initialize", {})), s2c(result(1, {"protocolVersion": "2025-11-25"}))]

    assert "  client: MCP 2025-11-25\n" in shown_of(tmp_path, frames)


# --- the tools and the calls -------------------------------------------------------------------------------------------------


def test_many_tools_are_wrapped_and_none_is_cut(tmp_path):
    names = [f"a_rather_long_tool_name_{number:02d}" for number in range(12)]
    frames = [c2s(request(1, "tools/list")), s2c(result(1, {"tools": [tool(name) for name in names]}))]

    lines = shown_of(tmp_path, frames).splitlines()

    start = next(number for number, line in enumerate(lines) if line.startswith("Tools offered"))
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        block.append(line)
    assert len(block) > 1 and all(len(line) <= 100 for line in block)
    assert len(block[0]) + 1 + len(block[1].split()[0]) > 100  # a line is filled before the next is started
    assert " ".join(line.strip() for line in block) == "Tools offered to the client (12): " + ", ".join(names)


def test_a_tool_name_longer_than_a_line_is_not_broken(tmp_path):
    name = "n" * 150
    frames = [c2s(request(1, "tools/list")), s2c(result(1, {"tools": [tool("short"), tool(name)]}))]

    out = shown_of(tmp_path, frames)

    assert f"  {name}\n" in out


def test_a_failed_call_a_tool_error_and_an_unanswered_call_are_told_apart(tmp_path):
    frames = [
        c2s(request(1, "tools/list")),
        s2c(result(1, {"tools": [tool("t")]})),
        *answered(2, "t", result(2, {"content": [{"type": "text", "text": "disk full"}], "isError": True}), {}),
        *answered(3, "t", error(3, -32602, "Invalid params"), {"x": 1}),
        c2s(call(4, "t", {})),
    ]

    out = shown_of(tmp_path, frames)

    lines = [line.strip() for line in out.splitlines()]
    assert "Tool calls (3: 1 tool error, 1 protocol error, 1 unanswered):" in out
    assert any(line.startswith("tool error, 10 ms, ") and line.endswith(": disk full") for line in lines)
    assert any(line.startswith("protocol error -32602, 10 ms, ") and line.endswith(": Invalid params") for line in lines)
    assert "unanswered" in lines  # no time and no size: there was no answer


def test_an_error_without_a_code_is_just_a_protocol_error(tmp_path):
    out = shown_of(tmp_path, answered(1, "t", {"jsonrpc": "2.0", "id": 1, "error": "boom"}))

    assert "protocol error, 10 ms, 44 B" in [line.strip() for line in out.splitlines()]


def test_a_long_argument_and_a_long_answer_are_cut_to_a_line(tmp_path):
    answer = result(1, text("first line\n\n   second   line " + "y" * 200))

    out = shown_of(tmp_path, answered(1, "t", answer, {"q": "x" * 200}))

    argument_line, answer_line = next(
        (a, b) for a, b in zip(out.splitlines(), out.splitlines()[1:]) if a.startswith("  seq 1  t ")
    )
    assert argument_line == '  seq 1  t {"q":"' + "x" * 93 + "…"
    assert ": first line second line " in answer_line and answer_line.endswith("…")
    assert len(answer_line.split(": ", 1)[1]) == 100


def test_calls_are_listed_with_the_server_and_tool_even_without_the_name_the_client_used(tmp_path):
    out = format_analysis(
        gateway(
            tmp_path,
            announced={"orders": ["get_order"]},
            listed=["get_order"],
            namespace_tools=False,
            calls=answered(2, "get_order", arguments={"id": 1}),
        )
    )

    assert '  seq 5  orders.get_order {"id":1}\n' in out  # the client used the name the server has: nothing to add


def test_a_client_that_never_listed_the_tools_is_not_told_it_was_not_offered_one(tmp_path):
    out = shown_of(tmp_path, answered(1, "t"))

    assert "not been offered" not in out
    assert "Tools offered to the client: none\n" in out


# --- what went wrong ------------------------------------------------------------------------------------------------------------


def test_error_answers_and_requests_that_nobody_answered_are_problems(tmp_path):
    frames = [
        c2s(request(1, "resources/read", {"uri": "file:///missing"})),
        s2c(error(1, -32002, "Resource not found")),
        c2s(request(2, "ping")),
        s2c({"jsonrpc": "2.0", "id": 2, "error": {}}),
        c2s(request(3, "tools/list")),
        c2s(request(4, "ping"), "orders"),
        c2s(request(5, "prompts/list"), "orders"),
        s2c(error(5, -32601, "Method not found"), "orders"),
    ]

    out = shown_of(tmp_path, frames, upstreams=servers_of("orders"), namespace_tools=True)

    assert out.endswith(
        "Problems:\n"
        "  - resources/read was answered with an error (seq 2): -32002 Resource not found\n"
        "  - ping was answered with an error (seq 4)\n"
        "  - prompts/list (orders) was answered with an error (seq 8): -32601 Method not found\n"
        "  - tools/list was never answered (seq 5)\n"
        "  - ping (orders) was never answered (seq 6)"
    )


def test_the_frames_that_are_not_read_are_listed_by_their_seq_and_a_long_list_is_cut(tmp_path):
    frames = [(S2C, f"log {number}", None) for number in range(7)]
    frames.append((C2S, json.dumps([request(1, "ping")]), None))

    out = shown_of(tmp_path, frames)

    assert "  - 7 frames not JSON-RPC (seq 1, 2, 3, 4, 5, ...)\n" in out
    assert "  - 1 batch frame not analysed (seq 8): batching is not part of the current MCP specification" in out


def test_five_frames_that_are_not_read_are_all_listed(tmp_path):
    frames = [(S2C, f"log {number}", None) for number in range(5)]

    out = shown_of(tmp_path, frames)

    assert out.endswith("  - 5 frames not JSON-RPC (seq 1, 2, 3, 4, 5)")


def test_the_problems_with_the_structure_of_the_trace_are_listed(tmp_path):
    lines = (GOLDEN / "session_gateway.jsonl").read_text().splitlines()
    end = json.loads(lines[-1])
    end["messages"] = 5
    broken = tmp_path / "broken.jsonl"
    broken.write_text("\n".join([*lines[:-1], json.dumps(end)]) + "\n")

    out = format_analysis(analyze(read_trace(broken)))

    assert "  - structure of the trace: session_end says 5 messages, the trace has 23" in out


def test_a_long_list_of_problems_is_cut_and_says_how_many_are_left(tmp_path):
    frames = []
    for number in range(1, 21):
        frames += [c2s(request(number, "ping")), s2c(error(number, -1, "no"))]

    out = shown_of(tmp_path, frames)

    problems = out.split("Problems:\n")[1].splitlines()
    assert len(problems) == 16
    assert problems[0].startswith("  - ping was answered with an error (seq 2)")
    assert problems[-1] == "  - and 5 more"


# --- small things ------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "shown_as"),
    [(0, "0.0 ms"), (0.94, "0.9 ms"), (9.96, "10.0 ms"), (10, "10 ms"), (30.4, "30 ms"), (2500, "2500 ms")],
)
def test_times_are_shown_in_milliseconds_with_a_decimal_only_when_they_are_short(value, shown_as):
    assert format_ms(value) == shown_as


@pytest.mark.parametrize(
    ("size", "shown_as"),
    [(0, "0 B"), (79, "79 B"), (1023, "1023 B"), (1024, "1.0 KiB"), (1536, "1.5 KiB"), (1024 * 1024, "1.0 MiB")],
)
def test_sizes_are_shown_in_the_unit_that_fits(size, shown_as):
    assert format_size(size) == shown_as


@pytest.mark.parametrize(
    ("value", "limit", "shown_as"),
    [
        ("short", 10, "short"),
        ("exactly 10", 10, "exactly 10"),
        ("eleven char", 10, "eleven ch…"),
        ("  a\n\n b\t c  ", 20, "a b c"),
        ("", 5, ""),
    ],
)
def test_a_line_is_squeezed_and_cut_with_an_ellipsis(value, limit, shown_as):
    assert clip(value, limit) == shown_as


@pytest.mark.parametrize(
    ("value", "shown_as"),
    [(0, "0.0 ms"), (999.4, "999 ms"), (1000, "1.0 s"), (6400, "6.4 s"), (59_949, "59.9 s"), (60_000, "1 min 0 s"), (125_000, "2 min 5 s"), (3_725_000, "62 min 5 s")],
)
def test_a_time_that_can_be_long_is_in_milliseconds_seconds_or_minutes(value, shown_as):
    assert format_duration(value) == shown_as
