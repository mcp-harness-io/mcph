"""What the tests of the judges share: answers as a judge writes them, a backend that is a function, and judges that are
scripts."""

import json
import sys
import textwrap
from collections.abc import Callable, Sequence

from mcph.eval import CriterionVerdict
from mcph.eval.judge import Judge
from mcph.eval.judge_backend import Ask, Reply


def answer_text(criteria: Sequence[str], **verdicts: str) -> str:
    """What a judge writes for these criteria: each is ``met`` unless ``verdicts`` says another, with evidence that names it."""
    entries = [
        {"id": identifier, "evidence": f"evidence for {identifier}", "verdict": verdicts.get(identifier, CriterionVerdict.MET.value)}
        for identifier in criteria
    ]
    return json.dumps({"criteria": entries})


class FakeBackend:
    """A backend that answers each ask with what ``reply`` makes of it, and remembers what it was asked."""

    def __init__(self, reply: Callable[[Ask], Reply] | None = None) -> None:
        self.reply = reply or (lambda ask: Reply(ask.key, text="{}"))
        self.asks: list[Ask] = []
        self.runs = 0
        """How many times it was told to run: once for each batch of asks."""

    async def run(self, asks: Sequence[Ask], done: Callable[[Ask, Reply], None]) -> list[Reply]:
        self.runs += 1
        replies = []
        for ask in asks:
            self.asks.append(ask)
            reply = self.reply(ask)
            done(ask, reply)
            replies.append(reply)
        return replies


def python_judge(code: str, **options) -> Judge:
    """A judge that is a Python program, which reads the prompt on its standard input and writes its answer."""
    return Judge(command=[sys.executable, "-c", textwrap.dedent(code)], **options)


def command_judge(verdicts: dict[str, str] | None = None, *, count_in: str | None = None, **options) -> Judge:
    """A judge that is a program and answers every criterion it is asked about: ``met`` unless ``verdicts`` says another.

    ``count_in`` is a file that gets a line each time the judge is run (so that a test can tell whether it was asked)."""
    code = f"""
        import json, re, sys
        prompt = sys.stdin.read()
        if {count_in!r}:
            with open({count_in!r}, "a") as file:
                file.write("asked\\n")
        verdicts = {verdicts or {}!r}
        ids = re.findall(r"^- id: (\\S+)$", prompt, re.MULTILINE)
        entries = [{{"id": i, "evidence": "evidence for " + i, "verdict": verdicts.get(i, "met")}} for i in ids]
        print(json.dumps({{"criteria": entries}}))
    """
    return python_judge(code, **options)
