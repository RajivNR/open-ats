"""What a candidate is told before an interview is recorded.

One wording, read aloud by an interviewer or shown in the candidate portal,
and kept with the answer in the consent log, so what someone agreed to is
exactly what they were told. It follows the organization's setting: how long
recordings are kept, whether the rest of the panel may see one, and whether a
written transcript is made of it.
"""

from __future__ import annotations


def consent_statement(retention_days: int, panel_sharing: bool, transcripts: bool = False) -> str:
    who = (
        "the interviewers on your panel"
        if panel_sharing
        else "the interviewer who makes it"
    )
    transcript = (
        "A speech-to-text service makes a written transcript of it, which is kept and deleted "
        "with the recording. "
        if transcripts
        else ""
    )
    return (
        "With your permission, we would like to record this interview so we can review what we "
        f"discussed. The recording is kept private to {who}, is never used to make automated "
        f"decisions, and is deleted automatically {retention_days} days after the interview. "
        f"{transcript}"
        "You can say no without it affecting your application, and you can ask us to stop at "
        "any time, in which case the recording is deleted."
    )


def invitation_note(portal_url: str | None) -> str:
    """The line an interview invitation adds when it asks about recording."""
    where = f" in your candidate portal: {portal_url}" if portal_url else " by replying to us"
    return (
        " We would like to record this interview, but only if you agree. "
        f"Tell us yes or no{where}. Saying no will not affect your application."
    )
