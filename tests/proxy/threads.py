"""Waiting for the helper threads of the proxy, which read and write descriptors by their number."""

import threading
import time


def wait_for_threads(prefix: str, seconds: float = 5.0) -> bool:
    """Wait until no thread whose name starts with ``prefix`` is alive. Returns whether that happened.

    The reader and writer threads of the proxy use a descriptor by its *number*. A test that
    closes the descriptors while such a thread may still be about to use them lets the next test
    be handed the same numbers, and then the thread of the first test reads (or writes) in the
    pipe of the second. So a test closes the other ends first, which makes the threads end, waits
    here, and only then closes its own ends. A thread that does not end in time is a reason not
    to close them at all.
    """
    deadline = time.monotonic() + seconds
    while True:
        alive = [t for t in threading.enumerate() if t.name.startswith(prefix) and t.is_alive()]
        if not alive:
            return True
        if time.monotonic() >= deadline:
            return False
        alive[0].join(0.02)
