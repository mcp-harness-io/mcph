# orders-with-key

The server of [`orders-server`](../orders-server), which cannot start without the environment variable `API_KEY` (and wants it to be `abc123`). It shows that a `stdio` server only gets the environment that `mcph.yaml` gives it.

```bash
pip install mcph "mcp>=2"
cd examples/orders-with-key
mcph doctor run                       # fails: API_KEY is set nowhere
API_KEY=abc123 mcph doctor run        # works: `env` takes it from the environment mcph runs in
```

```
orders
  ERROR  environment variable API_KEY is not set (needed by env.API_KEY)
```

To keep the key out of your shell instead, copy `.env.example` to `.env` (it is ignored by Git) and add `env_file: .env` to the server in `mcph.yaml`. The documentation, in "Environment & Secrets", says which one wins when both have the variable.
