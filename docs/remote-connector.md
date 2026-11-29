# claude.ai remote connector (read-only)

`mcp_server/remote.py` serves a read-only slice of the gateway MCP tools over
Streamable HTTP, so Claude in the claude.ai web and mobile apps can check the
gateway. It is separate from the stdio server Claude Code uses; that one is
unchanged and keeps every tool.

## What it exposes

* The ~50 status tools in `REMOTE_TOOLS`, plus `get_context`, which serves the
  Claude Code memory notes (index first, then one note at a time).
* Nothing that writes, transmits, restarts, or opens a shell. The list fails
  closed: a new gateway tool is not exposed until it is added to the list.

## Layers

1. **Allowlist** of tools (`REMOTE_TOOLS`).
2. **HTTP guard**: in this process every `urllib` request must match a GET
   path in `GET_PATHS`, a read-only action in `POST_ACTIONS`, or Prometheus'
   `/api/v1/` read API. Anything else raises and is logged as `http_denied`.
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
