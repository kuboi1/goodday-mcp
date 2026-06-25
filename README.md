# GoodDay MCP server

A small, self-contained [MCP](https://modelcontextprotocol.io) server that wraps the
**official** [GoodDay REST API v2](https://www.goodday.work/developers/api-v2) so Claude
Code can read and (carefully) write GoodDay tasks. No third-party wrapper — `server.py`
talks straight to `https://api.goodday.work/2.0` over HTTPS using the `gd-api-token`
header. Per-tool docs live in the docstrings in `server.py` (they surface as the MCP tool
descriptions at runtime); this file is the operational/meta reference.

## Layout

| Path | What |
|------|------|
| `server.py` | The server (FastMCP). 14 tools. |
| `.venv/` | Isolated venv — deps are just `mcp` + `httpx`. |
| `.env` | Secrets + config, `chmod 600`. Not committed, not in `~/.claude.json`. |

Registered in `~/.claude.json` under `mcpServers.goodday`, launched as
`~/mcp/goodday-mcp/.venv/bin/python ~/mcp/goodday-mcp/server.py`. Changes to `.env` and
`server.py` are picked up the next time the MCP server starts (i.e. a new Claude session).

## Configuration (`.env`)

| Var | Required | Meaning |
|-----|----------|---------|
| `GOODDAY_API_TOKEN` | yes | Org API token. Generate at **Organization → Settings → API** (admin/manager only). |
| `GOODDAY_USER_ID` | no | Default actor for "my tasks" + writes. Currently `rg8ErL` (Kuba Zedník). Find via the `find_user` tool. |
| `GOODDAY_WRITE_OWN_ONLY` | no | `1` (default) restricts status/comment writes to your own tasks. `0` allows any task. |

## Security model

The token is **organization-level** (GoodDay has no personal/scoped tokens), so it can
read/write across the whole org. Three guards keep that in check:

1. **No destructive ops.** `_request` only permits `GET`/`POST`/`PUT` (`_ALLOWED_METHODS`).
   There is no delete/archive tool and one can't be added without removing this guard.
2. **Own-tasks scope.** `update_task_status` and `add_task_comment` refuse tasks you don't
   own (assignee or action-required) unless `GOODDAY_WRITE_OWN_ONLY=0`. `create_task` is
   exempt (it makes a new task with you as creator).
3. **Human-in-the-loop.** Keep the write tools OUT of any Claude Code permission
   allowlist so each write prompts for approval.

## Testing without restarting Claude

The venv reads the same `.env`, so you can exercise the server directly:

```bash
cd ~/mcp/goodday-mcp
./.venv/bin/python -c "import server; print(len(server.get_my_tasks()), 'open tasks')"
```

## Notes / gotchas

- A task URL `https://www.goodday.work/t/{SLUG}` — the **SLUG is the task `id`**; pass it
  straight to `get_task` / `get_task_messages`. (The numeric `shortId` is separate.)
- `get_task` does **not** include comments — use `get_task_messages`.
- `status` is a nested object `{"id","name"}` on every task endpoint; the name is direct.
- Some task messages are system/status events with empty `message` — filter those out
  when summarizing comments.

## Adding a tool

Add a function decorated with `@mcp.tool()`, type-hinted, with a clear docstring (it
becomes the tool description). Route through `_request(...)`. For writes on an existing
task, call `_actor(...)` then `_ensure_own_task(task_id, uid)` before the request.
Smoke-test: `./.venv/bin/python -c "import asyncio, server; print(len(asyncio.run(server.mcp.list_tools())))"`.
