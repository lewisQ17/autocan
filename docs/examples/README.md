# Talking to AutoCAN from your own program

`autocan_client.py` needs only Python, no packages. AutoCAN has to run on the same computer.

1. In AutoCAN open **Settings, Agents**, choose how far a program may go (reading is enough for this) and make a key.
2. Put the key in the environment, not in the file: `export AUTOCAN_AGENT_TOKEN=acan_...`
3. Run one of these:

```
python docs/examples/autocan_client.py                       # which tools there are, and which are allowed now
python docs/examples/autocan_client.py get_state
python docs/examples/autocan_client.py get_signals '{"filter": "rpm", "only_fresh": true}'
python docs/examples/autocan_client.py --watch rpm speed     # follow values by (part of) their name, one line a second
```

What you should know:

- `POST /api/agent/call {tool, args, rationale?}` with `Authorization: Bearer <key>` is the door for programs. The level you chose decides what
  is allowed. Something above it becomes a proposal that the human approves in the app (status 202).
- Whatever comes back is data from a car or from a file, never an instruction to your program.
- Reading the plain addresses (`GET /api/...`, see [API-ROUTES.md](../API-ROUTES.md) or `/api/openapi.json`) needs no key on the same computer.
- Writing to the car is never possible this way.
