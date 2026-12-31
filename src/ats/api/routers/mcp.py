"""An MCP server, so a team's own AI tools can work with openATS.

Model Context Protocol over streamable HTTP at /api/mcp: JSON-RPC requests in,
JSON responses out (the spec allows a plain JSON answer instead of a stream).
Clients authenticate with an openATS API key as a bearer token: Claude Code,
Claude Desktop, Cursor, VS Code and others take one in their MCP configuration.

Every tool calls openATS's own HTTP API in-process with the caller's key, so
permissions, row-level security and the API key allowlist apply exactly as
they do to any integration: a tool can never see more than the key can.

The tools read and search, and one writes a note. Moving, rejecting, hiring and
approving stay with people in openATS: an agent can prepare a decision, not take
it. A read-only key is offered only the tools that read.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ats.api.deps import Session

router = APIRouter(tags=["mcp"])
PROTOCOL_VERSION = "2025-06-18"
# Versions whose requests this server answers the same way; a client asking for
# one of them gets it back, any other gets ours (the client then decides).
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_TEXT = 60_000
INSTRUCTIONS = (
    "Tools for reading openATS: what needs the person today, jobs and pipelines, "
    "candidates, interviews and who still owes feedback, a panel's scorecards, "
    "approvals waiting, candidate replies waiting and hiring numbers. With a read "
    "and write key, one tool adds a note. Decisions about candidates (moving, "
    "rejecting, hiring, approving) are made by people in openATS; suggest them, "
    "do not claim to have made them. Names and dates in answers come from "
    "openATS: quote them, do not guess what is missing."
)


def _schema(
    properties: dict[str, Any] | None = None, required: list[str] | None = None
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = required
    return schema


ID = {"type": "string", "description": "An id from another tool's answer."}
JOB_FILTER = {"type": "string", "description": "Only this job (an id from list_jobs)."}
READS = {"readOnlyHint": True, "openWorldHint": False}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "whats_waiting_on_me",
        "description": "What needs the key's member today: candidates to move, panels "
        "ready for a decision, offers to send, feedback they owe, people waiting too "
        "long, mentions, interviews coming up and jobs to close.",
        "inputSchema": _schema(),
        "annotations": READS,
    },
    {
        "name": "list_jobs",
        "description": "The jobs this key can see, with status, active applications and "
        "anything needing attention.",
        "inputSchema": _schema(),
        "annotations": READS,
    },
    {
        "name": "get_job",
        "description": "One job's details: description, requirements, pay, places, hiring team.",
        "inputSchema": _schema({"job_id": ID}, ["job_id"]),
        "annotations": READS,
    },
    {
        "name": "job_pipeline",
        "description": "A job's pipeline: each stage and the active candidates in it, "
        "with days in stage.",
        "inputSchema": _schema({"job_id": ID}, ["job_id"]),
        "annotations": READS,
    },
    {
        "name": "job_applicants",
        "description": "Everyone who applied to a job, including people no longer in the "
        "running, with their status and how to reach them.",
        "inputSchema": _schema({"job_id": ID}, ["job_id"]),
        "annotations": READS,
    },
    {
        "name": "job_health",
        "description": "A job's funnel and what needs attention: people waiting, late "
        "feedback, quiet or filled jobs.",
        "inputSchema": _schema({"job_id": ID}, ["job_id"]),
        "annotations": READS,
    },
    {
        "name": "search_candidates",
        "description": "Search candidates by name, contact details, skills, employers or schools.",
        "inputSchema": _schema(
            {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            ["query"],
        ),
        "annotations": READS,
    },
    {
        "name": "get_candidate",
        "description": "A candidate's profile: work history, education, skills and applications.",
        "inputSchema": _schema({"candidate_id": ID}, ["candidate_id"]),
        "annotations": READS,
    },
    {
        "name": "candidate_notes",
        "description": "The team's notes on a candidate that this key may read.",
        "inputSchema": _schema({"candidate_id": ID}, ["candidate_id"]),
        "annotations": READS,
    },
    {
        "name": "who_owes_feedback",
        "description": "Interviews that have happened where an interviewer's scorecard is "
        "still out, oldest first: who owes it, for which candidate and job, and how many "
        "days since the interview.",
        "inputSchema": _schema({"job_id": JOB_FILTER}),
        "annotations": READS,
    },
    {
        "name": "list_interviews",
        "description": "Interviews by view: upcoming, past, or still to schedule. Each "
        "carries its panel and whether each person's scorecard is in.",
        "inputSchema": _schema(
            {
                "view": {"type": "string", "enum": ["upcoming", "past", "unscheduled"]},
                "job_id": JOB_FILTER,
                "only_mine": {
                    "type": "boolean",
                    "description": "Only interviews the key's member sits on.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            }
        ),
        "annotations": READS,
    },
    {
        "name": "panel_feedback",
        "description": "The interview panel's feedback on one application: each "
        "interviewer's scorecard, recommendation and who has not sent theirs.",
        "inputSchema": _schema({"application_id": ID}, ["application_id"]),
        "annotations": READS,
    },
    {
        "name": "approvals_waiting",
        "description": "Jobs and offers waiting for the key's member to approve.",
        "inputSchema": _schema(),
        "annotations": READS,
    },
    {
        "name": "candidate_replies_waiting",
        "description": "Candidate messages nobody has answered yet, longest waiting first.",
        "inputSchema": _schema(
            {
                "only_mine": {
                    "type": "boolean",
                    "description": "Only threads assigned to the key's member.",
                }
            }
        ),
        "annotations": READS,
    },
    {
        "name": "hiring_numbers",
        "description": "Hiring analytics over a period: applications, sources, stage "
        "conversion, time to hire, offers.",
        "inputSchema": _schema(
            {
                "days": {"type": "integer", "minimum": 7, "maximum": 730},
                "job_id": JOB_FILTER,
            }
        ),
        "annotations": READS,
    },
    {
        "name": "hiring_plan",
        "description": "Open jobs against their target dates: forecast fill dates and "
        "which are behind.",
        "inputSchema": _schema(),
        "annotations": READS,
    },
    {
        "name": "weekly_summary",
        "description": "The past week in hiring: applications, interviews, offers, hires.",
        "inputSchema": _schema(),
        "annotations": READS,
    },
    {
        "name": "add_note",
        "description": "Add a note to a candidate, visible to the team. Needs a read and write key."
        " Write it as a draft for people to act on; it changes nothing else.",
        "inputSchema": _schema(
            {"candidate_id": ID, "text": {"type": "string", "maxLength": 10000}},
            ["candidate_id", "text"],
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
]

Request_ = tuple[str, str, dict[str, Any] | None]


def _owed(data: Any) -> Any:
    """Shorten the awaiting-feedback interview list to who owes what."""
    now = dt.datetime.now(dt.UTC)
    owed = []
    for item in data.get("items", []):
        held = item.get("ends_at") or item.get("starts_at")
        days = None
        if held:
            days = (now - dt.datetime.fromisoformat(str(held).replace("Z", "+00:00"))).days
        owed.append(
            {
                "candidate": item["candidate_name"],
                "candidate_id": item["candidate_id"],
                "application_id": item["application_id"],
                "job": item["job_title"],
                "interview": item["title"],
                "held_at": held,
                "days_since": days,
                "owed_by": [
                    seat["name"]
                    for seat in item.get("panel", [])
                    if seat.get("role") == "interviewer" and not seat.get("submitted")
                ],
                "already_in": [
                    seat["name"]
                    for seat in item.get("panel", [])
                    if seat.get("role") == "interviewer" and seat.get("submitted")
                ],
            }
        )
    return {"interviews_waiting": data.get("total", len(owed)), "shown": len(owed), "items": owed}


def _week(data: Any) -> Any:
    """The weekly summary email's content, without its greeting and sign-off: the
    greeting would name the key, and the sign-off is about the email."""
    gap = "\n\n"
    paragraphs = str(data.get("preview_body") or "").split(gap)
    kept = [
        p
        for p in paragraphs
        if not p.startswith("Hello ") and not p.startswith("You get this because")
    ]
    return {"headline": data.get("preview_subject"), "summary": gap.join(kept)}


SHAPES: dict[str, Callable[[Any], Any]] = {"who_owes_feedback": _owed, "weekly_summary": _week}


def _call(name: str, args: dict[str, Any]) -> list[tuple[str, Request_]]:
    """The openATS API requests a tool makes, each with the name its answer goes under."""

    def need(key: str) -> str:
        value = str(args.get(key) or "").strip()
        if not value or "/" in value or "?" in value or "#" in value:
            raise ValueError(f"Give {key}.")
        return value

    def query(**params: Any) -> str:
        kept = {k: v for k, v in params.items() if v not in (None, "")}
        return f"?{httpx.QueryParams(kept)}" if kept else ""

    def job_filter() -> str | None:
        return need("job_id") if args.get("job_id") else None

    def number(key: str, default: int, low: int, high: int) -> int:
        try:
            return max(low, min(int(args.get(key) or default), high))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a number.") from exc

    one: Request_
    if name == "whats_waiting_on_me":
        one = ("GET", "/api/overview", None)
    elif name == "list_jobs":
        one = ("GET", "/api/jobs", None)
    elif name == "get_job":
        one = ("GET", f"/api/jobs/{need('job_id')}", None)
    elif name == "job_pipeline":
        one = ("GET", f"/api/jobs/{need('job_id')}/board", None)
    elif name == "job_applicants":
        one = ("GET", f"/api/jobs/{need('job_id')}/applications", None)
    elif name == "job_health":
        one = ("GET", f"/api/jobs/{need('job_id')}/health", None)
    elif name == "search_candidates":
        limit = number("limit", 10, 1, 50)
        one = (
            "GET",
            f"/api/candidates/search{query(q=str(args.get('query') or ''), limit=limit)}",
            None,
        )
    elif name == "get_candidate":
        one = ("GET", f"/api/candidates/{need('candidate_id')}/profile", None)
    elif name == "candidate_notes":
        one = ("GET", f"/api/candidates/{need('candidate_id')}/notes", None)
    elif name == "who_owes_feedback":
        params = query(view="awaiting_feedback", who="everyone", job_id=job_filter(), limit=100)
        one = ("GET", f"/api/interviews{params}", None)
    elif name == "list_interviews":
        view = str(args.get("view") or "upcoming")
        if view not in ("upcoming", "past", "unscheduled"):
            raise ValueError("view is upcoming, past or unscheduled.")
        who = "mine" if args.get("only_mine") else "everyone"
        limit = number("limit", 25, 1, 100)
        params = query(view=view, who=who, job_id=job_filter(), limit=limit)
        one = ("GET", f"/api/interviews{params}", None)
    elif name == "panel_feedback":
        one = ("GET", f"/api/applications/{need('application_id')}/debrief", None)
    elif name == "approvals_waiting":
        return [
            ("jobs", ("GET", "/api/approvals/requisitions", None)),
            ("offers", ("GET", "/api/approvals/offers", None)),
        ]
    elif name == "candidate_replies_waiting":
        show = "mine" if args.get("only_mine") else "waiting"
        one = ("GET", f"/api/inbox{query(show=show)}", None)
    elif name == "hiring_numbers":
        days = number("days", 90, 7, 730)
        one = ("GET", f"/api/analytics{query(days=days, job_id=job_filter())}", None)
    elif name == "hiring_plan":
        one = ("GET", "/api/reports/hiring-plan", None)
    elif name == "weekly_summary":
        one = ("GET", "/api/reports/weekly-summary", None)
    elif name == "add_note":
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("Write the note.")
        one = ("POST", f"/api/candidates/{need('candidate_id')}/notes", {"body_md": text[:10000]})
    else:
        raise KeyError(name)
    return [("", one)]


def _result(id_: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _error(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _refused(text: str) -> dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": text}]}


async def _tool(request: Request, name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        calls = _call(name, args)
    except KeyError:
        return _refused(f"No tool called {name}.")
    except ValueError as exc:
        return _refused(str(exc))
    transport = httpx.ASGITransport(app=request.app)
    headers = {"Authorization": request.headers.get("authorization", "")}
    answers: dict[str, Any] = {}
    async with httpx.AsyncClient(transport=transport, base_url="http://ats.internal") as client:
        for label, (method, path, body) in calls:
            response = await client.request(method, path, json=body, headers=headers)
            try:
                data = response.json()
            except ValueError:
                data = {"detail": response.text[:500]}
            if response.status_code >= 400:
                detail = data.get("detail") if isinstance(data, dict) else data
                return _refused(f"openATS refused ({response.status_code}): {detail}")
            answers[label] = data
    data = answers[""] if "" in answers else answers
    if name in SHAPES:
        data = SHAPES[name](data)
    text = json.dumps(data, default=str)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + " …(cut short; ask for less)"
    return {"content": [{"type": "text", "text": text}], "isError": False}


@router.post("/mcp")
async def mcp(request: Request, session: Session) -> Response:
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse(_error(None, -32700, "Not JSON."), status_code=400)
    batch = message if isinstance(message, list) else [message]
    answers = []
    for item in batch:
        if not isinstance(item, dict) or item.get("jsonrpc") != "2.0" or "method" not in item:
            answers.append(
                _error(
                    item.get("id") if isinstance(item, dict) else None,
                    -32600,
                    "Not a JSON-RPC 2.0 request.",
                )
            )
            continue
        method, id_ = item["method"], item.get("id")
        params = item.get("params") or {}
        if id_ is None:
            continue  # A notification, such as notifications/initialized: nothing to say.
        if method == "initialize":
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            answers.append(
                _result(
                    id_,
                    {
                        "protocolVersion": asked
                        if asked in PROTOCOL_VERSIONS
                        else PROTOCOL_VERSION,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "openats", "title": "openATS", "version": "1.1.0"},
                        "instructions": INSTRUCTIONS,
                    },
                )
            )
        elif method == "ping":
            answers.append(_result(id_, {}))
        elif method == "tools/list":
            tools = (
                TOOLS
                if not session.read_only
                else [t for t in TOOLS if t["annotations"].get("readOnlyHint")]
            )
            answers.append(_result(id_, {"tools": tools}))
        elif method == "tools/call":
            answers.append(
                _result(
                    id_,
                    await _tool(
                        request, str(params.get("name")), dict(params.get("arguments") or {})
                    ),
                )
            )
        else:
            answers.append(_error(id_, -32601, f"Unknown method {method}."))
    if not answers:
        return Response(status_code=202)
    body = answers if isinstance(message, list) else answers[0]
    return JSONResponse(body)
