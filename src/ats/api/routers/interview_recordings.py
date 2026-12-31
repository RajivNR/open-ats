"""Audio and video an interviewer records during an interview.

Migrations 0089 to 0091 hold the rules: recordings are private to whoever
made them unless they share one with the panel, expire on their own, and a
recording of the interview itself, as opposed to a memo of the interviewer's
own thoughts, needs the candidate's consent first. Administrators decide
whether recording is allowed at all, for how long recordings are kept,
whether they may be shared, and whether a written transcript is made of each
(see ats.core.transcription).

The browser uploads a recording in chunks of a few seconds while it runs and
calls finish when it stops. Played back, the chunks are one file again: the
first carries the container header and the rest continue the stream, which is
how MediaRecorder hands them over. While recording video, the browser also
uploads a small sound-only copy, chunk by chunk on a track of its own, which
is what a transcript is made from (migration 0091).
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.administration import Admin
from ats.api.routers.interview_list import panel_interview
from ats.config import settings
from ats.core import storage, transcription
from ats.core.auth import token_hash
from ats.core.email_config import site_address
from ats.core.recordings import consent_statement
from ats.core.sealing import KeysUnusable

router = APIRouter(prefix="/interviews", tags=["interviews"])
settings_router = APIRouter(prefix="/settings/interview-recording", tags=["administration"])

RecordingKind = Literal["memo", "interview"]
RecordingSource = Literal["microphone", "camera", "call"]
RecordingMode = Literal["off", "memos", "all"]
MEDIA_TYPE = re.compile(r"^(audio|video)/(webm|mp4|ogg)(;[ a-z0-9=.,\"-]*)?$")
# As long as a link the team hands out by hand (see candidate_portal): long
# enough to answer before an interview next week, short enough not to linger.
REQUEST_LINK_DAYS = 3


class RecordingSetting(BaseModel):
    mode: RecordingMode = "all"
    retention_days: int = Field(default=30, ge=1, le=365)
    panel_sharing: bool = False
    ask_in_invites: bool = False
    transcripts: bool = False


class RecordingSettingInput(RecordingSetting):
    # Left out, transcripts stay as they are: they are switched on their own
    # screen, once the service is set up (see TranscriptionSwitch).
    transcripts: bool | None = None  # type: ignore[assignment]


class RecordingSettingView(RecordingSetting):
    # The first step still missing before transcripts can be made, if any.
    transcription_problem: str | None = None


TranscriptionProvider = Literal["openai", "custom"]


class TranscriptionServiceView(BaseModel):
    # 'server' when whoever runs the server named the service for everyone.
    source: Literal["server", "organization"]
    provider: TranscriptionProvider
    url: str
    model: str
    # The key itself is never sent back.
    has_api_key: bool
    needs_api_key: bool
    last_test_at: dt.datetime | None = None
    last_test_ok: bool | None = None
    last_test_error: str | None = None


class TranscriptionRegisterEntry(BaseModel):
    id: uuid.UUID
    version: str
    status: Literal["draft", "active", "suspended", "retired"]
    approved_by_name: str | None
    approved_at: dt.datetime | None


class TranscriptionSetup(BaseModel):
    # Why nothing here can be changed: the server forbids transcripts.
    locked: str | None
    service: TranscriptionServiceView | None
    # The AI register entry for the service's model, which must be approved.
    approval: TranscriptionRegisterEntry | None
    on: bool
    # The first step still missing, if any.
    problem: str | None
    # Whether this server can take the sound out of any recording (ffmpeg). Without
    # it, video and long recordings rely on the sound copy recorded beside them.
    ffmpeg: bool = False
    # The largest file sent to the service in one request.
    max_bytes: int = 0


class TranscriptionServiceInput(BaseModel):
    provider: TranscriptionProvider = "openai"
    # Required for your own service; OpenAI's address is known.
    url: str | None = Field(default=None, max_length=300)
    model: str = Field(default="whisper-1", pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")
    # Write-only. Leave out to keep the saved one; an empty string removes it.
    api_key: str | None = Field(default=None, max_length=500)


class TranscriptionSwitch(BaseModel):
    on: bool


class TranscriptionTest(BaseModel):
    ok: bool
    # Why the service did not answer, in words someone can act on.
    problem: str | None
    setup: TranscriptionSetup


class RecordingConsent(BaseModel):
    granted: bool
    occurred_at: dt.datetime
    # candidate_portal when the candidate answered themselves;
    # interviewer_attestation when an interviewer noted the answer in the room.
    captured_via: str


class RecordingRequest(BaseModel):
    requested_at: dt.datetime
    # The email that asked: queued, sent, failed or expired; null without an address.
    email_status: str | None


class TranscriptState(BaseModel):
    # queued and working are on their way; failed says why in error.
    status: Literal["queued", "working", "done", "failed"]
    error: str | None
    language: str | None
    lines: int


class TranscriptLine(BaseModel):
    start: float
    end: float
    text: str


class Transcript(TranscriptState):
    finished_at: dt.datetime | None
    segments: list[TranscriptLine]


class Recording(BaseModel):
    id: uuid.UUID
    kind: RecordingKind
    source: RecordingSource
    content_type: str
    # "recording" after a recording stops without finishing, a closed tab say:
    # what was uploaded still plays.
    status: Literal["recording", "ready"]
    size_bytes: int
    duration_seconds: int | None
    created_at: dt.datetime
    expires_at: dt.datetime
    shared_with_panel: bool = False
    mine: bool = True
    author_name: str | None = None
    # Seconds into the recording the author marked while recording.
    markers: list[int] = []
    transcript: TranscriptState | None = None
    # Why a finished recording without a transcript cannot have one.
    transcript_note: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _transcript(cls, row: Any) -> Any:
        if isinstance(row, dict) and "transcript_status" in row:
            row = dict(row)
            status = row.pop("transcript_status")
            state = {
                "status": status,
                "error": row.pop("transcript_error"),
                "language": row.pop("transcript_language"),
                "lines": row.pop("transcript_lines") or 0,
            }
            row["transcript"] = state if status else None
        return row


class Recordings(BaseModel):
    mode: RecordingMode
    retention_days: int
    # Whether the organization lets interviewers share a recording with the panel.
    panel_sharing: bool
    # Whether a written transcript is made of each recording.
    transcripts: bool = False
    # Set while transcripts are on but cannot be made yet, for an administrator to fix.
    transcription_problem: str | None = None
    # The words read to the candidate or shown to them in the portal.
    consent_statement: str
    consent: RecordingConsent | None
    request: RecordingRequest | None
    recordings: list[Recording]


class ConsentInput(BaseModel):
    granted: bool


class RecordingInput(BaseModel):
    kind: RecordingKind
    source: RecordingSource
    content_type: str = Field(max_length=120)
    # Set when a sound-only copy is recorded beside a video, for its transcript.
    sound_content_type: str | None = Field(default=None, max_length=120)


class FinishInput(BaseModel):
    duration_seconds: int = Field(ge=0, le=24 * 3600)
    # Every part of the sound-only copy was uploaded, so the transcript is made
    # from it. Left out or false, the recording itself is used.
    sound_complete: bool = False


class MarkerInput(BaseModel):
    at_seconds: int = Field(ge=0, le=24 * 3600)


class SharingInput(BaseModel):
    shared: bool


class PartSaved(BaseModel):
    seq: int
    size_bytes: int


COLUMNS = (
    "r.id, r.kind, r.source, r.content_type, r.status, r.size_bytes, r.duration_seconds,"
    " r.created_at, r.expires_at, r.shared_with_panel, r.author_id = current_user_id() as mine,"
    " u.full_name as author_name,"
    " coalesce((select array_agg(m.at_seconds order by m.at_seconds)"
    "   from interview_recording_marker m where m.recording_id = r.id), '{}') as markers,"
    " t.status as transcript_status, t.error as transcript_error,"
    " t.language as transcript_language, jsonb_array_length(t.segments) as transcript_lines,"
    " case when t.recording_id is null and r.status = 'ready'"
    "   then recording_transcribable(r.id) end as transcript_note"
)
FROM = (
    "from interview_recording r left join app_user u on u.id = r.author_id"
    " left join interview_recording_transcript t on t.recording_id = r.id"
)


async def recording_setting(conn: Tx) -> RecordingSetting:
    row = await (
        await conn.execute("select * from recording_setting(current_org_id())")
    ).fetchone()
    return RecordingSetting(**row) if row else RecordingSetting()


async def _consent(conn: Tx, interview_id: uuid.UUID) -> RecordingConsent | None:
    row = await (
        await conn.execute(
            "select granted, occurred_at, captured_via from interview_recording_consent(%s)",
            (interview_id,),
        )
    ).fetchone()
    return RecordingConsent(**row) if row else None


async def _recording(
    conn: Tx, interview_id: uuid.UUID, recording_id: uuid.UUID, *, own: bool = True
) -> dict[str, Any]:
    # Row-level security shows only the caller's own recordings and those shared
    # with their panel, so someone else's and a missing one answer alike.
    row = await (
        await conn.execute(
            f"select {COLUMNS}, r.author_id {FROM} where r.id=%s and r.interview_id=%s",
            (recording_id, interview_id),
        )
    ).fetchone()
    if row is None or (own and not row["mine"]):
        raise HTTPException(404, "No such recording.")
    return dict(row)


def _statement(setting: RecordingSetting) -> str:
    return consent_statement(setting.retention_days, setting.panel_sharing, setting.transcripts)


def _refused(exc: psycopg.Error) -> HTTPException:
    if isinstance(exc, psycopg.errors.NoDataFound):
        return HTTPException(404, "No such interview on your panel.")
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(409, str(exc).splitlines()[0].rstrip(".") + ".")
    raise exc


@router.get("/{interview_id}/recordings", response_model=Recordings)
async def list_recordings(interview_id: uuid.UUID, conn: Tx, caller: Caller) -> Recordings:
    """The caller's recordings of an interview, those the panel shared, and
    whether the interview may be recorded."""
    await panel_interview(conn, interview_id, caller.user_id)
    setting = await recording_setting(conn)
    rows = await (
        await conn.execute(
            f"select {COLUMNS} {FROM} where r.interview_id=%s and r.size_bytes > 0"
            " order by r.created_at",
            (interview_id,),
        )
    ).fetchall()
    request = await (
        await conn.execute(
            "select q.requested_at, m.status as email_status from interview_recording_request q"
            " left join system_email m on m.id = q.notice_email_id where q.interview_id=%s",
            (interview_id,),
        )
    ).fetchone()
    return Recordings(
        mode=setting.mode,
        retention_days=setting.retention_days,
        panel_sharing=setting.panel_sharing,
        transcripts=setting.transcripts,
        transcription_problem=(
            await transcription.organization_problem(conn) if setting.transcripts else None
        ),
        consent_statement=_statement(setting),
        consent=await _consent(conn, interview_id),
        request=RecordingRequest(**request) if request else None,
        recordings=[Recording(**row) for row in rows],
    )


@router.post("/{interview_id}/recording-consent", response_model=RecordingConsent)
async def record_consent(
    interview_id: uuid.UUID, body: ConsentInput, request: Request, conn: Tx, caller: Caller
) -> RecordingConsent:
    """Record the candidate's answer given in the room. A refusal or a withdrawal
    deletes every recording of this interview, other panelists' included."""
    await panel_interview(conn, interview_id, caller.user_id)
    setting = await recording_setting(conn)
    try:
        await conn.execute(
            "select record_interview_recording_consent(%s,%s,%s,%s,%s,%s)",
            (
                interview_id,
                body.granted,
                _statement(setting) if body.granted else "",
                request.client.host if request.client else None,
                request.headers.get("user-agent"),
                setting.transcripts,
            ),
        )
    except psycopg.Error as exc:
        raise _refused(exc) from None
    consent = await _consent(conn, interview_id)
    assert consent is not None
    return consent


@router.post("/{interview_id}/recording-request", response_model=RecordingRequest)
async def ask_candidate(interview_id: uuid.UUID, conn: Tx, caller: Caller) -> RecordingRequest:
    """Ask the candidate, before the interview, whether it may be recorded.

    The question waits in their candidate portal. Mail carries a single-use
    link to it when the site's address is known; asking again sends a new one.
    """
    interview = await panel_interview(conn, interview_id, caller.user_id)
    if interview["status"] == "completed":
        raise HTTPException(409, "This interview has already taken place.")
    about = await (
        await conn.execute(
            "select o.name as org_name, o.slug, coalesce(c.preferred_name, c.first_name) as name"
            "  from organization o, candidate c where o.id = current_org_id() and c.id = %s",
            (interview["candidate_id"],),
        )
    ).fetchone()
    assert about is not None
    base = site_address()
    token = secrets.token_urlsafe(32) if base else None
    starts = interview["starts_at"]
    lines = [
        f"Hello {about['name'] or 'there'},",
        "",
        f"{about['org_name']} would like to record your {interview['title']} for the "
        f"{interview['job_title']} role on {starts.day} {starts:%B %Y}, but only if you agree.",
        "",
        "Saying no will not affect your application, and you can change your answer at any"
        " time, before or after the interview.",
    ]
    if base:
        lines += [
            "",
            "Tell us yes or no in your candidate portal:",
            f"{base}/portal/sign-in#{token}",
            "",
            f"The link works once, for {REQUEST_LINK_DAYS} days. If it has run out, ask for a"
            f" new one at {base}/careers/{about['slug']}/portal",
        ]
    try:
        await conn.execute(
            "select request_recording_consent(%s,%s,%s,%s,now() + make_interval(hours => 24 * %s))",
            (
                interview_id,
                token_hash(token) if token else None,
                f"May we record your interview with {about['org_name']}?",
                "\n".join(lines),
                REQUEST_LINK_DAYS,
            ),
        )
    except psycopg.Error as exc:
        raise _refused(exc) from None
    row = await (
        await conn.execute(
            "select q.requested_at, m.status as email_status from interview_recording_request q"
            " left join system_email m on m.id = q.notice_email_id where q.interview_id=%s",
            (interview_id,),
        )
    ).fetchone()
    assert row is not None
    return RecordingRequest(**row)


@router.post("/{interview_id}/recordings", response_model=Recording, status_code=201)
async def start_recording(
    interview_id: uuid.UUID, body: RecordingInput, conn: Tx, caller: Caller
) -> Recording:
    """Open a recording for the chunks that follow."""
    interview = await panel_interview(conn, interview_id, caller.user_id)
    setting = await recording_setting(conn)
    if setting.mode == "off":
        raise HTTPException(403, "Your organization has turned recording off.")
    if body.kind == "interview" and setting.mode != "all":
        raise HTTPException(403, "Your organization allows memos only, not recording interviews.")
    content_type = body.content_type.strip().lower()
    if not MEDIA_TYPE.match(content_type):
        raise HTTPException(422, "Record as WebM, MP4 or Ogg audio or video.")
    if body.kind == "memo" and body.source == "call":
        raise HTTPException(422, "Recording the call records the candidate. Ask for consent first.")
    sound_type = body.sound_content_type.strip().lower() if body.sound_content_type else None
    if sound_type and not (MEDIA_TYPE.match(sound_type) and sound_type.startswith("audio/")):
        raise HTTPException(422, "Record the sound copy as WebM, MP4 or Ogg audio.")
    consent_id = None
    if body.kind == "interview":
        row = await (
            await conn.execute(
                "select consent_id, granted from interview_recording_consent(%s)", (interview_id,)
            )
        ).fetchone()
        if row is None or not row["granted"]:
            raise HTTPException(
                409, "The candidate has not agreed to this interview being recorded."
            )
        consent_id = row["consent_id"]
    ended = interview["ends_at"] or interview["starts_at"]
    expires = max(ended, dt.datetime.now(dt.UTC)) + dt.timedelta(days=setting.retention_days)
    created = await (
        await conn.execute(
            """insert into interview_recording
                  (org_id, interview_id, author_id, kind, source, content_type,
                   sound_content_type, consent_id, expires_at)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
            (caller.org_id, interview_id, caller.user_id, body.kind, body.source,
             content_type, sound_type, consent_id, expires),
        )
    ).fetchone()
    assert created is not None
    return Recording(**await _recording(conn, interview_id, created["id"]))


async def _store_part(
    interview_id: uuid.UUID,
    recording_id: uuid.UUID,
    seq: int,
    track: Literal["media", "sound"],
    request: Request,
    conn: Tx,
    caller: Caller,
) -> PartSaved:
    cfg = settings()
    if not 0 <= seq < 2000:
        raise HTTPException(422, "A recording has at most 2,000 chunks.")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > cfg.max_recording_chunk_bytes:
        raise HTTPException(413, "That chunk is too large.")
    data = bytearray()
    async for piece in request.stream():
        data.extend(piece)
        if len(data) > cfg.max_recording_chunk_bytes:
            raise HTTPException(413, "That chunk is too large.")
    if not data:
        raise HTTPException(422, "The chunk is empty.")

    await panel_interview(conn, interview_id, caller.user_id)
    recording = await _recording(conn, interview_id, recording_id)
    if recording["status"] != "recording":
        raise HTTPException(409, "This recording has already finished.")
    if recording["kind"] == "interview":
        consent = await _consent(conn, interview_id)
        if consent is None or not consent.granted:
            raise HTTPException(409, "The candidate has withdrawn consent to recording.")
    sizes = await (
        await conn.execute(
            "select coalesce(sum(size_bytes), 0) as total,"
            " coalesce(sum(size_bytes) filter (where seq = %s), 0) as replaced"
            " from interview_recording_part where recording_id=%s and track=%s",
            (seq, recording_id, track),
        )
    ).fetchone()
    assert sizes is not None
    total = sizes["total"] - sizes["replaced"] + len(data)
    if total > cfg.max_recording_bytes:
        raise HTTPException(413, "This recording has reached its size limit. Start another one.")
    content_type = recording["content_type"]
    if track == "sound":
        row = await (
            await conn.execute(
                "select sound_content_type from interview_recording where id=%s", (recording_id,)
            )
        ).fetchone()
        if not row or not row["sound_content_type"]:
            raise HTTPException(409, "This recording was not started with a sound copy.")
        content_type = row["sound_content_type"]

    key = f"recordings/{caller.org_id}/{recording_id}/{'s' if track == 'sound' else ''}{seq:04d}"
    await conn.execute(
        """insert into interview_recording_part
              (recording_id, org_id, track, seq, storage_key, size_bytes)
           values (%s,%s,%s,%s,%s,%s)
           on conflict (recording_id, track, seq) do update set size_bytes=excluded.size_bytes""",
        (recording_id, caller.org_id, track, seq, key, len(data)),
    )
    # The size shown, and capped, is the recording's own; the sound copy is extra.
    if track == "media":
        await conn.execute(
            "update interview_recording set size_bytes=%s where id=%s", (total, recording_id)
        )
    # Stored last: if this fails the rows roll back with it.
    await storage.get_storage().put(key, bytes(data), content_type.split(";")[0])
    return PartSaved(seq=seq, size_bytes=len(data))


@router.put("/{interview_id}/recordings/{recording_id}/parts/{seq}", response_model=PartSaved)
async def upload_part(
    interview_id: uuid.UUID,
    recording_id: uuid.UUID,
    seq: int,
    request: Request,
    conn: Tx,
    caller: Caller,
) -> PartSaved:
    """One chunk, the request body as it is. Sending a chunk again replaces it,
    so a retry after a lost response is harmless."""
    return await _store_part(interview_id, recording_id, seq, "media", request, conn, caller)


@router.put(
    "/{interview_id}/recordings/{recording_id}/sound-parts/{seq}", response_model=PartSaved
)
async def upload_sound_part(
    interview_id: uuid.UUID,
    recording_id: uuid.UUID,
    seq: int,
    request: Request,
    conn: Tx,
    caller: Caller,
) -> PartSaved:
    """One chunk of the sound-only copy recorded beside a video, for its transcript."""
    return await _store_part(interview_id, recording_id, seq, "sound", request, conn, caller)


@router.post("/{interview_id}/recordings/{recording_id}/finish", response_model=Recording)
async def finish_recording(
    interview_id: uuid.UUID, recording_id: uuid.UUID, body: FinishInput, conn: Tx, caller: Caller
) -> Recording:
    await panel_interview(conn, interview_id, caller.user_id)
    recording = await _recording(conn, interview_id, recording_id)
    if recording["status"] == "ready":
        return Recording(**recording)
    if recording["size_bytes"] == 0:
        await conn.execute("delete from interview_recording where id=%s", (recording_id,))
        raise HTTPException(422, "Nothing was recorded.")
    # A sound copy with a chunk missing would leave a gap in the transcript, so
    # only one the browser says is whole is used.
    await conn.execute(
        "update interview_recording set status='ready', finished_at=now(), duration_seconds=%s,"
        " sound_complete = %s and sound_content_type is not null and exists ("
        "   select 1 from interview_recording_part p where p.recording_id = interview_recording.id"
        "     and p.track = 'sound')"
        " where id=%s",
        (body.duration_seconds, body.sound_complete, recording_id),
    )
    return Recording(**await _recording(conn, interview_id, recording_id))


@router.post("/{interview_id}/recordings/{recording_id}/markers", response_model=Recording)
async def mark_moment(
    interview_id: uuid.UUID, recording_id: uuid.UUID, body: MarkerInput, conn: Tx, caller: Caller
) -> Recording:
    """A moment worth finding again, marked while recording."""
    await panel_interview(conn, interview_id, caller.user_id)
    await _recording(conn, interview_id, recording_id)
    await conn.execute(
        "insert into interview_recording_marker (org_id, recording_id, at_seconds)"
        " values (%s,%s,%s)",
        (caller.org_id, recording_id, body.at_seconds),
    )
    return Recording(**await _recording(conn, interview_id, recording_id))


@router.put("/{interview_id}/recordings/{recording_id}/sharing", response_model=Recording)
async def share_recording(
    interview_id: uuid.UUID, recording_id: uuid.UUID, body: SharingInput, conn: Tx, caller: Caller
) -> Recording:
    """Let the rest of the panel play a recording, or take that back."""
    await panel_interview(conn, interview_id, caller.user_id)
    await _recording(conn, interview_id, recording_id)
    if body.shared and not (await recording_setting(conn)).panel_sharing:
        raise HTTPException(403, "Your organization does not allow sharing recordings.")
    await conn.execute(
        "update interview_recording set shared_with_panel=%s where id=%s",
        (body.shared, recording_id),
    )
    return Recording(**await _recording(conn, interview_id, recording_id))


@router.post("/{interview_id}/recordings/{recording_id}/transcript", response_model=Recording)
async def request_transcript(
    interview_id: uuid.UUID, recording_id: uuid.UUID, conn: Tx, caller: Caller
) -> Recording:
    """Ask for a transcript of a recording made before transcripts were on, or
    again after one failed. The worker makes it shortly."""
    await panel_interview(conn, interview_id, caller.user_id)
    await _recording(conn, interview_id, recording_id)
    problem = await transcription.organization_problem(conn)
    if problem:
        raise HTTPException(409, problem)
    try:
        await conn.execute("select request_recording_transcript(%s)", (recording_id,))
    except psycopg.Error as exc:
        if isinstance(exc, psycopg.errors.NoDataFound):
            raise HTTPException(409, "Finish the recording first.") from None
        raise _refused(exc) from None
    return Recording(**await _recording(conn, interview_id, recording_id))


@router.get("/{interview_id}/recordings/{recording_id}/transcript", response_model=Transcript)
async def read_transcript(
    interview_id: uuid.UUID, recording_id: uuid.UUID, conn: Tx, caller: Caller
) -> Transcript:
    """The timed lines, for whoever may play the recording."""
    await _recording(conn, interview_id, recording_id, own=False)
    row = await (
        await conn.execute(
            "select status, error, language, jsonb_array_length(segments) as lines,"
            " finished_at, segments from interview_recording_transcript where recording_id=%s",
            (recording_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "This recording has no transcript.")
    return Transcript(**row)


@router.delete("/{interview_id}/recordings/{recording_id}", status_code=204)
async def delete_recording(
    interview_id: uuid.UUID, recording_id: uuid.UUID, conn: Tx, caller: Caller
) -> Response:
    """Only the author's own. The stored chunks go once the worker next runs."""
    await _recording(conn, interview_id, recording_id)
    await conn.execute("delete from interview_recording where id=%s", (recording_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _byte_range(header: str | None, total: int) -> tuple[int, int] | None:
    """The first range of a Range header, inclusive, or None for the whole file."""
    if not header:
        return None
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or match.group(1) == match.group(2) == "":
        return None
    first, last = match.groups()
    if first == "":
        start, end = max(0, total - int(last)), total - 1
    else:
        start = int(first)
        end = min(int(last), total - 1) if last else total - 1
    if start >= total or start > end:
        raise HTTPException(416, "That range is outside the recording.",
                            headers={"Content-Range": f"bytes */{total}"})
    return start, end


@router.get("/{interview_id}/recordings/{recording_id}/media")
async def play_recording(
    interview_id: uuid.UUID, recording_id: uuid.UUID, request: Request, conn: Tx, caller: Caller
) -> Response:
    """The recording as one file, with byte ranges so a player can seek."""
    recording = await _recording(conn, interview_id, recording_id, own=False)
    parts = await (
        await conn.execute(
            "select storage_key, size_bytes from interview_recording_part"
            " where recording_id=%s and track='media' order by seq",
            (recording_id,),
        )
    ).fetchall()
    total = sum(part["size_bytes"] for part in parts)
    if total == 0:
        raise HTTPException(404, "Nothing was recorded.")
    wanted = _byte_range(request.headers.get("range"), total)
    start, end = wanted or (0, total - 1)
    keys = [(part["storage_key"], part["size_bytes"]) for part in parts]

    async def body() -> AsyncIterator[bytes]:
        store = storage.get_storage()
        offset = 0
        for key, size in keys:
            if offset + size > start and offset <= end:
                data = await store.get(key)
                yield data[max(0, start - offset): end - offset + 1]
            offset += size
            if offset > end:
                break

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
    }
    if wanted:
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return StreamingResponse(
        body(),
        status_code=206 if wanted else 200,
        media_type=recording["content_type"].split(";")[0],
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


async def _setting_view(conn: Tx) -> RecordingSettingView:
    setting = await recording_setting(conn)
    return RecordingSettingView(
        **setting.model_dump(),
        transcription_problem=await transcription.organization_problem(conn),
    )


@settings_router.get("", response_model=RecordingSettingView)
async def get_setting(conn: Tx, caller: Caller) -> RecordingSettingView:
    return await _setting_view(conn)


@settings_router.put("", response_model=RecordingSettingView)
async def change_setting(
    body: RecordingSettingInput, conn: Tx, caller: Caller, admin: Admin
) -> RecordingSettingView:
    """A shorter retention period shortens recordings already made; turning
    sharing off takes back every share. Turning recording off stops new
    recordings and leaves those made to expire as planned. Transcripts turn
    on only once they can be made; they apply to recordings finished after."""
    current = await recording_setting(conn)
    if body.transcripts is None:
        body.transcripts = current.transcripts
    if body.transcripts and not current.transcripts:
        problem = await transcription.organization_problem(conn)
        if problem:
            raise HTTPException(409, problem)
    await conn.execute(
        """insert into interview_recording_setting
              (org_id, mode, retention_days, panel_sharing, ask_in_invites, transcripts,
               updated_by)
           values (%s,%s,%s,%s,%s,%s,%s)
           on conflict (org_id) do update set
             mode=excluded.mode, retention_days=excluded.retention_days,
             panel_sharing=excluded.panel_sharing, ask_in_invites=excluded.ask_in_invites,
             transcripts=excluded.transcripts,
             updated_by=excluded.updated_by, updated_at=now()""",
        (caller.org_id, body.mode, body.retention_days, body.panel_sharing,
         body.ask_in_invites, body.transcripts, caller.user_id),
    )
    await conn.execute("select apply_recording_setting()")
    return await _setting_view(conn)


async def _transcription_setup(conn: Tx) -> TranscriptionSetup:
    service, has_key = await transcription.chosen_service(conn)
    view = None
    if service:
        tested = None
        if service.source == "organization":
            tested = await (
                await conn.execute(
                    "select last_test_at, last_test_ok, last_test_error from transcription_setting"
                    " where org_id = current_org_id()"
                )
            ).fetchone()
        view = TranscriptionServiceView(
            source=service.source,
            provider=service.provider,
            url=service.url,
            model=service.model,
            has_api_key=has_key,
            needs_api_key=service.needs_key,
            **(tested or {}),
        )
    entry = await transcription.register_entry(conn, service.model) if service else None
    return TranscriptionSetup(
        locked=transcription.forbidden(),
        service=view,
        approval=TranscriptionRegisterEntry(**entry) if entry else None,
        on=(await recording_setting(conn)).transcripts,
        problem=await transcription.organization_problem(conn),
        ffmpeg=transcription.ffmpeg_found(),
        max_bytes=settings().transcription_max_bytes,
    )


def _organization_service_only() -> None:
    reason = transcription.forbidden()
    if reason:
        raise HTTPException(409, reason)
    if transcription.server_service():
        raise HTTPException(
            409,
            "Whoever runs this server chose the speech-to-text service (TRANSCRIPTION_URL), "
            "so it is changed there.",
        )


@settings_router.get("/transcription", response_model=TranscriptionSetup)
async def get_transcription(conn: Tx, caller: Caller, admin: Admin) -> TranscriptionSetup:
    """Every step transcripts need, and how far this organization has got."""
    return await _transcription_setup(conn)


@settings_router.put("/transcription", response_model=TranscriptionSetup)
async def save_transcription_service(
    body: TranscriptionServiceInput, conn: Tx, caller: Caller, admin: Admin
) -> TranscriptionSetup:
    """Choose the speech-to-text service. A saved key only ever goes to the
    service it was entered for: changing the service or its address drops it."""
    _organization_service_only()
    url = None
    if body.provider == "custom":
        url = (body.url or "").strip().rstrip("/")
        if not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise HTTPException(422, "Enter the service's address, starting http:// or https://.")
    current = await (
        await conn.execute(
            "select provider, url from transcription_setting where org_id = current_org_id()"
        )
    ).fetchone()
    moved = current is not None and (current["provider"], current["url"]) != (body.provider, url)
    key = body.api_key.strip() if body.api_key is not None else None
    try:
        sealed = transcription.seal_key(key) if key else None
    except KeysUnusable as exc:
        raise HTTPException(409, str(exc)) from None
    if current is None:
        await conn.execute(
            "insert into transcription_setting (org_id, provider, url, model, api_key_sealed,"
            " updated_by) values (current_org_id(), %s, %s, %s, %s, current_user_id())",
            (body.provider, url, body.model, sealed),
        )
    else:
        # The saved key cannot be read back, not even to copy it, so keeping it
        # means leaving the column alone.
        keep = key is None and not moved
        await conn.execute(
            "update transcription_setting set provider = %s, url = %s, model = %s,"
            + ("" if keep else " api_key_sealed = %s,")
            + " last_test_at = null, last_test_ok = null, last_test_error = null,"
            " updated_by = current_user_id(), updated_at = now()"
            " where org_id = current_org_id()",
            (body.provider, url, body.model) if keep else (body.provider, url, body.model, sealed),
        )
    return await _transcription_setup(conn)


@settings_router.post("/transcription/test", response_model=TranscriptionTest)
async def test_transcription_service(conn: Tx, caller: Caller, admin: Admin) -> TranscriptionTest:
    """Send the service a second of silence and see that a transcript comes back.
    No recording, and nothing about anyone, is sent."""
    reason = transcription.forbidden()
    if reason:
        raise HTTPException(409, reason)
    service = await transcription.usable_service(conn, caller.org_id)
    if service is None:
        raise HTTPException(409, "Choose a speech-to-text service first.")
    problem = await transcription.test_service(service)
    if service.source == "organization":
        await conn.execute(
            "update transcription_setting set last_test_at = now(), last_test_ok = %s,"
            " last_test_error = %s where org_id = current_org_id()",
            (problem is None, problem[:500] if problem else None),
        )
    return TranscriptionTest(ok=problem is None, problem=problem,
                             setup=await _transcription_setup(conn))


@settings_router.post("/transcription/approve", response_model=TranscriptionSetup)
async def approve_transcription_service(
    conn: Tx, caller: Caller, admin: Admin
) -> TranscriptionSetup:
    """Register the service in the AI register and approve it, in the signed-in
    administrator's name: the same as doing both under Settings → AI register."""
    reason = transcription.forbidden()
    if reason:
        raise HTTPException(409, reason)
    service, _ = await transcription.chosen_service(conn)
    if service is None:
        raise HTTPException(409, "Choose a speech-to-text service first.")
    entry = await transcription.register_entry(conn, service.model)
    if entry and entry["status"] == "retired":
        raise HTTPException(
            409,
            f"The AI register entry for {service.model} was retired, which is permanent. "
            "Choose another model to register.",
        )
    if entry is None:
        openai = service.provider == "openai"
        await conn.execute(
            "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
            " documentation_url, is_active)"
            " values (%s,%s,%s,%s,%s,'transcription','limited',%s,true)",
            (
                caller.org_id,
                transcription.REGISTER_KEY,
                "Interview transcripts",
                "OpenAI" if openai else service.host,
                service.model,
                "https://platform.openai.com/docs/guides/speech-to-text" if openai else None,
            ),
        )
    elif entry["status"] != "active":
        await conn.execute("update ai_model set is_active = true where id = %s", (entry["id"],))
    return await _transcription_setup(conn)


@settings_router.put("/transcription/switch", response_model=TranscriptionSetup)
async def switch_transcription(
    body: TranscriptionSwitch, conn: Tx, caller: Caller, admin: Admin
) -> TranscriptionSetup:
    """Turn transcripts on, once every step before is done, or off."""
    if body.on:
        problem = await transcription.organization_problem(conn)
        if problem:
            raise HTTPException(409, problem)
    await conn.execute(
        """insert into interview_recording_setting (org_id, transcripts, updated_by)
           values (%s,%s,%s)
           on conflict (org_id) do update set
             transcripts = excluded.transcripts, updated_by = excluded.updated_by,
             updated_at = now()""",
        (caller.org_id, body.on, caller.user_id),
    )
    return await _transcription_setup(conn)
