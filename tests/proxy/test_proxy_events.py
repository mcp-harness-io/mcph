"""Cutting an event stream into the messages it carries."""

import pytest

from mcph.proxy.events import EventSplitter


def feed_all(*chunks: bytes) -> list[str]:
    splitter = EventSplitter()
    return [event for chunk in chunks for event in splitter.feed(chunk)]


def test_an_event_is_handed_out_when_its_blank_line_has_come():
    splitter = EventSplitter()

    assert splitter.feed(b'event: message\ndata: {"id": 1}\n') == []
    assert splitter.feed(b"\n") == ['{"id": 1}']


def test_several_events_in_one_chunk_come_out_in_order():
    assert feed_all(b"data: one\n\ndata: two\n\ndata: three\n\n") == ["one", "two", "three"]


def test_the_data_lines_of_an_event_are_joined_with_a_newline():
    assert feed_all(b"data: {\ndata:  1\ndata: }\n\n") == ["{\n 1\n}"]


@pytest.mark.parametrize("end", [b"\n", b"\r\n", b"\r"])
def test_every_kind_of_line_end_works(end):
    stream = b"data: a" + end + b"data: b" + end + end + b"data: c" + end + end

    assert feed_all(stream) == ["a\nb", "c"]


def test_a_line_that_ends_in_a_cr_is_over_at_once_and_a_lf_that_follows_belongs_to_it():
    splitter = EventSplitter()

    assert splitter.feed(b"data: a\r\n\r") == ["a"]  # no waiting to see whether a \n follows
    assert splitter.feed(b"\n") == []  # it is the second half of that line end, not an empty line
    assert splitter.feed(b"data: b\r\n\r\n") == ["b"]


def test_a_lf_is_swallowed_only_right_after_a_cr_that_ended_the_chunk():
    splitter = EventSplitter()

    assert splitter.feed(b"data: a\r") == []
    assert splitter.feed(b"x") == []  # not a "\n": the "\r" was a line end of its own
    assert splitter.feed(b"\n\n") == ["a"]  # "x" is a line of its own (a field that is ignored), then the empty line


def test_a_stream_cut_at_every_position_gives_the_same_events_as_the_whole():
    stream = "data: café\r\ndata: ✓\r\n\r\n: comment\r\nid: 7\r\ndata: two\n\n".encode()
    whole = feed_all(stream)
    assert whole == ["café\n✓", "two"]

    for cut in range(len(stream) + 1):
        assert feed_all(stream[:cut], stream[cut:]) == whole, cut
    assert feed_all(*(bytes([byte]) for byte in stream)) == whole  # one byte at a time


def test_comments_and_fields_that_are_not_data_are_ignored():
    assert feed_all(b": keep-alive\n\nid: 5\nretry: 1000\ndata: x\n\n") == ["x"]


def test_a_field_without_a_colon_is_a_field_with_an_empty_value():
    # "data" alone is a data line with nothing in it: joined, it leaves an empty event
    assert feed_all(b"data\n\ndata\ndata: y\n\n") == ["\ny"]


def test_only_one_space_after_the_colon_is_dropped():
    assert feed_all(b"data:  two spaces\n\ndata:none\n\n") == [" two spaces", "none"]


def test_an_event_without_data_is_not_handed_out():
    """The priming event of a resumable stream has an id and no data."""
    assert feed_all(b"id: 0\ndata: \n\nid: 1\n\n") == []


def test_only_events_of_the_type_message_are_handed_out():
    stream = b"event: ping\ndata: p\n\nevent: message\ndata: m\n\ndata: d\n\nevent: other\ndata: o\n\n"

    assert feed_all(stream) == ["m", "d"]


def test_the_type_of_an_event_does_not_carry_over_to_the_next():
    assert feed_all(b"event: ping\ndata: p\n\ndata: next\n\n") == ["next"]


def test_an_event_that_the_stream_ended_in_the_middle_of_is_dropped():
    splitter = EventSplitter()

    assert splitter.feed(b"data: whole\n\ndata: half") == ["whole"]
    assert splitter.feed(b"") == []


def test_a_byte_order_mark_at_the_start_is_ignored():
    assert feed_all(b"\xef\xbb\xbfdata: a\n\n") == ["a"]
    assert feed_all(b"\xef\xbb", b"\xbfdata: a\n\n") == ["a"]


def test_a_byte_order_mark_later_in_the_stream_is_not_special():
    assert feed_all(b"data: a\n\n\xef\xbb\xbfdata: b\n\n") == ["a"]  # that line is a field named "\ufeffdata"


def test_bytes_that_are_not_utf8_are_replaced_and_do_not_break_the_stream():
    assert feed_all(b"data: a\xffb\n\ndata: c\n\n") == ["a\ufffdb", "c"]
