# claude.ai remote connector

`mcp_server/remote.py` serves a guarded slice of the gateway MCP tools over
Streamable HTTP, so Claude in the claude.ai web and mobile apps can check the
gateway. It is separate from the stdio server Claude Code uses; that one is
unchanged and keeps every tool.

## What it exposes

* The ~50 status tools in `REMOTE_TOOLS`, plus `get_context`, which serves the
  Claude Code memory notes (index first, then one note at a time).
* 13 undoable write tools in `WRITE_TOOLS`: routing connect/disconnect, bus and
  sink mute, gain, denoise mix, loop recorder toggle, SDR tune, speaker
  label/merge/undo, Fleet Manager ack/run. Routing is allowed on every bus,
  including ones feeding a radio, so routing a source to a radio sink keys it.
  Each write logs the state before it (`"event": "write"`, `before`).
* No PTT/TTS/CW, restart, config edit, delete or shell tool. The lists fail
  closed: a new gateway tool is not exposed until it is added to one.

## Layers

1. **Allowlist** of tools (`REMOTE_TOOLS`).
2. **HTTP guard**: in this process every `urllib` request must match a GET
   path in `GET_PATHS`, a read-only action in `POST_ACTIONS`, a write allowed
   by `WRITE_CHECKS` (exact commands only, e.g. `/routing/cmd` connect but
   not `bus_delete`), or Prometheus' `/api/v1/` read API. Anything else raises and is logged as `http_denied`.
3. **OAuth 2.1**: PKCE, dynamic client registration limited to the claude.ai
   callback, and a passphrase login page. Access tokens last 1 h, refresh tokens
   30 days and rotate on use. State is in `~/.config/rg-remote-mcp/state.json` (0600).
4. **Source IP**: `/mcp`, `/token`, `/register` and discovery only answer
   Anthropic's published outbound ranges. `/authorize` and `/login` are exempt,
   since your own browser opens them.
5. **Log**: every tool call, denial and login goes to `logs/remote_mcp.log`.

## Setup

```bash
python3 -m mcp_server.remote set-passphrase      # prints it once
echo 'RG_REMOTE_MCP_URL=https://<host>.ts.net' > ~/.config/rg-remote-mcp/env
ln -s "$PWD/scripts/rg-remote-mcp.service" ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now rg-remote-mcp
sudo tailscale funnel --bg 8795                  # public HTTPS on :443
```

Then in claude.ai: Settings → Connectors → Add custom connector, URL
`https://<host>.ts.net/mcp`, and sign in with the passphrase.

Sign every client out: `python3 -m mcp_server.remote revoke-all`, then restart the unit.

## Personal extras (optional)

Set `RG_REMOTE_MCP_EXTRAS=/some/private/dir` in the env file to serve your own
tools alongside the gateway's, without putting them in this repo. Each `*.py`
file there defines `register(api)`:

```python
def my_tool(x: int = 1) -> str:
    """Description Claude sees."""
    ...

def register(api):
    api.tool(my_tool)                          # sync or async functions
    api.allow(8790, 'GET', r'/api/things')     # what urllib may reach (127.0.0.1 only)
    api.allow(8790, 'POST', r'/api/things', check=lambda data, path: None)
```

Extras get the same OAuth, IP check, HTTP guard and call log. `api.allow` is
the complete list of local endpoints they can reach; `api.log()` writes to the
connector log and `api.state_dir` is a private folder for their own state.
