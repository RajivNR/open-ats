"""Offer letters: filling a template, and the PDFs a candidate reads and signs.

A template is plain text with {{placeholders}}. Filling it is strict: an unknown
placeholder is an error when the template is saved, not a blank in a letter a
candidate receives.

The PDF sent for signature is frozen when the letter is sent and identified by
its SHA-256. The signed copy is the same letter followed by a signature
certificate naming that hash, so either file can be checked against the other.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF

from ats.config import settings

PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

PLACEHOLDERS: dict[str, str] = {
    "candidate_first_name": "The candidate's first name",
    "candidate_full_name": "The candidate's full name",
    "job_title": "The job title",
    "organization_name": "Your organization's name",
    "base_salary": "Base salary with currency, e.g. GBP 85,000",
    "pay_interval": "How often the base salary is paid, e.g. year",
    "bonus": "Bonus with currency, or “None”",
    "equity": "Equity terms, or “None”",
    "start_date": "Start date, or “To be agreed”",
    "offer_expires": "The date the offer expires, or “further notice”",
    "sender_name": "The name of the person sending the letter",
    "today": "The date the letter is prepared",
}

STANDARD_TEMPLATE = """Dear {{candidate_first_name}},

We are delighted to offer you the position of {{job_title}} at {{organization_name}}.

Your base salary will be {{base_salary}} per {{pay_interval}}.
Bonus: {{bonus}}
Equity: {{equity}}
Start date: {{start_date}}

This offer is open until {{offer_expires}}. To accept it, sign this letter electronically \
using the link we sent you.

We are looking forward to working with you.

{{sender_name}}
{{organization_name}}"""

# Fonts that cover more than Latin-1, tried in order when OFFER_LETTER_FONT is unset.
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)


class TemplateInvalid(Exception):
    pass


def unknown_placeholders(body: str) -> list[str]:
    return sorted({name for name in PLACEHOLDER.findall(body) if name not in PLACEHOLDERS})


def check_template(body: str) -> None:
    unknown = unknown_placeholders(body)
    if unknown:
        raise TemplateInvalid(
            "Unknown placeholder"
            + ("s: " if len(unknown) > 1 else ": ")
            + ", ".join("{{" + name + "}}" for name in unknown)
            + "."
        )


def _indian_grouping(shown: str) -> str:
    """3,000,000 -> 30,00,000: the last three digits, then pairs (lakh, crore)."""
    whole, _, fraction = shown.replace(",", "").partition(".")
    sign = "-" if whole.startswith("-") else ""
    digits = whole.lstrip("-")
    head, tail = digits[:-3], digits[-3:]
    pairs: list[str] = []
    while len(head) > 2:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    grouped = ",".join(([head] if head else []) + pairs + [tail])
    return sign + grouped + (f".{fraction}" if fraction else "")


def _money(amount: Decimal | float | None, currency: str | None) -> str | None:
    if amount is None:
        return None
    value = Decimal(str(amount))
    shown = f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"
    if (currency or "").upper() == "INR":
        shown = _indian_grouping(shown)
    return f"{currency} {shown}" if currency else shown


def _date(value: dt.date | dt.datetime | None) -> str | None:
    if value is None:
        return None
    return f"{value.day} {value:%B %Y}"


@dataclass(frozen=True, slots=True)
class LetterFacts:
    candidate_first_name: str | None
    candidate_full_name: str | None
    job_title: str
    organization_name: str
    base_salary: Decimal | None
    currency: str | None
    pay_interval: str | None
    bonus: Decimal | None
    equity: str | None
    start_date: dt.date | None
    expires_at: dt.datetime | None
    sender_name: str | None


def fill(body: str, facts: LetterFacts, today: dt.date | None = None) -> str:
    check_template(body)
    values = {
        "candidate_first_name": facts.candidate_first_name or facts.candidate_full_name or "there",
        "candidate_full_name": facts.candidate_full_name or "",
        "job_title": facts.job_title,
        "organization_name": facts.organization_name,
        "base_salary": _money(facts.base_salary, facts.currency) or "",
        "pay_interval": facts.pay_interval or "",
        "bonus": _money(facts.bonus, facts.currency) or "None",
        "equity": (facts.equity or "").strip() or "None",
        "start_date": _date(facts.start_date) or "To be agreed",
        "offer_expires": _date(facts.expires_at) or "further notice",
        "sender_name": facts.sender_name or facts.organization_name,
        "today": _date(today or dt.date.today()) or "",
    }
    # A line that only states a bonus or equity the offer does not have ("Bonus:
    # {{bonus}}") is left out, rather than reading "Bonus: None" in the letter.
    absent = {"bonus": facts.bonus is None, "equity": not (facts.equity or "").strip()}
    kept = [
        line
        for line in body.split("\n")
        if not (
            (names := PLACEHOLDER.findall(line))
            and all(absent.get(name, False) for name in names)
            and len(PLACEHOLDER.sub("", line).strip()) <= 20
        )
    ]
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], "\n".join(kept))


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _font_path() -> str | None:
    configured = settings().offer_letter_font
    if configured:
        return configured if Path(configured).is_file() else None
    return next((path for path in _FONT_CANDIDATES if Path(path).is_file()), None)


class _Letter(FPDF):
    def __init__(self, footer_text: str) -> None:
        super().__init__(format="A4")
        self._footer_text = footer_text
        path = _font_path()
        if path:
            self.add_font("Letter", "", path)
            self.body_family = "Letter"
            self.covers_unicode = True
        else:
            # Latin-1 only: other characters print as "?". The letter text kept
            # in the database, and shown to the candidate, stays exact.
            self.body_family = "Helvetica"
            self.covers_unicode = False
        self.set_auto_page_break(auto=True, margin=22)
        self.set_margins(22, 22, 22)

    def text_for(self, value: str) -> str:
        if self.covers_unicode:
            return value
        return value.encode("latin-1", "replace").decode("latin-1")

    def footer(self) -> None:
        self.set_y(-15)
        self.set_font(self.body_family, size=8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, self.text_for(f"{self._footer_text} · page {self.page_no()}"), align="C")
        self.set_text_color(0, 0, 0)

    def paragraphs(self, body: str) -> None:
        self.set_font(self.body_family, size=11)
        for block in re.split(r"\n\s*\n", body.strip()):
            self.multi_cell(0, 6, self.text_for(block.strip()), new_x="LMARGIN", new_y="NEXT")
            self.ln(3)


def _start(organization: str, heading: str, footer_text: str) -> _Letter:
    pdf = _Letter(footer_text)
    pdf.set_title(heading)
    pdf.set_author(organization)
    pdf.add_page()
    pdf.set_font(pdf.body_family, size=16)
    pdf.cell(0, 10, pdf.text_for(organization), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(pdf.body_family, size=10)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(0, 6, pdf.text_for(heading), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(6)
    return pdf


def letter_pdf(*, organization: str, job_title: str, body: str, letter_id: str) -> bytes:
    """The letter as sent for signature."""
    pdf = _start(organization, f"Offer letter · {job_title}", f"Offer letter {letter_id}")
    pdf.paragraphs(body)
    return bytes(pdf.output())


@dataclass(frozen=True, slots=True)
class Signature:
    signer_name: str
    signed_at: dt.datetime
    ip_address: str | None
    user_agent: str | None
    sent_to: str | None
    sent_at: dt.datetime
    document_sha256: str


@dataclass(frozen=True, slots=True)
class Countersignature:
    """The employer's half, where a letter needs one."""

    signer_name: str
    signed_at: dt.datetime
    ip_address: str | None
    user_agent: str | None
    signed_document_sha256: str


def signed_pdf(
    *,
    organization: str,
    job_title: str,
    body: str,
    letter_id: str,
    signature: Signature,
    countersignature: Countersignature | None = None,
) -> bytes:
    """The letter followed by a certificate recording who signed it, when and how.

    With a counter-signature it is the executed copy: both names under the
    letter, and one certificate covering both signatures in the order they
    happened.
    """
    pdf = _start(organization, f"Offer letter · {job_title}", f"Offer letter {letter_id}")
    pdf.paragraphs(body)
    pdf.ln(4)
    pdf.set_font(pdf.body_family, size=11)
    pdf.multi_cell(
        0,
        6,
        pdf.text_for(f"Signed electronically by {signature.signer_name}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    if countersignature is not None:
        pdf.multi_cell(
            0,
            6,
            pdf.text_for(
                f"Counter-signed electronically for {organization} by "
                f"{countersignature.signer_name}"
            ),
            new_x="LMARGIN",
            new_y="NEXT",
        )

    pdf.add_page()
    pdf.set_font(pdf.body_family, size=14)
    pdf.cell(0, 10, "Signature certificate", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    rows = [
        ("Letter", letter_id),
        ("Document signed (SHA-256)", signature.document_sha256),
        ("Signed by", signature.signer_name),
        ("Signed at (UTC)", signature.signed_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S")),
        ("Sent at (UTC)", signature.sent_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S")),
        ("Link sent to", signature.sent_to or "Shared by the hiring team"),
        ("IP address", signature.ip_address or "Not recorded"),
        ("Browser", signature.user_agent or "Not recorded"),
        (
            "Method",
            "The signer opened a private link, read the letter, typed their name and "
            "confirmed that typing it signs the letter.",
        ),
    ]
    if countersignature is not None:
        rows += [
            ("Counter-signed by", f"{countersignature.signer_name}, for {organization}"),
            (
                "Counter-signed at (UTC)",
                countersignature.signed_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            ("Copy counter-signed (SHA-256)", countersignature.signed_document_sha256),
            ("Counter-signer IP address", countersignature.ip_address or "Not recorded"),
            ("Counter-signer browser", countersignature.user_agent or "Not recorded"),
            (
                "Method",
                "A member of the organization with rights over the job opened the signed "
                "copy, typed their name and confirmed that typing it signs the letter.",
            ),
        ]
    for label, value in rows:
        pdf.set_font(pdf.body_family, size=9)
        pdf.set_text_color(90, 90, 90)
        pdf.cell(0, 5, pdf.text_for(label), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        pdf.set_font(pdf.body_family, size=10)
        pdf.multi_cell(0, 5.5, pdf.text_for(value), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
    return bytes(pdf.output())
