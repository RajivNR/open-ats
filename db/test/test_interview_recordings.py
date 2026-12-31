"""Interview recordings: private memos, consent before recording the candidate,
chunked upload and playback, expiry and erasure."""

from pathlib import Path

from test_http import add_member, login, switch_user
from test_http import http as http
from test_overview import apply_as, book

from ats.config import settings


def panelist(db, data, interview, email):
    user = add_member(db, data["org"], "interviewer", email, "Panelist")
    db.execute(
        "insert into interview_participant(org_id,interview_id,user_id) values(%s,%s,%s)",
        (data["org"], interview, user),
    )
    return user


def start(client, interview, kind="memo", source="microphone",
          content_type="audio/webm;codecs=opus"):
    return client.post(f"/api/interviews/{interview}/recordings",
                       json={"kind": kind, "source": source, "content_type": content_type})


def upload(client, interview, recording, seq, data: bytes):
    return client.put(f"/api/interviews/{interview}/recordings/{recording}/parts/{seq}",
                      content=data, headers={"Content-Type": "application/octet-stream"})


def queued(db, recording):
    return db.execute(
        "select count(*) as n from storage_purge where storage_key like %s and purged_at is null",
        (f"recordings/%/{recording}/%",),
    ).fetchone()["n"]


def test_a_memo_uploads_in_chunks_plays_back_and_stays_private(http):
    client, db, data = http
    application = apply_as(client, data, "Mara", "mara.rec@example.test")
    interview = book(db, data, application, data["user"], when="-10 minutes")
    colleague = f"rec-panel-{data['slug']}@example.test"
    panelist(db, data, interview, colleague)
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"

    started = start(client, interview)
    assert started.status_code == 201, started.text
    memo = started.json()
    assert memo["status"] == "recording" and memo["content_type"] == "audio/webm;codecs=opus"
    assert upload(client, interview, memo["id"], 0, b"HEADER-").status_code == 200
    assert upload(client, interview, memo["id"], 1, b"first ").status_code == 200
    # A retried chunk replaces itself rather than counting twice.
    assert upload(client, interview, memo["id"], 1, b"second").status_code == 200
    finished = client.post(f"{base}/{memo['id']}/finish", json={"duration_seconds": 12})
    assert finished.status_code == 200, finished.text
    assert finished.json()["status"] == "ready"
    assert finished.json()["size_bytes"] == len(b"HEADER-second")
    assert upload(client, interview, memo["id"], 2, b"late").status_code == 409

    listed = client.get(base).json()
    assert [r["id"] for r in listed["recordings"]] == [memo["id"]]
    assert listed["consent"] is None
    assert listed["retention_days"] == 30

    whole = client.get(f"{base}/{memo['id']}/media")
    assert whole.status_code == 200
    assert whole.content == b"HEADER-second"
    assert whole.headers["content-type"] == "audio/webm"
    assert whole.headers["accept-ranges"] == "bytes"
    part = client.get(f"{base}/{memo['id']}/media", headers={"Range": "bytes=4-9"})
    assert part.status_code == 206
    assert part.content == b"ER-sec"
    assert part.headers["content-range"] == "bytes 4-9/13"
    tail = client.get(f"{base}/{memo['id']}/media", headers={"Range": "bytes=-3"})
    assert tail.content == b"ond"
    assert client.get(f"{base}/{memo['id']}/media",
                      headers={"Range": "bytes=50-"}).status_code == 416

    # Another panelist sees, plays and deletes none of it.
    switch_user(client, colleague)
    assert client.get(base).json()["recordings"] == []
    assert client.get(f"{base}/{memo['id']}/media").status_code == 404
    assert client.delete(f"{base}/{memo['id']}").status_code == 404
    assert upload(client, interview, memo["id"], 3, b"x").status_code == 404

    switch_user(client, data["email"])
    assert client.delete(f"{base}/{memo['id']}").status_code == 204
    assert client.get(base).json()["recordings"] == []
    assert queued(db, memo["id"]) == 2


def test_recording_the_interview_needs_the_candidates_consent(http):
    client, db, data = http
    application = apply_as(client, data, "Cato", "cato.rec@example.test")
    interview = book(db, data, application, data["user"], when="-5 minutes")
    colleague = f"rec-consent-{data['slug']}@example.test"
    panelist(db, data, interview, colleague)
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"

    assert start(client, interview, "interview", "call", "video/webm").status_code == 409
    # Sharing the call would capture the candidate, so it is never a memo.
    assert start(client, interview, "memo", "call", "video/webm").status_code == 422
    assert start(client, interview, "memo", "camera", "text/html").status_code == 422

    agreed = client.post(f"/api/interviews/{interview}/recording-consent",
                         json={"granted": True, "statement": "May I record this interview?"})
    assert agreed.status_code == 200, agreed.text
    assert agreed.json()["granted"] is True
    mine = start(client, interview, "interview", "call", "video/webm;codecs=vp8,opus").json()
    assert upload(client, interview, mine["id"], 0, b"call").status_code == 200
    memo = start(client, interview).json()
    assert upload(client, interview, memo["id"], 0, b"memo").status_code == 200

    # Consent covers the interview, so every panelist may record it.
    switch_user(client, colleague)
    assert client.get(base).json()["consent"]["granted"] is True
    theirs = start(client, interview, "interview", "camera", "video/mp4").json()
    assert upload(client, interview, theirs["id"], 0, b"room").status_code == 200

    # The candidate asks to stop: every recording of the interview goes, memos stay.
    withdrawn = client.post(f"/api/interviews/{interview}/recording-consent",
                            json={"granted": False})
    assert withdrawn.status_code == 200
    assert withdrawn.json()["granted"] is False
    assert client.get(base).json()["recordings"] == []
    assert start(client, interview, "interview", "camera", "video/webm").status_code == 409
    switch_user(client, data["email"])
    assert [r["id"] for r in client.get(base).json()["recordings"]] == [memo["id"]]
    assert upload(client, interview, mine["id"], 1, b"more").status_code == 404
    assert queued(db, mine["id"]) == 1 and queued(db, theirs["id"]) == 1

    # The consent log keeps both answers, with what was said and who took it.
    rows = db.execute(
        "select granted, captured_via, evidence from consent_record"
        " where purpose='interview_recording' and evidence->>'interview_id'=%s"
        " order by occurred_at",
        (str(interview),),
    ).fetchall()
    assert [r["granted"] for r in rows] == [True, False]
    assert rows[0]["captured_via"] == "interviewer_attestation"
    assert rows[0]["evidence"]["statement"].startswith("With your permission")
    assert rows[0]["evidence"]["recorded_by"] == str(data["user"])


def test_recordings_expire_and_go_with_the_candidate(http):
    client, db, data = http
    application = apply_as(client, data, "Edda", "edda.rec@example.test")
    interview = book(db, data, application, data["user"], when="-2 hours")
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"

    old = start(client, interview, "memo", "camera", "video/webm").json()
    upload(client, interview, old["id"], 0, b"old")
    kept = start(client, interview).json()
    upload(client, interview, kept["id"], 0, b"kept")
    db.execute("update interview_recording set expires_at = now() - interval '1 minute'"
               " where id=%s", (old["id"],))
    assert db.execute("select expire_interview_recordings(500) as n").fetchone()["n"] == 1
    assert [r["id"] for r in client.get(base).json()["recordings"]] == [kept["id"]]
    assert queued(db, old["id"]) == 1

    # A stored chunk is really removed once the worker purges it.
    stored = Path(settings().storage_root) / f"recordings/{data['org']}/{kept['id']}/0000"
    assert stored.read_bytes() == b"kept"
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    # The erasure a privacy request carries out deletes the files straight after.
    request = client.post("/api/privacy/requests",
                          json={"subject_email": "edda.rec@example.test", "kind": "erasure"}).json()
    erase = f"/api/privacy/requests/{request['id']}"
    client.patch(erase, json={"candidate_id": str(candidate), "status": "in_progress"})
    assert client.post(f"{erase}/erase",
                       json={"confirm_email": "edda.rec@example.test"}).status_code == 200
    assert db.execute("select count(*) as n from interview_recording where interview_id=%s",
                      (interview,)).fetchone()["n"] == 0
    assert not stored.exists()


def test_empty_and_oversized_recordings_are_refused(http, monkeypatch):
    client, db, data = http
    application = apply_as(client, data, "Odo", "odo.rec@example.test")
    interview = book(db, data, application, data["user"], when="-1 hour")
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"

    empty = start(client, interview).json()
    assert client.post(f"{base}/{empty['id']}/finish",
                       json={"duration_seconds": 0}).status_code == 422
    assert client.get(f"{base}/{empty['id']}/media").status_code == 404

    monkeypatch.setenv("MAX_RECORDING_CHUNK_BYTES", "8")
    monkeypatch.setenv("MAX_RECORDING_BYTES", "12")
    settings.cache_clear()
    memo = start(client, interview).json()
    assert upload(client, interview, memo["id"], 0, b"123456789").status_code == 413
    assert upload(client, interview, memo["id"], 0, b"").status_code == 422
    assert upload(client, interview, memo["id"], 0, b"12345678").status_code == 200
    assert upload(client, interview, memo["id"], 1, b"12345").status_code == 413
    assert upload(client, interview, memo["id"], 2000, b"1").status_code == 422

    # Recording stops with the interview: none for a cancelled one.
    db.execute("update interview set status='cancelled' where id=%s", (interview,))
    assert start(client, interview).status_code == 409
    assert client.get(base).status_code == 409
