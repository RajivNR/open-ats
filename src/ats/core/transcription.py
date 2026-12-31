"""Written transcripts of interview recordings, made by a speech-to-text service.

An administrator chooses the service under Settings, Interview recording:
OpenAI, or anything that answers the same /audio/transcriptions request, a
Whisper server on their own machine say, for a team that would rather
recordings did not leave it. The API key is sealed before it is stored and
never shown again. Whoever runs the server may instead name one service for
every organization (TRANSCRIPTION_URL), or forbid transcripts altogether
(INTERVIEW_TRANSCRIPTS=false). The worker sends each finished recording to the
organization's service, and what comes back is kept as timed lines, so a line
can be played from where it was said.

With ffmpeg on the server, only the sound is sent, as small mono Opus files
of at most twenty minutes each, so video and long interviews fit under the
service's size limit. Without it the recording goes as it was made, which
works for anything under that limit.

Like every model here, the service runs only once an administrator has
approved it in the AI register (key `interview-transcriber`, the model name as
its version; the settings screen does this in one step), and every call is
logged as a model run. The run keeps what was
sent and how it went; the words themselves stay with the recording and are
deleted with it (migration 0091).
"""

from __future__ import annotations

import asyncio
import io
import logging
import shutil
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from psycopg.types.json import Jsonb

from ats.config import settings
from ats.core import installation_keys, outbound, sealing, storage
from ats.db import Conn, unscoped_tx

log = logging.getLogger("ats.transcription")

REGISTER_KEY = "interview-transcriber"
# Bumped when how audio is prepared or the reply is read changes.
TRANSCRIBER_VERSION = "1.0.0"
PIECE_SECONDS = 20 * 60
ATTEMPTS = 3
# An hour of speech is about 60,000 characters; this leaves room for several.
MAX_CHARACTERS = 500_000
EXTENSIONS = {"webm": "webm", "mp4": "mp4", "ogg": "ogg"}


OPENAI_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "whisper-1"
SETTINGS_PATH = "Settings → Interview recording"


@dataclass
class Service:
    """Where to send recordings: the organization's choice, or the server's."""

    url: str
    model: str
    api_key: str | None
    source: Literal["server", "organization"]
    provider: Literal["openai", "custom"]

    @property
    def host(self) -> str:
        return urlparse(self.url).netloc or self.url

    @property
    def needs_key(self) -> bool:
        return self.host == "api.openai.com"


def transcription_keys() -> str:
    return installation_keys.keys(settings().transcription_secret_keys, "transcription")


def seal_key(key: str) -> str:
    return sealing.seal(key, transcription_keys(), "TRANSCRIPTION_SECRET_KEYS")


def open_key(sealed: str) -> str:
    return sealing.unseal(sealed, transcription_keys(), "TRANSCRIPTION_SECRET_KEYS")


def forbidden() -> str | None:
    """Why this server allows no transcripts at all, when it does not."""
    if settings().interview_transcripts is False:
        return (
            "Whoever runs this server has switched transcripts off "
            "(INTERVIEW_TRANSCRIPTS=false), so they are turned on there."
        )
    return None


def server_service() -> Service | None:
    """The one service the server names for every organization, if it names one."""
    cfg = settings()
    if not cfg.transcription_url.strip():
        return None
    url = cfg.transcription_url.strip().rstrip("/")
    return Service(
        url=url,
        model=cfg.transcription_model.strip() or DEFAULT_MODEL,
        api_key=cfg.transcription_api_key or None,
        source="server",
        provider="openai" if urlparse(url).netloc == "api.openai.com" else "custom",
    )


def _service(row: dict[str, Any], api_key: str | None) -> Service:
    return Service(
        url=(row["url"] or OPENAI_URL).rstrip("/"),
        model=row["model"],
        api_key=api_key,
        source="organization",
        provider=row["provider"],
    )


async def chosen_service(conn: Conn) -> tuple[Service | None, bool]:
    """The service in use, without its key, and whether a key is saved for it.

    Readable by any member, so every screen can say whether transcripts work.
    """
    server = server_service()
    if server:
        return server, bool(server.api_key)
    row = await (
        await conn.execute(
            "select provider, url, model, has_api_key from transcription_setting"
            " where org_id = current_org_id()"
        )
    ).fetchone()
    if not row:
        return None, False
    return _service(row, None), bool(row["has_api_key"])


async def usable_service(conn: Conn, org_id: Any) -> Service | None:
    """The service with its key opened: for the worker, or an administrator."""
    server = server_service()
    if server:
        return server
    row = await (
        await conn.execute("select * from transcription_service(%s)", (org_id,))
    ).fetchone()
    if not row:
        return None
    return _service(row, open_key(row["api_key_sealed"]) if row["api_key_sealed"] else None)


async def register_entry(conn: Conn, model: str) -> dict[str, Any] | None:
    """This organization's AI register entry for the service's model, if any."""
    return await (
        await conn.execute(
            "select m.id, m.version, m.approved_at, u.full_name as approved_by_name,"
            " case when m.retired_at is not null then 'retired' when m.is_active then 'active'"
            "      when m.approved_at is not null then 'suspended' else 'draft' end as status"
            " from ai_model m left join app_user u on u.id = m.approved_by"
            " where m.key=%s and m.version=%s and m.purpose='transcription'",
            (REGISTER_KEY, model),
        )
    ).fetchone()


async def organization_problem(conn: Conn) -> str | None:
    """The first thing still missing before this organization's transcripts can be
    made, in words an administrator can act on; None once nothing is."""
    reason = forbidden()
    if reason:
        return reason
    service, has_key = await chosen_service(conn)
    if service is None:
        return f"Choose a speech-to-text service under {SETTINGS_PATH}."
    if service.needs_key and not has_key:
        return f"Add the OpenAI API key under {SETTINGS_PATH}."
    entry = await register_entry(conn, service.model)
    if not entry or entry["status"] != "active":
        return (
            f"Approve the speech-to-text service ({service.model}) in the AI register, from "
            f"{SETTINGS_PATH}."
        )
    return None


def http_client() -> httpx.AsyncClient:
    # A long recording takes the service a while; a stalled connection should not.
    # The service's address is an administrator's; keep it off the internal network.
    return outbound.client(timeout=httpx.Timeout(900, connect=15))


class TranscriptionFailed(Exception):
    def __init__(self, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.retry = retry


@dataclass
class Outcome:
    ok: bool = False
    retry: bool = False
    error: str | None = None
    language: str | None = None
    segments: list[dict[str, Any]] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0


def _ffmpeg() -> str | None:
    return shutil.which(settings().ffmpeg_path)


def ffmpeg_found() -> bool:
    return _ffmpeg() is not None


def _split(ffmpeg: str, source: Path, folder: Path) -> list[Path]:
    """The sound alone, as mono Opus pieces of PIECE_SECONDS each."""
    done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
        [
            ffmpeg, "-nostdin", "-v", "error", "-i", str(source),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k",
            "-f", "segment", "-segment_time", str(PIECE_SECONDS), "-segment_format", "ogg",
            "-reset_timestamps", "1", str(folder / "piece%03d.ogg"),
        ],
        capture_output=True,
        timeout=1800,
        check=False,
    )
    if done.returncode != 0:
        detail = done.stderr.decode(errors="replace").strip().splitlines()
        raise TranscriptionFailed(
            "ffmpeg could not read this recording"
            + (f": {detail[-1][:300]}" if detail else "."),
            retry=False,
        )
    return sorted(folder.glob("piece*.ogg"))


async def prepare_audio(source: Path, content_type: str, folder: Path) -> list[tuple[Path, float]]:
    """What to send, each piece with the time in the recording it starts at."""
    limit = settings().transcription_max_bytes
    ffmpeg = _ffmpeg()
    if ffmpeg:
        pieces = await asyncio.to_thread(_split, ffmpeg, source, folder)
        if not pieces:
            raise TranscriptionFailed("This recording has no sound to transcribe.", retry=False)
        for piece in pieces:
            if piece.stat().st_size > limit:
                raise TranscriptionFailed(
                    "Part of this recording is still larger than the speech-to-text service "
                    "accepts. Raise TRANSCRIPTION_MAX_BYTES if the service takes more.",
                    retry=False,
                )
        return [(piece, index * PIECE_SECONDS) for index, piece in enumerate(pieces)]
    if source.stat().st_size > limit:
        kind = "video" if content_type.startswith("video/") else "recording"
        raise TranscriptionFailed(
            f"This {kind} is larger than the speech-to-text service accepts in one go. Install "
            "ffmpeg on the server, or set FFMPEG_PATH, so openATS sends only the sound, in parts.",
            retry=False,
        )
    return [(source, 0.0)]


def _where(service: Service) -> str:
    return "the server's settings" if service.source == "server" else SETTINGS_PATH


def _refusal(response: httpx.Response, service: Service) -> TranscriptionFailed:
    status = response.status_code
    if status in (401, 403):
        return TranscriptionFailed(
            f"The speech-to-text service refused the API key. Check it under {_where(service)}.",
            retry=False,
        )
    if status == 404:
        return TranscriptionFailed(
            f"The speech-to-text service at {service.host} has no model {service.model}, or "
            f"its address is wrong. Check both under {_where(service)}.",
            retry=False,
        )
    if status == 413:
        return TranscriptionFailed(
            "The speech-to-text service said this recording is too large. Lower "
            "TRANSCRIPTION_MAX_BYTES to the size it accepts, and install ffmpeg.",
            retry=False,
        )
    if status == 429:
        return TranscriptionFailed(
            "The speech-to-text service is limiting how much it takes. openATS tries again later.",
            retry=True,
        )
    if status >= 500:
        return TranscriptionFailed(
            "The speech-to-text service had a problem answering. openATS tries again later.",
            retry=True,
        )
    detail = response.text.strip().replace("\n", " ")[:300]
    return TranscriptionFailed(
        f"The speech-to-text service refused the recording ({status}): {detail}", retry=False
    )


async def _send(
    client: httpx.AsyncClient, service: Service, name: str, content: bytes
) -> dict[str, Any]:
    url = service.url + "/audio/transcriptions"
    headers = {"Authorization": f"Bearer {service.api_key}"} if service.api_key else {}
    # Timed lines when the model gives them; some give only the text.
    for form in (
        {"model": service.model, "response_format": "verbose_json",
         "timestamp_granularities[]": "segment"},
        {"model": service.model, "response_format": "json"},
    ):
        try:
            response = await client.post(
                url, data=form, files={"file": (name, content)}, headers=headers
            )
        except httpx.TransportError:
            raise TranscriptionFailed(
                f"Could not reach the speech-to-text service at {service.host}. "
                "openATS tries again later.",
                retry=True,
            ) from None
        if response.status_code == 400 and "response_format" in response.text:
            continue
        if response.status_code != 200:
            raise _refusal(response, service)
        try:
            payload = response.json()
        except ValueError:
            raise TranscriptionFailed(
                "The speech-to-text service answered with something other than a transcript.",
                retry=False,
            ) from None
        if not isinstance(payload, dict) or not isinstance(payload.get("text", ""), str):
            raise TranscriptionFailed(
                "The speech-to-text service answered with something other than a transcript.",
                retry=False,
            )
        return payload
    raise TranscriptionFailed(
        "The speech-to-text service accepted no response format openATS can read.", retry=False
    )


def _lines(payload: dict[str, Any], offset: float, length: float | None) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    segments = payload.get("segments")
    if isinstance(segments, list) and segments:
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            try:
                start = float(segment.get("start") or 0)
                end = float(segment.get("end") or start)
            except (TypeError, ValueError):
                continue
            lines.append({"start": round(offset + start, 2), "end": round(offset + end, 2),
                          "text": text})
        return lines
    text = str(payload.get("text") or "").strip()
    if text:
        end = offset + float(payload.get("duration") or length or 0)
        lines.append({"start": round(offset, 2), "end": round(end, 2), "text": text})
    return lines


async def transcribe(
    client: httpx.AsyncClient, service: Service, claimed: dict[str, Any], recording_id: Any
) -> Outcome:
    """One recording, start to finish. A failure is an outcome, not an exception."""
    started = time.monotonic()
    outcome = Outcome(snapshot={
        "recording_id": str(recording_id),
        "kind": claimed["kind"],
        "content_type": claimed["content_type"],
        "duration_seconds": claimed["duration_seconds"],
        "service": service.host,
        "service_source": service.source,
        # The small sound-only copy the browser recorded beside a video, or the recording.
        "sound_copy": bool(claimed.get("sound_copy")),
        "model": service.model,
        "transcriber_version": TRANSCRIBER_VERSION,
    })
    try:
        with tempfile.TemporaryDirectory(prefix="ats-transcript-") as tmp:
            folder = Path(tmp)
            subtype = claimed["content_type"].split(";")[0].split("/")[-1]
            source = folder / f"recording.{EXTENSIONS.get(subtype, 'webm')}"
            store = storage.get_storage()
            with source.open("wb") as out:
                for key in claimed["storage_keys"]:
                    out.write(await store.get(key))
            outcome.snapshot["bytes"] = source.stat().st_size
            pieces = await prepare_audio(source, claimed["content_type"], folder)
            outcome.snapshot["pieces"] = len(pieces)
            outcome.snapshot["bytes_sent"] = sum(piece.stat().st_size for piece, _ in pieces)
            outcome.snapshot["sound_only"] = pieces[0][0] != source
            characters = 0
            for index, (piece, offset) in enumerate(pieces):
                payload = await _send(client, service, piece.name, piece.read_bytes())
                if outcome.language is None and isinstance(payload.get("language"), str):
                    outcome.language = payload["language"][:40]
                length = PIECE_SECONDS if index < len(pieces) - 1 else None
                for line in _lines(payload, offset, length):
                    characters += len(line["text"])
                    if characters > MAX_CHARACTERS:
                        break
                    outcome.segments.append(line)
        outcome.ok = True
    except TranscriptionFailed as exc:
        outcome.error, outcome.retry = str(exc), exc.retry
    except Exception as exc:  # noqa: BLE001 - a failed call is data, not a crash
        log.exception("Transcribing recording %s failed.", recording_id)
        outcome.error, outcome.retry = f"{type(exc).__name__}: {exc}"[:1000], True
    outcome.latency_ms = int((time.monotonic() - started) * 1000)
    return outcome


def silence(seconds: float = 1.0, rate: int = 16000) -> bytes:
    """A WAV file of silence: something to send that is about nobody."""
    data = b"\x00\x00" * int(seconds * rate)
    out = io.BytesIO()
    out.write(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt ")
    out.write(struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16))
    out.write(b"data" + struct.pack("<I", len(data)) + data)
    return out.getvalue()


async def test_service(service: Service) -> str | None:
    """Send a second of silence. None when the service answered with a transcript,
    else why not. No recording, and nothing about anyone, is sent."""
    if service.needs_key and not service.api_key:
        return "Add the OpenAI API key first."
    try:
        async with http_client() as client:
            await _send(client, service, "silence.wav", silence())
    except TranscriptionFailed as exc:
        return str(exc)
    return None


async def transcribe_recordings(limit: int = 1) -> int:
    """Transcripts due, a few a pass so the rest of the worker's pass is not held up.

    Returns how many were finished. An organization with no usable service
    keeps its transcripts waiting; its settings say what is missing.
    """
    if forbidden():
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select recording_id, org_id from transcripts_due(%s)", (limit,))
        ).fetchall()
    finished = 0
    services: dict[Any, Service | None] = {}
    async with http_client() as client:
        for row in due:
            recording_id, org_id = row["recording_id"], row["org_id"]
            if org_id not in services:
                try:
                    async with unscoped_tx() as conn:
                        services[org_id] = await usable_service(conn, org_id)
                except (sealing.CannotOpen, sealing.KeysUnusable):
                    log.warning("Organization %s's transcription key cannot be opened.", org_id)
                    services[org_id] = None
            service = services[org_id]
            if service is None or (service.needs_key and not service.api_key):
                continue
            async with unscoped_tx() as conn:
                claimed = await (
                    await conn.execute(
                        "select * from claim_recording_transcript(%s,%s,%s)",
                        (recording_id, REGISTER_KEY, service.model),
                    )
                ).fetchone()
            if not claimed:
                continue
            outcome = await transcribe(client, service, claimed, recording_id)
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_recording_transcript(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        recording_id,
                        claimed["ai_model_id"],
                        outcome.ok,
                        outcome.retry,
                        outcome.language,
                        Jsonb(outcome.segments),
                        outcome.error,
                        Jsonb(outcome.snapshot),
                        # Counts, never the words: the log outlives the recording.
                        Jsonb({
                            "language": outcome.language,
                            "lines": len(outcome.segments),
                            "characters": sum(len(line["text"]) for line in outcome.segments),
                            "error": outcome.error,
                        }),
                        outcome.latency_ms,
                    ),
                )
            if outcome.ok:
                finished += 1
            else:
                log.warning("Transcript of recording %s failed: %s", recording_id, outcome.error)
    return finished
