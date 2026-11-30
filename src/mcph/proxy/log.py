"""Where a proxy says what is going on: standard error, because standard output is the protocol."""

import sys


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def describe(error: BaseException) -> str:
    """One line for an error, looking inside a group for the first real cause."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
