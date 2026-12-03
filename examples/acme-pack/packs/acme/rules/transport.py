from urllib.parse import urlsplit

from mcph.extensions import doctor_rule
from mcph.rules import SkipRule

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


@doctor_rule(
    id="acme.https_only",
    description="A remote server is reached over https.",
    severity="error",
    transports=["http"],        # a rule for http servers only
    needs_connection=False,     # it reads mcph.yaml, so it runs even when the server cannot be reached
)
def https_only(context):
    url = urlsplit(context.server.url)
    if url.hostname in LOOPBACK:
        raise SkipRule("a server on this machine needs no https")
    if url.scheme != "https":
        return [f"{context.server.url} does not use https"]
    return []
