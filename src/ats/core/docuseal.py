"""Offer letters signed through DocuSeal (migration 0123).

DocuSeal is open source and runs as a cloud service (api.docuseal.com,
api.docuseal.eu) or on the employer's own server (https://their-host/api).
openATS sends the letter as a PDF with signature and date text tags for the
candidate, and sends the candidate to the signing page DocuSeal returns.

Nothing DocuSeal pushes is trusted: the worker asks DocuSeal with the
organization's own key how each pending submission stands, and once it is
completed signs the letter through sign_offer_letter with DocuSeal's signed
PDF as the signed copy.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

from ats.config import settings
from ats.core import installation_keys, offer_letters, outbound, sealing, storage
from ats.db import unscoped_tx

log = logging.getLogger("ats.docuseal")

TIMEOUT_SECONDS = 30
ROLE = "Candidate"
# DocuSeal's text tags: it turns them into fields for the role and removes the text.
SIGNING_TAGS = (
    "Signed for and on behalf of the candidate:\n\n"
    "{{Signature;role=Candidate;type=signature}}\n\n"
    "Date: {{Date;role=Candidate;type=date}}"
)


class DocusealError(Exception):
    pass


def _keys() -> str:
    return installation_keys.keys(settings().esign_secret_keys, "esign")


def seal(secret: str) -> str:
    return sealing.seal(secret, _keys(), "ESIGN_SECRET_KEYS")


def unseal(sealed: str) -> str:
    return sealing.unseal(sealed, _keys(), "ESIGN_SECRET_KEYS")


def _headers(key: str) -> dict[str, str]:
    return {"X-Auth-Token": key, "Accept": "application/json"}


def _explain(response: httpx.Response, doing: str) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    reason = (body.get("error") if isinstance(body, dict) else None) or response.text[:150]
    if response.status_code in (401, 403):
        return "DocuSeal refused the API key. Check it under Integrations → E-signature."
    return f"DocuSeal could not {doing} ({response.status_code}): {reason}"


async def check_key(base_url: str, key: str) -> None:
    async with outbound.client(timeout=TIMEOUT_SECONDS) as client:
        response = await client.get(
            f"{base_url.rstrip('/')}/templates", params={"limit": 1}, headers=_headers(key)
        )
    if response.status_code != 200:
        raise DocusealError(_explain(response, "check the API key"))


def letter_for_signing(*, organization: str, job_title: str, body: str, letter_id: str) -> bytes:
    """The letter as sent, with DocuSeal's signing tags after its last paragraph."""
    return offer_letters.letter_pdf(
        organization=organization,
        job_title=job_title,
        body=f"{body.rstrip()}\n\n{SIGNING_TAGS}",
        letter_id=letter_id,
    )


async def create_submission(
    base_url: str, key: str, pdf: bytes, *, name: str, email: str, signer_name: str | None
) -> tuple[int, str]:
    """A submission for one candidate. Returns its id and the candidate's signing page."""
    payload = {
        "name": name[:200],
        "send_email": False,
        "documents": [{"name": "Offer letter", "file": base64.b64encode(pdf).decode()}],
        "submitters": [
            {"role": ROLE, "email": email, **({"name": signer_name} if signer_name else {})}
        ],
    }
    async with outbound.client(timeout=TIMEOUT_SECONDS) as client:
        response = await client.post(
            f"{base_url.rstrip('/')}/submissions/pdf", json=payload, headers=_headers(key)
        )
    if response.status_code not in (200, 201):
        raise DocusealError(_explain(response, "prepare the letter for signing"))
    body = response.json()
    # Answered as the submission, or (in some versions) as the list of its submitters.
    submitters = body if isinstance(body, list) else body.get("submitters") or []
    if not submitters:
        raise DocusealError("DocuSeal did not return a signing page for the candidate.")
    first = submitters[0]
    submission_id = body.get("id") if isinstance(body, dict) else first.get("submission_id")
    url = first.get("embed_src") or (
        f"{base_url.rstrip('/').removesuffix('/api')}/s/{first['slug']}"
        if first.get("slug")
        else None
    )
    if submission_id is None or not url:
        raise DocusealError("DocuSeal's answer had no submission or signing page.")
    return int(submission_id), str(url)


async def _status(client: httpx.AsyncClient, base: str, key: str, submission: int) -> str:
    response = await client.get(f"{base}/submissions/{submission}", headers=_headers(key))
    if response.status_code == 404:
        return "archived"
    if response.status_code != 200:
        raise DocusealError(_explain(response, "say how the signing stands"))
    body = response.json()
    status = str(body.get("status") or "")
    submitters = body.get("submitters") or []
    if any(s.get("status") == "declined" or s.get("declined_at") for s in submitters):
        return "declined"
    if status == "completed" or (submitters and all(s.get("completed_at") for s in submitters)):
        return "completed"
    return status or "pending"


async def _signed_pdf(client: httpx.AsyncClient, base: str, key: str, submission: int) -> bytes:
    response = await client.get(
        f"{base}/submissions/{submission}/documents",
        params={"merge": "true"},
        headers=_headers(key),
    )
    if response.status_code != 200:
        raise DocusealError(_explain(response, "hand over the signed letter"))
    body = response.json()
    documents = body.get("documents") if isinstance(body, dict) else body
    if not documents or not documents[0].get("url"):
        raise DocusealError("DocuSeal had no signed document to hand over.")
    download = await client.get(str(documents[0]["url"]), follow_redirects=True)
    if download.status_code != 200 or not download.content.startswith(b"%PDF"):
        raise DocusealError("The signed letter from DocuSeal could not be downloaded.")
    return download.content


async def _record_signature(row: dict[str, Any], pdf: bytes) -> None:
    digest = storage.checksum(pdf)
    key = storage.content_key(str(row["org_id"]), digest, "offer-letter-signed.pdf")
    await storage.get_storage().put(key, pdf, "application/pdf")
    async with unscoped_tx() as conn:
        signed = await (
            await conn.execute(
                "select * from sign_offer_letter(%s, %s, %s, %s, %s)",
                (
                    row["token_hash"],
                    row["candidate_name"] or "The candidate",
                    row["document_sha256"],
                    None,
                    f"DocuSeal submission {row['submission_id']}",
                ),
            )
        ).fetchone()
        assert signed is not None
        await conn.execute(
            "select attach_signed_offer_letter(%s, %s, %s, %s)",
            (row["letter_id"], signed["signed_at"], key, digest),
        )
        await conn.execute("select finish_offer_esign(%s, 'completed', null)", (row["letter_id"],))


async def sync_offer_signatures(limit: int = 20) -> int:
    """Look at pending DocuSeal submissions. Returns how many letters were signed."""
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_offer_esign(%s)", (limit,))
        ).fetchall()
    if not rows:
        return 0
    signed = 0
    async with outbound.client(timeout=TIMEOUT_SECONDS) as client:
        for raw in rows:
            row = dict(raw)
            outcome, error = None, None
            try:
                if row["letter_status"] != "sent":
                    outcome, error = "failed", "The letter was answered or withdrawn in openATS."
                elif not row["api_key_sealed"]:
                    outcome, error = "failed", "DocuSeal is no longer set up for this organization."
                else:
                    base, key = row["base_url"].rstrip("/"), unseal(row["api_key_sealed"])
                    status = await _status(client, base, key, row["submission_id"])
                    if status == "completed":
                        await _record_signature(
                            row, await _signed_pdf(client, base, key, row["submission_id"])
                        )
                        signed += 1
                        continue
                    if status == "declined":
                        outcome = "declined"
                    elif status in ("expired", "archived"):
                        outcome, error = "failed", f"The DocuSeal submission was {status}."
            except DocusealError as exc:
                log.info("DocuSeal check for letter %s: %s", row["letter_id"], exc)
                error = str(exc)
            except httpx.TransportError as exc:
                log.info("DocuSeal unreachable for letter %s: %s", row["letter_id"], exc)
                continue
            except Exception as exc:  # noqa: BLE001 - one letter must not stop the rest
                log.warning("DocuSeal check for letter %s failed: %s", row["letter_id"], exc)
                continue
            if outcome:
                async with unscoped_tx() as conn:
                    await conn.execute(
                        "select finish_offer_esign(%s, %s, %s)", (row["letter_id"], outcome, error)
                    )
    return signed
