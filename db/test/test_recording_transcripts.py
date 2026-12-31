"""Written transcripts of interview recordings (0091): set up by an
administrator in the app, approved in the AI register, logged as model runs,
told to the candidate before they agree, and as private and short-lived as
the recording they come from."""

from pathlib import Path

import httpx
import pytest
from test_candidate_portal import enter_portal
from test_http import add_member, login, switch_user
from test_http import http as http
from test_interview_recordings import panelist, start, upload
from test_overview import apply_as, book
from test_recording_controls import SETTING, setting

from ats.config import settings
from ats.core import transcription

SETUP = f"{SETTING}/transcription"
SERVICE = "https://stt.example.test/v1"


class FakeService:
    """An OpenAI-style /audio/transcriptions endpoint."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        # Answers for the file containing a marker, used once each in order;
        # anything else is transcribed. Other tests' queued recordings may run too.
        self.answers: list[tuple[bytes, httpx.Response]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.url.path == "/v1/audio/transcriptions"
        for index, (marker, answer) in enumerate(self.answers):
            if marker in request.content:
                del self.answers[index]
                return answer
        return httpx.Response(200, json={
            "text": "Tell me about a migration. We moved forty services.",
            "language": "english",
            "segments": [
                {"start": 0.0, "end": 2.5, "text": " Tell me about a migration."},
                {"start": 2.5, "end": 6.0, "text": " We moved forty services."},
            ],
        })


@pytest.fixture
def transcripts(http, monkeypatch):
    client, db, data = http
    monkeypatch.setenv("FFMPEG_PATH", "no-such-ffmpeg-here")
    settings.cache_clear()
    service = FakeService()
    monkeypatch.setattr(
        transcription, "http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(service.handle)),
    )
    return client, db, data, service


def setup_service(client, model="whisper-test"):
    """Choose the service and approve it, as an administrator does in Settings."""
    saved = client.put(SETUP, json={"provider": "custom", "url": SERVICE, "model": model,
                                    "api_key": "test-key"})
    assert saved.status_code == 200, saved.text
    approved = client.post(f"{SETUP}/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


def run_worker(client):
    return client.portal.call(transcription.transcribe_recordings, 100)


def finished_memo(client, interview, content=b"memo-audio"):
    memo = start(client, interview).json()
    assert upload(client, interview, memo["id"], 0, content).status_code == 200
    done = client.post(f"/api/interviews/{interview}/recordings/{memo['id']}/finish",
                       json={"duration_seconds": 6})
    assert done.status_code == 200, done.text
    return done.json()


def test_an_administrator_sets_transcripts_up_step_by_step_in_settings(transcripts):
    client, db, data, service = transcripts
    login(client, data)
    setup = client.get(SETUP).json()
    assert setup["service"] is None and setup["on"] is False and setup["locked"] is None
    assert setup["problem"].startswith("Choose a speech-to-text service")
    refused = client.put(f"{SETUP}/switch", json={"on": True})
    assert refused.status_code == 409 and "Choose a speech-to-text" in refused.json()["detail"]

    # OpenAI needs its key; the key is write-only.
    chosen = client.put(SETUP, json={"provider": "openai", "model": "whisper-1"}).json()
    assert chosen["service"]["url"] == "https://api.openai.com/v1"
    assert chosen["service"]["needs_api_key"] is True and chosen["service"]["has_api_key"] is False
    assert chosen["problem"].startswith("Add the OpenAI API key")
    keyed = client.put(SETUP, json={"provider": "openai", "model": "whisper-1",
                                    "api_key": "sk-secret-123"})
    assert keyed.json()["service"]["has_api_key"] is True and "sk-secret" not in keyed.text
    sealed = db.execute("select api_key_sealed from transcription_setting where org_id=%s",
                        (data["org"],)).fetchone()["api_key_sealed"]
    assert sealed and "sk-secret" not in sealed
    assert keyed.json()["problem"].startswith("Approve the speech-to-text service (whisper-1)")
    # Saving again without a key keeps the one saved.
    kept = client.put(SETUP, json={"provider": "openai", "model": "whisper-1"}).json()
    assert kept["service"]["has_api_key"] is True

    # A second of silence proves the key and the model, and nothing about anyone goes.
    tested = client.post(f"{SETUP}/test").json()
    assert tested["ok"] is True and tested["setup"]["service"]["last_test_ok"] is True
    sent = service.calls[-1]
    assert sent.url.host == "api.openai.com"
    assert sent.headers["authorization"] == "Bearer sk-secret-123"
    assert b"silence.wav" in sent.content and b"RIFF" in sent.content
    service.answers.append((b"silence.wav", httpx.Response(401, json={"error": "bad key"})))
    failed = client.post(f"{SETUP}/test").json()
    assert failed["ok"] is False and "refused the API key" in failed["problem"]

    # One step registers and approves it, in this administrator's name.
    approved = client.post(f"{SETUP}/approve").json()
    assert approved["approval"]["status"] == "active"
    assert approved["approval"]["approved_by_name"] == "Owner" and approved["problem"] is None
    entry = db.execute(
        "select provider, version, purpose::text, risk_tier, approved_by from ai_model"
        " where org_id=%s and key='interview-transcriber'", (data["org"],)).fetchone()
    assert entry == {"provider": "OpenAI", "version": "whisper-1", "purpose": "transcription",
                     "risk_tier": "limited", "approved_by": data["user"]}
    on = client.put(f"{SETUP}/switch", json={"on": True}).json()
    assert on["on"] is True and client.get(SETTING).json()["transcripts"] is True
    # Saving the rest of the recording settings leaves transcripts alone.
    assert client.put(SETTING, json={"mode": "all", "retention_days": 20, "panel_sharing": False,
                                     "ask_in_invites": False}).json()["transcripts"] is True

    # Another service means another key and another approval: the saved key
    # only ever goes where it was entered for.
    moved = client.put(SETUP, json={"provider": "custom", "url": SERVICE + "/",
                                    "model": "large-v3"}).json()
    assert moved["service"]["url"] == SERVICE and moved["service"]["has_api_key"] is False
    assert moved["service"]["needs_api_key"] is False and moved["approval"] is None
    assert moved["problem"].startswith("Approve the speech-to-text service (large-v3)")
    assert client.put(SETUP, json={"provider": "custom", "url": "ftp://x", "model": "m"}
                      ).status_code == 422

    member = f"tr-member-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", member, "Member")
    switch_user(client, member)
    assert client.get(SETUP).status_code == 403
    assert client.post(f"{SETUP}/approve").status_code == 403


def test_whoever_runs_the_server_can_name_the_service_or_forbid_transcripts(
        transcripts, monkeypatch):
    client, db, data, service = transcripts
    login(client, data)
    monkeypatch.setenv("TRANSCRIPTION_URL", "http://whisper.internal:9000/v1")
    monkeypatch.setenv("TRANSCRIPTION_MODEL", "large-v3")
    settings.cache_clear()
    setup = client.get(SETUP).json()
    assert setup["service"]["source"] == "server" and setup["service"]["model"] == "large-v3"
    assert client.put(SETUP, json={"provider": "openai", "model": "whisper-1"}).status_code == 409
    assert client.post(f"{SETUP}/approve").json()["problem"] is None
    assert client.put(f"{SETUP}/switch", json={"on": True}).status_code == 200

    status = client.get("/api/integrations/status").json()["transcripts"]
    assert status == {"on": True, "problem": None, "service_host": "whisper.internal:9000",
                      "source": "server"}

    monkeypatch.setenv("INTERVIEW_TRANSCRIPTS", "false")
    settings.cache_clear()
    locked = client.get(SETUP).json()
    assert "INTERVIEW_TRANSCRIPTS=false" in locked["locked"]
    assert locked["problem"] == locked["locked"]
    assert client.put(f"{SETUP}/switch", json={"on": True}).status_code == 409
    assert run_worker(client) == 0


def test_a_finished_memo_is_transcribed_and_the_log_keeps_no_words(transcripts):
    client, db, data, service = transcripts
    application = apply_as(client, data, "Tara", "tara.tr@example.test")
    interview = book(db, data, application, data["user"], when="-20 minutes")
    login(client, data)
    setup_service(client)
    setting(client, transcripts=True)
    base = f"/api/interviews/{interview}/recordings"

    memo = finished_memo(client, interview, b"HEADER-audio")
    assert memo["transcript"]["status"] == "queued"
    assert client.get(f"{base}/{memo['id']}/transcript").json()["segments"] == []

    run_worker(client)
    sent = service.calls[-1]
    assert sent.headers["authorization"] == "Bearer test-key"
    assert b"whisper-test" in sent.content and b"HEADER-audio" in sent.content
    assert b"verbose_json" in sent.content

    listed = client.get(base).json()["recordings"][0]
    assert listed["transcript"] == {"status": "done", "error": None, "language": "english",
                                    "lines": 2}
    lines = client.get(f"{base}/{memo['id']}/transcript").json()
    assert [(line["start"], line["text"]) for line in lines["segments"]] == [
        (0.0, "Tell me about a migration."), (2.5, "We moved forty services.")]

    run = db.execute(
        "select r.status::text, r.input_snapshot, r.output, r.application_id, m.key"
        " from interview_recording_transcript t join model_run r on r.id = t.model_run_id"
        " join ai_model m on m.id = r.ai_model_id where t.recording_id=%s",
        (memo["id"],)).fetchone()
    assert run["status"] == "succeeded" and run["key"] == "interview-transcriber"
    assert str(run["application_id"]) == str(application)
    assert run["output"]["lines"] == 2 and run["input_snapshot"]["service"] == "stt.example.test"
    assert "migration" not in str(run["output"]) + str(run["input_snapshot"])

    # The transcript goes with the recording; the run stays in the log.
    assert client.delete(f"{base}/{memo['id']}").status_code == 204
    assert db.execute("select count(*) n from interview_recording_transcript"
                      " where recording_id=%s", (memo["id"],)).fetchone()["n"] == 0
    assert db.execute("select count(*) n from model_run where application_id=%s",
                      (application,)).fetchone()["n"] == 1


def test_an_interview_is_transcribed_only_when_the_candidate_was_told(transcripts):
    client, db, data, service = transcripts
    email = "uma.tr@example.test"
    application = apply_as(client, data, "Uma", email)
    interview = book(db, data, application, data["user"], when="2 days")
    login(client, data)
    setup_service(client)
    base = f"/api/interviews/{interview}/recordings"

    # Agreed before transcripts were part of what they were told.
    assert client.post(f"/api/interviews/{interview}/recording-consent",
                       json={"granted": True}).status_code == 200
    setting(client, transcripts=True)
    before = start(client, interview, "interview", "camera", "video/webm").json()
    upload(client, interview, before["id"], 0, b"room")
    done = client.post(f"{base}/{before['id']}/finish", json={"duration_seconds": 3}).json()
    assert done["transcript"] is None
    assert "before being told about transcripts" in done["transcript_note"]
    asked = client.post(f"{base}/{before['id']}/transcript")
    assert asked.status_code == 409 and "before being told" in asked.json()["detail"]

    # Asked again, in the portal, the words now mention transcripts.
    statement = client.get(base).json()["consent_statement"]
    assert "written transcript" in statement
    enter_portal(client, db, data, email)
    agreed = client.post(f"/api/portal/interviews/{interview}/recording-consent",
                         json={"granted": True})
    assert agreed.status_code == 200, agreed.text
    question = agreed.json()["interviews"][0]["recording"]
    assert question["transcripts"] is True and question["statement"] == statement
    evidence = db.execute(
        "select evidence from consent_record where purpose='interview_recording'"
        " and evidence->>'interview_id'=%s order by occurred_at desc limit 1",
        (str(interview),)).fetchone()["evidence"]
    assert evidence["transcripts"] is True and evidence["statement"] == statement

    login(client, data)
    after = start(client, interview, "interview", "camera", "video/webm").json()
    upload(client, interview, after["id"], 0, b"room-again")
    finished = client.post(f"{base}/{after['id']}/finish", json={"duration_seconds": 3}).json()
    assert finished["transcript"]["status"] == "queued"


def test_a_shared_recordings_transcript_reaches_the_panel_and_no_one_else(transcripts):
    client, db, data, service = transcripts
    application = apply_as(client, data, "Vera", "vera.tr@example.test")
    interview = book(db, data, application, data["user"], when="-20 minutes")
    colleague = f"tr-panel-{data['slug']}@example.test"
    panelist(db, data, interview, colleague)
    login(client, data)
    setup_service(client)
    setting(client, transcripts=True, panel_sharing=True)
    base = f"/api/interviews/{interview}/recordings"
    memo = finished_memo(client, interview)
    run_worker(client)

    switch_user(client, colleague)
    assert client.get(f"{base}/{memo['id']}/transcript").status_code == 404
    assert db.execute(
        "select count(*) n from interview_recording_transcript where recording_id=%s",
        (memo["id"],)).fetchone()["n"] == 1
    login(client, data)
    assert client.put(f"{base}/{memo['id']}/sharing", json={"shared": True}).status_code == 200
    switch_user(client, colleague)
    shared = client.get(f"{base}/{memo['id']}/transcript")
    assert shared.status_code == 200 and len(shared.json()["segments"]) == 2
    # Only the author asks for one.
    assert client.post(f"{base}/{memo['id']}/transcript").status_code == 404


def test_failures_say_why_and_retry_when_worth_it(transcripts, monkeypatch):
    client, db, data, service = transcripts
    application = apply_as(client, data, "Wen", "wen.tr@example.test")
    interview = book(db, data, application, data["user"], when="-20 minutes")
    login(client, data)
    base = f"/api/interviews/{interview}/recordings"
    # No register entry yet: the setting cannot go on, so nothing is made.
    assert client.put(SETTING, json={"mode": "all", "retention_days": 30,
                                     "panel_sharing": False, "ask_in_invites": False,
                                     "transcripts": True}).status_code == 409
    setup_service(client)
    setting(client, transcripts=True)

    # A service hiccup is tried again later.
    service.answers.append((b"wen-memo", httpx.Response(503, text="busy")))
    memo = finished_memo(client, interview, b"wen-memo")
    run_worker(client)
    state = db.execute("select status, attempts, error, next_attempt_at > now() as later"
                       " from interview_recording_transcript where recording_id=%s",
                       (memo["id"],)).fetchone()
    assert state["status"] == "queued" and state["attempts"] == 1 and state["later"]
    assert "tries again later" in state["error"]

    # A refused key is not.
    db.execute("update interview_recording_transcript set next_attempt_at=now()"
               " where recording_id=%s", (memo["id"],))
    service.answers.append((b"wen-memo", httpx.Response(401, json={"error": "bad key"})))
    run_worker(client)
    failed = client.get(base).json()["recordings"][0]["transcript"]
    assert failed["status"] == "failed" and "refused the API key" in failed["error"]
    assert db.execute(
        "select count(*) n from model_run r join ai_model m on m.id=r.ai_model_id"
        " where r.application_id=%s and r.status='failed'", (application,)).fetchone()["n"] == 2

    # Asking again starts afresh, and this time it works.
    again = client.post(f"{base}/{memo['id']}/transcript")
    assert again.status_code == 200 and again.json()["transcript"]["status"] == "queued"
    run_worker(client)
    assert client.get(base).json()["recordings"][0]["transcript"]["status"] == "done"

    # Too large to send whole, and no ffmpeg to take the sound out.
    monkeypatch.setenv("TRANSCRIPTION_MAX_BYTES", "4")
    settings.cache_clear()
    video = start(client, interview, "memo", "camera", "video/webm").json()
    upload(client, interview, video["id"], 0, b"a video too large")
    client.post(f"{base}/{video['id']}/finish", json={"duration_seconds": 2})
    run_worker(client)
    large = client.get(f"{base}/{video['id']}/transcript").json()
    assert large["status"] == "failed" and "Install ffmpeg" in large["error"]


def test_with_ffmpeg_only_the_sound_is_sent_in_timed_pieces(transcripts, monkeypatch):
    client, db, data, service = transcripts
    application = apply_as(client, data, "Xia", "xia.tr@example.test")
    interview = book(db, data, application, data["user"], when="-20 minutes")
    login(client, data)
    setup_service(client)
    setting(client, transcripts=True)

    def split(ffmpeg, source: Path, folder: Path):
        assert source.read_bytes() == b"VIDEO-HEADER-frames"
        pieces = [folder / "piece000.ogg", folder / "piece001.ogg"]
        for piece in pieces:
            piece.write_bytes(b"opus-" + piece.name.encode())
        return pieces

    monkeypatch.setattr(transcription, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(transcription, "_split", split)
    service.answers += [
        (b"opus-piece000", httpx.Response(200, json={
            "text": "first", "language": "english",
            "segments": [{"start": 1, "end": 2, "text": "First part."}]})),
        # A model that gives only the text, not timed lines, is asked plainly.
        (b"opus-piece001", httpx.Response(400, json={"error": {
            "message": "response_format verbose_json is not compatible with this model"}})),
        (b"opus-piece001", httpx.Response(200, json={"text": "Second part."})),
    ]
    video = start(client, interview, "memo", "camera", "video/webm").json()
    upload(client, interview, video["id"], 0, b"VIDEO-HEADER-")
    upload(client, interview, video["id"], 1, b"frames")
    client.post(f"/api/interviews/{interview}/recordings/{video['id']}/finish",
                json={"duration_seconds": 1500})
    run_worker(client)

    assert service.answers == []
    assert b'name="response_format"\r\n\r\njson\r\n' in service.calls[-1].content
    lines = client.get(
        f"/api/interviews/{interview}/recordings/{video['id']}/transcript").json()["segments"]
    assert [(line["start"], line["text"]) for line in lines] == [
        (1.0, "First part."), (1200.0, "Second part.")]
    run = db.execute(
        "select r.input_snapshot from interview_recording_transcript t"
        " join model_run r on r.id=t.model_run_id where t.recording_id=%s",
        (video["id"],)).fetchone()["input_snapshot"]
    assert run["pieces"] == 2 and run["sound_only"] is True


def test_a_video_is_transcribed_from_the_sound_copy_recorded_beside_it(transcripts):
    client, db, data, service = transcripts
    application = apply_as(client, data, "Yara", "yara.tr@example.test")
    interview = book(db, data, application, data["user"], when="-20 minutes")
    login(client, data)
    setup_service(client)
    setting(client, transcripts=True)
    setup = client.get(SETUP).json()
    # This server has no ffmpeg, so video relies on the sound copy.
    assert setup["ffmpeg"] is False and setup["max_bytes"] == 25 * 1024 * 1024
    base = f"/api/interviews/{interview}/recordings"

    video = start(client, interview, "memo", "camera", "video/webm").json()
    # Started without a sound copy, it takes none.
    assert client.put(f"{base}/{video['id']}/sound-parts/0", content=b"x").status_code == 409

    started = client.post(base, json={"kind": "memo", "source": "camera",
                                      "content_type": "video/webm",
                                      "sound_content_type": "audio/webm;codecs=opus"})
    assert started.status_code == 201, started.text
    both = started.json()
    for seq, chunk in enumerate([b"VIDEO-HEADER-", b"frames"]):
        upload(client, interview, both["id"], seq, chunk)
    for seq, chunk in enumerate([b"SOUND-HEADER-", b"speech"]):
        sent = client.put(f"{base}/{both['id']}/sound-parts/{seq}", content=chunk)
        assert sent.status_code == 200, sent.text
    done = client.post(f"{base}/{both['id']}/finish",
                       json={"duration_seconds": 1800, "sound_complete": True}).json()
    # What is shown and played is the video alone.
    assert done["size_bytes"] == len(b"VIDEO-HEADER-frames")
    assert client.get(f"{base}/{both['id']}/media").content == b"VIDEO-HEADER-frames"

    run_worker(client)
    sent = next(c for c in service.calls if b"SOUND-HEADER-speech" in c.content)
    assert b"VIDEO-HEADER" not in sent.content
    assert client.get(f"{base}/{both['id']}/transcript").json()["status"] == "done"
    snapshot = db.execute(
        "select r.input_snapshot from interview_recording_transcript t"
        " join model_run r on r.id=t.model_run_id where t.recording_id=%s",
        (both["id"],)).fetchone()["input_snapshot"]
    assert snapshot["sound_copy"] is True and snapshot["content_type"] == "audio/webm;codecs=opus"

    # A sound copy with a chunk lost is not used: the video is.
    partial = client.post(base, json={"kind": "memo", "source": "camera",
                                      "content_type": "video/webm",
                                      "sound_content_type": "audio/webm"}).json()
    upload(client, interview, partial["id"], 0, b"VIDEO-ONLY")
    client.put(f"{base}/{partial['id']}/sound-parts/0", content=b"SOUND-PARTIAL")
    client.post(f"{base}/{partial['id']}/finish",
                json={"duration_seconds": 5, "sound_complete": False})
    run_worker(client)
    assert any(b"VIDEO-ONLY" in c.content for c in service.calls)
    assert not any(b"SOUND-PARTIAL" in c.content for c in service.calls)

    # Both tracks go with the recording.
    assert client.delete(f"{base}/{both['id']}").status_code == 204
    assert db.execute(
        "select count(*) n from storage_purge where storage_key like %s and purged_at is null",
        (f"recordings/%/{both['id']}/%",)).fetchone()["n"] == 4
