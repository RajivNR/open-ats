"""The MCP server: AI tools reach openATS through the same keys and permissions."""

from __future__ import annotations

import json

from test_http import add_member, apply, login
from test_http import http as http
from test_integrations import bearer, issue
from test_overview import apply_as, book


def rpc(client, key, method, params=None, id_=1):
    body = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        body["params"] = params
    response = client.post("/api/mcp", headers=bearer(key), json=body)
    assert response.status_code == 200, response.text
    return response.json()


def call(client, key, name, arguments):
    result = rpc(client, key, "tools/call", {"name": name, "arguments": arguments})["result"]
    return result, result["content"][0]["text"]


def test_an_ai_tool_connects_lists_tools_and_reads_candidates(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    key = issue(client, "Claude")["token"]
    client.cookies.clear()

    hello = rpc(client, key, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "test", "version": "1"}})
    assert hello["result"]["serverInfo"]["name"] == "openats"
    assert "tools" in hello["result"]["capabilities"]
    note = client.post("/api/mcp", headers=bearer(key),
                       json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202

    names = {t["name"] for t in rpc(client, key, "tools/list")["result"]["tools"]}
    assert {"list_jobs", "search_candidates", "get_candidate", "add_note"} <= names
    # Nothing that moves, rejects or hires.
    assert not any(w in n for n in names for w in ("move", "reject", "hire", "offer"))

    result, text = call(client, key, "search_candidates", {"query": "Ada"})
    assert result["isError"] is False and "Ada" in text
    candidate = db.execute("select candidate_id from application where id=%s",
                           (application,)).fetchone()["candidate_id"]
    result, text = call(client, key, "get_candidate", {"candidate_id": str(candidate)})
    assert result["isError"] is False and "Ada" in text

    result, _ = call(client, key, "add_note", {"candidate_id": str(candidate),
                                               "text": "Worth a second look for the SQL role."})
    assert result["isError"] is False
    assert db.execute("select count(*) n from note where candidate_id=%s and body_md like %s",
                      (candidate, "Worth a second%")).fetchone()["n"] == 1

    result, text = call(client, key, "list_jobs", {})
    assert result["isError"] is False and json.loads(text)


def test_read_only_keys_cannot_write_and_strangers_are_refused(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    reader = issue(client, "Reader", access="read_only")["token"]
    client.cookies.clear()
    candidate = db.execute("select candidate_id from application where id=%s",
                           (application,)).fetchone()["candidate_id"]

    names = {t["name"] for t in rpc(client, reader, "tools/list")["result"]["tools"]}
    assert "add_note" not in names
    result, text = call(client, reader, "add_note", {"candidate_id": str(candidate), "text": "x"})
    assert result["isError"] is True and "403" in text

    result, text = call(client, reader, "get_candidate", {"candidate_id": "../auth/me"})
    assert result["isError"] is True
    assert rpc(client, reader, "no/such")["error"]["code"] == -32601

    anonymous = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert anonymous.status_code == 401


READ_TOOLS = {
    "whats_waiting_on_me", "list_jobs", "get_job", "job_pipeline", "job_applicants",
    "job_health", "search_candidates", "get_candidate", "candidate_notes",
    "who_owes_feedback", "list_interviews", "panel_feedback", "approvals_waiting",
    "candidate_replies_waiting", "hiring_numbers", "hiring_plan", "weekly_summary",
}


def test_a_read_only_assistant_answers_who_owes_feedback(http):
    client, db, data = http
    owen = apply_as(client, data, "Owen", "owen.mcp@example.test")
    rae = add_member(db, data["org"], "recruiter", f"rae-{data['slug']}@example.test", "Rae")
    held = book(db, data, owen, data["user"], when="-3 days")
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (data["org"], held, rae),
    )
    # Rae's scorecard is in; the owner's is not.
    db.execute(
        "insert into scorecard (org_id, application_id, interview_id, template_id,"
        " submitted_by, submitted_at, overall)"
        " select %s,%s,%s, t.id, %s, now(), 'yes' from scorecard_template t"
        " where t.org_id = %s order by t.created_at limit 1",
        (data["org"], owen, held, rae, data["org"]),
    )
    book(db, data, owen, data["user"], when="2 days")
    login(client, data)
    key = issue(client, "Claude", access="read_only")["token"]
    client.cookies.clear()

    hello = rpc(client, key, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                             "clientInfo": {"name": "test", "version": "1"}})
    assert hello["result"]["protocolVersion"] == "2025-11-25"
    tools = rpc(client, key, "tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == READ_TOOLS
    assert all(t["annotations"]["readOnlyHint"] for t in tools)

    result, text = call(client, key, "who_owes_feedback", {})
    assert result["isError"] is False, text
    owed = json.loads(text)
    assert owed["interviews_waiting"] == 1
    item = owed["items"][0]
    assert item["candidate"] == "Owen Tester" and item["application_id"] == owen
    assert item["owed_by"] == ["Owner"] and item["already_in"] == ["Rae"]
    assert item["days_since"] in (2, 3)

    result, text = call(client, key, "who_owes_feedback", {"job_id": str(data["job"])})
    assert json.loads(text)["interviews_waiting"] == 1

    result, text = call(client, key, "list_interviews", {"view": "upcoming"})
    assert result["isError"] is False and json.loads(text)["total"] == 1

    result, text = call(client, key, "panel_feedback", {"application_id": owen})
    assert result["isError"] is False and "Rae" in text

    # Every other reading tool answers too.
    for name, arguments in [
        ("whats_waiting_on_me", {}),
        ("job_applicants", {"job_id": str(data["job"])}),
        ("approvals_waiting", {}),
        ("candidate_replies_waiting", {}),
        ("hiring_numbers", {"days": 30}),
        ("hiring_plan", {}),
        ("weekly_summary", {}),
    ]:
        result, text = call(client, key, name, arguments)
        assert result["isError"] is False, (name, text)
    week = json.loads(call(client, key, "weekly_summary", {})[1])
    assert set(week) == {"headline", "summary"}
    # The email's greeting would name the key, and its sign-off is about the email.
    assert "Hello" not in week["summary"] and "You get this" not in week["summary"]
    approvals = json.loads(call(client, key, "approvals_waiting", {})[1])
    assert set(approvals) == {"jobs", "offers"}

    result, text = call(client, key, "list_interviews", {"view": "feedback"})
    assert result["isError"] is True
    result, text = call(client, key, "who_owes_feedback", {"job_id": "x?who=mine"})
    assert result["isError"] is True


def test_keys_read_what_assistants_ask_but_never_change_it(http):
    client, db, data = http
    apply(client, data)
    login(client, data)
    writer = issue(client, "Writer")["token"]
    client.cookies.clear()

    assert client.get("/api/overview", headers=bearer(writer)).status_code == 200
    assert client.get("/api/interviews", headers=bearer(writer)).status_code == 200
    # Even a read and write key cannot act through these: approving, booking,
    # answering a candidate stay with people signed in to openATS.
    nothing = "00000000-0000-0000-0000-000000000000"
    for method, path in (("POST", f"/api/approvals/offers/{nothing}/decide"),
                         ("PUT", f"/api/interviews/{nothing}/notes"),
                         ("POST", f"/api/inbox/{nothing}/handled")):
        response = client.request(method, path, headers=bearer(writer), json={})
        assert response.status_code == 403, (path, response.text)
        assert "not change" in response.text
