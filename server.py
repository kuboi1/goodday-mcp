"""GoodDay MCP server.

A thin wrapper around the official GoodDay REST API v2
(https://www.goodday.work/developers/api-v2). The API token is sent only to
https://api.goodday.work over HTTPS via the `gd-api-token` header; nothing is
shared with any third party.

Config (env vars, or a chmod-600 `.env` next to this file):
  GOODDAY_API_TOKEN  required  - generate at Organization / Settings / API
  GOODDAY_USER_ID    optional  - your own user id; used as the default actor
                                 for "my tasks" and write operations
  GOODDAY_WRITE_OWN_ONLY optional - default "1": status/comment writes are
                                 restricted to tasks you own (assignee or
                                 action-required). Set "0" to allow writing to
                                 any task in the org.

Safety: this server can only issue GET/POST/PUT (no delete/destructive ops);
see _ALLOWED_METHODS.
"""

import os
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

BASE_URL = "https://api.goodday.work/2.0"


def _load_dotenv() -> None:
    """Populate env from a local .env file without adding a dependency."""
    env_path = Path(__file__).with_name(".env")
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv()

mcp = FastMCP("goodday")


def _token() -> str:
    token = os.environ.get("GOODDAY_API_TOKEN")
    if not token:
        raise RuntimeError(
            "GOODDAY_API_TOKEN is not set. Add it to ~/goodday-mcp/.env or the "
            "MCP server env."
        )
    return token


def _actor(user_id: str | None) -> str:
    uid = user_id or os.environ.get("GOODDAY_USER_ID")
    if not uid:
        raise ValueError(
            "No user_id given and GOODDAY_USER_ID is not set. Pass user_id "
            "explicitly or set GOODDAY_USER_ID (use find_user to look yours up)."
        )
    return uid


# Only these methods may ever be issued. GoodDay's destructive operations
# (delete/archive) use other verbs/paths; refusing anything else means a delete
# tool can't be added by accident without deliberately editing this guard.
_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT"})


def _request(method: str, path: str, *, params=None, json=None):
    if method.upper() not in _ALLOWED_METHODS:
        raise RuntimeError(
            f"Blocked HTTP method {method!r}. This server only permits "
            f"{sorted(_ALLOWED_METHODS)} — no delete/destructive operations."
        )
    headers = {"gd-api-token": _token()}
    try:
        with httpx.Client(base_url=BASE_URL, headers=headers, timeout=30) as client:
            resp = client.request(method, path, params=params, json=json)
            resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        body = exc.response.text.strip()
        raise RuntimeError(
            f"GoodDay API {exc.response.status_code} on {method} {path}: {body}"
        ) from None
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Request to GoodDay failed: {exc}") from None
    if not resp.content:
        return {"ok": True, "status": resp.status_code}
    return resp.json()


def _compact(**fields):
    """Drop None values so optional fields are omitted from the body."""
    return {k: v for k, v in fields.items() if v is not None}


def _truthy(value: str | None, *, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _write_own_only() -> bool:
    """Whether writes are restricted to the actor's own tasks (default: True)."""
    return _truthy(os.environ.get("GOODDAY_WRITE_OWN_ONLY"), default=True)


def _ensure_own_task(task_id: str, actor: str) -> None:
    """Block writes to a task the actor doesn't own, unless the scope is off.

    "Own" = the actor is the task's assignee or its action-required user. This
    guards update_task_status / add_task_comment so a mistargeted call can't
    touch someone else's task. Set GOODDAY_WRITE_OWN_ONLY=0 to disable.
    """
    if not _write_own_only():
        return
    task = _request("GET", f"/task/{task_id}")
    owners = {task.get("assignedToUserId"), task.get("actionRequiredUserId")}
    if actor not in owners:
        raise PermissionError(
            f"Refusing to write to task {task_id}: it is not assigned to or "
            f"action-required by you (actor={actor}; assignedToUserId="
            f"{task.get('assignedToUserId')}, actionRequiredUserId="
            f"{task.get('actionRequiredUserId')}). Set GOODDAY_WRITE_OWN_ONLY=0 "
            f"to allow writing to any task in the org."
        )


# --------------------------------------------------------------------------- #
# Read tools
# --------------------------------------------------------------------------- #


@mcp.tool()
def list_projects(archived: bool = False, root_only: bool = False) -> list:
    """List projects in the organization.

    Args:
        archived: include archived projects.
        root_only: return only top-level projects (no sub-projects).
    """
    return _request(
        "GET", "/projects", params={"archived": archived, "rootOnly": root_only}
    )


@mcp.tool()
def get_project(project_id: str) -> dict:
    """Get details for a single project."""
    return _request("GET", f"/project/{project_id}")


@mcp.tool()
def get_project_tasks(
    project_id: str, closed: bool = False, subfolders: bool = False
) -> list:
    """List tasks in a project.

    Args:
        project_id: the project id.
        closed: include closed/done tasks.
        subfolders: include tasks from sub-projects/folders.
    """
    return _request(
        "GET",
        f"/project/{project_id}/tasks",
        params={"closed": closed, "subfolders": subfolders},
    )


@mcp.tool()
def get_project_users(project_id: str) -> list:
    """List users who are members of a project."""
    return _request("GET", f"/project/{project_id}/users")


@mcp.tool()
def get_task(task_id: str) -> dict:
    """Get full details for a single task (does NOT include comments;
    use get_task_messages for the comment thread)."""
    return _request("GET", f"/task/{task_id}")


@mcp.tool()
def get_task_messages(task_id: str) -> list:
    """Get the messages/comments on a task (the conversation thread).

    GoodDay stores comments as task messages; this returns them with their
    author, timestamp, text, and any associated status changes.
    """
    return _request("GET", f"/task/{task_id}/messages")


@mcp.tool()
def get_my_tasks(closed: bool = False, user_id: str | None = None) -> list:
    """Get tasks assigned to you (or to user_id if given).

    Args:
        closed: include closed/done tasks.
        user_id: target user; defaults to GOODDAY_USER_ID.
    """
    uid = _actor(user_id)
    return _request(
        "GET", f"/user/{uid}/assigned-tasks", params={"closed": closed}
    )


@mcp.tool()
def get_action_required_tasks(user_id: str | None = None) -> list:
    """Get tasks that require action from you (or from user_id if given).

    Args:
        user_id: target user; defaults to GOODDAY_USER_ID.
    """
    uid = _actor(user_id)
    return _request("GET", f"/user/{uid}/action-required-tasks")


@mcp.tool()
def list_users(deleted: bool = False) -> list:
    """List all users in the organization.

    Args:
        deleted: include deactivated/deleted users.
    """
    return _request("GET", "/users", params={"deleted": deleted})


@mcp.tool()
def get_user(user_id: str) -> dict:
    """Get details for a single user."""
    return _request("GET", f"/user/{user_id}")


@mcp.tool()
def find_user(query: str) -> list:
    """Find users by matching a substring against name or email (case-insensitive).

    Useful for looking up your own user id to set GOODDAY_USER_ID.
    """
    q = query.lower()
    users = _request("GET", "/users")
    matches = []
    for u in users:
        haystack = " ".join(
            str(u.get(k, "")) for k in ("name", "firstName", "lastName", "email")
        ).lower()
        if q in haystack:
            matches.append(u)
    return matches


# --------------------------------------------------------------------------- #
# Write tools
# --------------------------------------------------------------------------- #


@mcp.tool()
def create_task(
    project_id: str,
    title: str,
    message: str | None = None,
    to_user_id: str | None = None,
    from_user_id: str | None = None,
    deadline: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    priority: int | None = None,
    task_type_id: str | None = None,
    parent_task_id: str | None = None,
    estimate: int | None = None,
) -> dict:
    """Create a task in a project.

    Args:
        project_id: target project id (required).
        title: task title (required).
        message: task description / first message.
        to_user_id: assignee user id.
        from_user_id: creator/actor user id; defaults to GOODDAY_USER_ID.
        deadline / start_date / end_date: dates as 'YYYY-MM-DD'.
        priority: numeric priority (1-50 per GoodDay scale).
        task_type_id: task type id.
        parent_task_id: parent task id to create this as a subtask.
        estimate: estimate in minutes.
    """
    body = _compact(
        projectId=project_id,
        title=title,
        fromUserId=_actor(from_user_id),
        message=message,
        toUserId=to_user_id,
        deadline=deadline,
        startDate=start_date,
        endDate=end_date,
        priority=priority,
        taskTypeId=task_type_id,
        parentTaskId=parent_task_id,
        estimate=estimate,
    )
    return _request("POST", "/tasks", json=body)


@mcp.tool()
def update_task_status(
    task_id: str,
    status_id: str,
    message: str | None = None,
    user_id: str | None = None,
) -> dict:
    """Change a task's status.

    Args:
        task_id: task to update.
        status_id: new status id (get valid ids from the project/task).
        message: optional comment to accompany the change.
        user_id: actor user id; defaults to GOODDAY_USER_ID.

    Restricted to your own tasks unless GOODDAY_WRITE_OWN_ONLY=0.
    """
    uid = _actor(user_id)
    _ensure_own_task(task_id, uid)
    body = _compact(userId=uid, statusId=status_id, message=message)
    return _request("PUT", f"/task/{task_id}/status", json=body)


@mcp.tool()
def add_task_comment(
    task_id: str, message: str, user_id: str | None = None
) -> dict:
    """Add a comment/message to a task.

    Args:
        task_id: task to comment on.
        message: the comment text.
        user_id: actor user id; defaults to GOODDAY_USER_ID.

    Restricted to your own tasks unless GOODDAY_WRITE_OWN_ONLY=0.
    """
    uid = _actor(user_id)
    _ensure_own_task(task_id, uid)
    body = _compact(userId=uid, message=message)
    return _request("POST", f"/task/{task_id}/comment", json=body)


if __name__ == "__main__":
    mcp.run()
