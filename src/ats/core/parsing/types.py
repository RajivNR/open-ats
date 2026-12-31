"""What a parser returns.

These models are the structured-output schema sent to Claude, so their field
names and docstrings are part of the prompt. Renaming a field changes what the
model extracts.

Dates are strings, not dates. Resumes say "2019", "May 2019" and "Summer 2019",
and a model forced into a strict date type will invent a day to satisfy it.
Better to take what the document said and normalise it ourselves, where a
failure to parse is visible rather than fabricated.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ParsedWorkExperience(BaseModel):
    company: str = Field(description="Employer name exactly as written.")
    title: str | None = Field(default=None, description="Job title held.")
    location: str | None = None
    start_date: str | None = Field(
        default=None, description="As written: YYYY, YYYY-MM or YYYY-MM-DD."
    )
    end_date: str | None = Field(
        default=None, description="Omit entirely if this is the current role."
    )
    is_current: bool = Field(default=False, description="True if still employed here.")
    description: str | None = Field(
        default=None, description="Responsibilities and achievements, verbatim where possible."
    )


class ParsedEducation(BaseModel):
    institution: str
    degree: str | None = None
    field_of_study: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    grade: str | None = None


class ParsedLink(BaseModel):
    kind: str = Field(description="One of: linkedin, github, portfolio, website, other.")
    url: str


class ParsedResume(BaseModel):
    """Everything worth lifting off a resume.

    Nothing here is inferred. If the document does not say it, the field is
    null. A guessed employer is worse than a blank one, because the candidate
    will not notice it on a pre-filled form and will confirm it by accident.
    """

    first_name: str | None = None
    last_name: str | None = None
    preferred_name: str | None = None
    headline: str | None = Field(
        default=None, description="A one-line professional summary if the resume states one."
    )
    current_title: str | None = None
    current_company: str | None = None
    city: str | None = None
    region: str | None = Field(default=None, description="State, province or county.")
    country_code: str | None = Field(default=None, description="ISO 3166-1 alpha-2, uppercase.")
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    links: list[ParsedLink] = Field(default_factory=list)
    work_experience: list[ParsedWorkExperience] = Field(default_factory=list)
    education: list[ParsedEducation] = Field(default_factory=list)
    skills: list[str] = Field(
        default_factory=list, description="Named skills and technologies, deduplicated."
    )


class ParseOutcome(BaseModel):
    """A parse attempt and how it went.

    Carries the failure rather than raising it, because a failed parse is a row
    in resume_parse with a status, not an exception that loses the attempt.
    """

    resume: ParsedResume | None = None
    status: str = Field(description="succeeded, partial or failed.")
    error: str | None = None
    parser_name: str
    parser_version: str
    raw: dict[str, Any] | None = Field(
        default=None, description="Exactly what the parser returned."
    )

    # Populated only when a model produced this, for the AI register.
    model_key: str | None = None
    model_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
