"""Everything the worker sends can tell a queued item from one already in flight.

Seven tables are outboxes: message, system_email, interview_invite,
text_message, search_notification, transcription_job and candidate_import.
Each was written separately and each picked its own words -- queued/sending,
pending/sending, queued/working, queued/running -- for the same three moments:

    waiting  ->  being sent  ->  sent | failed

The vocabulary differing is untidy. What would be a defect is a table that
cannot express the middle one, because the middle one is what makes a crash
safe: the worker marks the row and commits before it sends, so a process that
dies halfway leaves the row marked rather than silently unsent or, worse, sent
again on the next pass.

So this does not insist the seven agree on words. It insists each can say "this
one is already being dealt with", either as a status of its own or as a
timestamp recording the claim.
"""

from __future__ import annotations

# Column names that record a claim where the status vocabulary has no word for
# it: the row is queued, and this says a worker already picked it up.
CLAIM_COLUMNS = {"delivery_started_at", "started_at", "next_attempt_at", "sending_at"}

# Status values that mean "a worker has this one now".
CLAIM_STATES = {"sending", "working", "running", "syncing"}


# The outboxes, named rather than guessed at. A heuristic catches offer_letter
# and referral_update, which carry a status and a sent_at but are records of
# what happened rather than queues of work, and misses the ones whose columns
# are named for their own trade. The list is the documentation.
OUTBOXES = {
    "message": "candidate and team email (0006, claimed by delivery_started_at)",
    "system_email": "email ATS sends on its own behalf, such as sign-in links (0054)",
    "interview_invite": "calendar invitations and cancellations (0043)",
    "text_message": "SMS and WhatsApp (0121)",
    "search_notification": "telling Google a job page changed (0045)",
    "interview_recording_transcript": "transcription work, with retries (0091)",
    "candidate_import": "importing from another system (0108)",
}


def columns_of(conn, table: str) -> set[str]:
    return {
        row["column_name"]
        for row in conn.execute(
            """
            select a.attname as column_name
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
              join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
             where n.nspname = 'public' and c.relkind = 'r' and c.relname = %s
            """,
            (table,),
        ).fetchall()
    }


def outbox_tables(conn) -> dict[str, set[str]]:
    return {table: columns_of(conn, table) for table in OUTBOXES}


def status_values(conn, table: str) -> set[str]:
    """Every value the status column can hold, from its enum or its check."""
    enum = conn.execute(
        """
        select e.enumlabel as label
          from pg_attribute a
          join pg_class c on c.oid = a.attrelid
          join pg_namespace n on n.oid = c.relnamespace
          join pg_type t on t.oid = a.atttypid
          join pg_enum e on e.enumtypid = t.oid
         where n.nspname = 'public' and c.relname = %s and a.attname = 'status'
        """,
        (table,),
    ).fetchall()
    if enum:
        return {row["label"] for row in enum}
    checks = conn.execute(
        """
        select pg_get_constraintdef(x.oid) as def
          from pg_constraint x
          join pg_class c on c.oid = x.conrelid
          join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and c.relname = %s and x.contype = 'c'
        """,
        (table,),
    ).fetchall()
    found: set[str] = set()
    for row in checks:
        if "status" in row["def"]:
            found |= {part.strip().strip("'") for part in row["def"].split("'") if part.isalpha()}
    return found


def test_every_outbox_named_here_still_exists(conn):
    """If one is renamed or dropped, this list has to be brought up to date."""
    gone = sorted(table for table, columns in outbox_tables(conn).items() if not columns)
    assert gone == [], f"named as an outbox but not in the schema: {gone}"
    for table, columns in outbox_tables(conn).items():
        assert "status" in columns, f"{table} no longer has a status"


def test_every_outbox_can_say_an_item_is_already_being_sent(conn):
    """Without this, a crash mid-send is a lost message or a repeated one."""
    cannot = {}
    for table, columns in outbox_tables(conn).items():
        by_status = status_values(conn, table) & CLAIM_STATES
        by_column = columns & CLAIM_COLUMNS
        if not by_status and not by_column:
            cannot[table] = sorted(status_values(conn, table))
    assert cannot == {}, f"an outbox that cannot mark an item as in flight: {cannot}"


def test_every_outbox_records_a_failure_rather_than_dropping_it(conn):
    """A send that failed has to be visible, or it looks like one never asked for."""
    silent = sorted(
        table
        for table, columns in outbox_tables(conn).items()
        if "failed" not in status_values(conn, table)
        and not ({"failed_reason", "error", "last_error"} & columns)
    )
    assert silent == [], "an outbox that cannot record a failure"
