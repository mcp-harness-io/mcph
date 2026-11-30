"""Where a proxy says what is going on: standard error, because standard output is the protocol."""

import sys


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)
