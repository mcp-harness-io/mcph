"""Changes the stored login of `docs`, as if time had passed: python tamper.py expire [--no-refresh-token].

record.sh uses it to show what `mcph` does with a token that has expired, without waiting an hour. It
needs the MCPH_STATE_DIR that the login was made with.
"""

import argparse
import asyncio

from fastmcp.client.auth.oauth import TokenStorageAdapter

from mcph.config import load_config
from mcph.token_store import TokenStore

parser = argparse.ArgumentParser()
parser.add_argument("what", choices=["expire"])
parser.add_argument("--no-refresh-token", action="store_true", help="forget the refresh token too")
args = parser.parse_args()

server = load_config("mcph.yaml").servers[0]
adapter = TokenStorageAdapter(TokenStore().open(server), server.url.rstrip("/"))
tokens = asyncio.run(adapter.get_tokens())
changes = {"expires_in": -180}  # three minutes ago
if args.no_refresh_token:
    changes["refresh_token"] = None
asyncio.run(adapter.set_tokens(tokens.model_copy(update=changes)))
