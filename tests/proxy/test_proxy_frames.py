import pytest

from mcph.proxy import FrameSplitter


def split(*chunks: bytes) -> list[bytes]:
    splitter = FrameSplitter()
    frames: list[bytes] = []
    for chunk in chunks:
        frames += splitter.feed(chunk)
    return frames + splitter.flush()


def test_one_line_is_one_frame_without_its_newline():
    assert split(b'{"id":1}\n') == [b'{"id":1}']


def test_several_lines_in_one_chunk_come_out_in_order():
    assert split(b"a\nb\nc\n") == [b"a", b"b", b"c"]


def test_a_line_cut_into_chunks_is_put_together():
    splitter = FrameSplitter()

    assert splitter.feed(b'{"id"') == []
    assert splitter.feed(b":1,") == []
    assert splitter.feed(b'"x":2}\nnext') == [b'{"id":1,"x":2}']
    assert splitter.feed(b"\n") == [b"next"]


def test_a_chunk_that_ends_exactly_at_a_newline_leaves_nothing_behind():
    splitter = FrameSplitter()

    assert splitter.feed(b"a\n") == [b"a"]
    assert splitter.flush() == []


def test_a_multi_byte_character_split_between_chunks_is_not_damaged():
    text = "zażółć ☃".encode()
    cut = len(text) - 2  # inside the three bytes of the snowman

    assert split(text[:cut], text[cut:] + b"\n") == [text]


def test_carriage_returns_are_kept_so_the_frame_is_what_was_sent():
    assert split(b'{"id":1}\r\n') == [b'{"id":1}\r']


@pytest.mark.parametrize("blank", [b"\n", b"\r\n", b"   \n", b"\t\n", b"\n\n\n"])
def test_blank_lines_are_not_frames(blank):
    assert split(b"a\n" + blank + b"b\n") == [b"a", b"b"]


def test_the_rest_of_a_stream_that_ends_without_a_newline_is_a_frame():
    assert split(b"a\npartial") == [b"a", b"partial"]


def test_blank_rest_is_not_a_frame():
    assert split(b"a\n   ") == [b"a"]


def test_an_empty_chunk_changes_nothing():
    splitter = FrameSplitter()

    assert splitter.feed(b"") == [] and splitter.feed(b"a") == [] and splitter.feed(b"") == []
    assert splitter.flush() == [b"a"]


def test_the_splitter_can_be_used_again_after_a_flush():
    splitter = FrameSplitter()
    splitter.feed(b"left over")
    assert splitter.flush() == [b"left over"]

    assert splitter.feed(b"x\ny") == [b"x"] and splitter.flush() == [b"y"]


def test_a_very_large_frame_in_small_chunks_comes_out_whole():
    frame = b"x" * 1_000_000
    chunks = [frame[i : i + 1000] for i in range(0, len(frame), 1000)]

    assert split(*chunks, b"\n") == [frame]


def test_non_utf_8_bytes_are_kept_as_they_are():
    assert split(b"\xff\xfe\x00bad\n") == [b"\xff\xfe\x00bad"]
