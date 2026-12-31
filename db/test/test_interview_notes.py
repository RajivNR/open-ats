"""Private working notes, panel access, and candidate erasure."""

from test_http import add_member, login, switch_user
from test_http import http as http
from test_overview import apply_as, book


def test_notes_are_autosaveable_and_private_to_each_panelist(http):
    client, db, data = http
    application = apply_as(client, data, "Nora", "nora.notes@example.test")
    interview = book(db, data, application, data["user"], when="-1 hour")
    colleague_email = f"panel-{data['slug']}@example.test"
    colleague = add_member(db, data["org"], "interviewer", colleague_email, "Panelist")
    db.execute(
        "insert into interview_participant(org_id,interview_id,user_id) values(%s,%s,%s)",
        (data["org"], interview, colleague),
    )
    url = f"/api/interviews/{interview}/notes"

    login(client, data)
    empty = client.get(url)
    assert empty.status_code == 200, empty.text
    assert empty.json()["content"] == ""
    assert empty.json()["candidate_name"] == "Nora Tester"
    first = client.put(url, json={"content": "Asked about a migration"})
    assert first.status_code == 200, first.text
    assert first.json()["updated_at"] is not None
    updated = client.put(url, json={"content": "Asked about a migration\nGood example"})
    assert updated.status_code == 200
    assert client.get(url).json()["content"] == "Asked about a migration\nGood example"
    assert db.execute(
        "select count(*) as n from interview_note where interview_id=%s", (interview,)
    ).fetchone()["n"] == 1

    switch_user(client, colleague_email)
    assert client.get(url).json()["content"] == ""
    assert client.put(url, json={"content": "My own observations"}).status_code == 200
    assert client.get(url).json()["content"] == "My own observations"
    switch_user(client, data["email"])
    assert client.get(url).json()["content"] == "Asked about a migration\nGood example"

    # A manager who can view the application still cannot read panel drafts.
    db.execute(
        "delete from interview_participant where interview_id=%s and user_id=%s",
        (interview, data["user"]),
    )
    assert client.get(url).status_code == 404
    assert client.put(url, json={"content": "Override"}).status_code == 404


def test_notes_require_a_scheduled_live_interview_and_are_erased(http):
    client, db, data = http
    application = apply_as(client, data, "Iris", "iris.notes@example.test")
    interview = book(db, data, application, data["user"], when="1 day")
    login(client, data)
    url = f"/api/interviews/{interview}/notes"
    assert client.put(url, json={"content": "Preparation"}).status_code == 200
    assert client.put(url, json={"content": "x" * 20001}).status_code == 422
    db.execute("update interview set status='cancelled' where id=%s", (interview,))
    assert client.get(url).status_code == 409
    assert client.put(url, json={"content": "No interview"}).status_code == 409

    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute("select erase_candidate_internal(%s,%s,null,%s)",
               (candidate, "Candidate request", data["user"]))
    assert db.execute(
        "select count(*) as n from interview_note where interview_id=%s", (interview,)
    ).fetchone()["n"] == 0
