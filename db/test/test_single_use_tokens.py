"""Every emailed link is single use, expires, and is stored only as a hash.

Sixteen tables hold a token: portal and agency sign-in links and sessions,
invitations, password recovery, two-factor continuation, SSO and calendar
OAuth state, passkey challenges, careers drafts, reference requests,
assignments, offer letters, surveys, job alerts, equal-opportunity invites and
outreach stop links. Each was written separately, and each re-implements the
same four-state lifecycle in its own words:

    issued -> consumed | expired | revoked

Nothing forces the seventeenth to get it right. A copy that forgets
`consumed_at is null` makes a link replayable; one that forgets `expires_at`
makes it last forever; one that stores the token itself hands out live
credentials in a database dump.

These are structural tests rather than a shared implementation. The tables have
different owners, columns and row-level policies, and merging them would mean
rewriting authentication; stating the invariants and failing when a new table
misses one gets the safety without that risk.
"""

from __future__ import annotations

import re

# Tokens that are deliberately not single use, with the reason.
MANY_USES = {
    # A session is used on every request until it expires or is revoked; that
    # is what a session is. It carries revoked_at instead of consumed_at.
    "candidate_portal_session",
    "agency_portal_session",
    "user_session",
    # An API key is a long-lived credential its owner revokes by hand.
    "api_key",
    # A stop link keeps working: someone who asks to be left alone twice is
    # still asking to be left alone.
    "outreach_stop_token",
}

# Tokens with no expires_at, with the reason.
NEVER_EXPIRES = {
    "outreach_stop_token",
    "api_key",
    "job_alert_link",
    # A SCIM bearer token is a long-lived credential the administrator revokes
    # by hand, like an API key.
    "scim_token",
    # A self-scheduling link lives as long as the interview still needs a time;
    # it goes when the interview does.
    "scheduling_request",
}

# Tokens whose expiry is a column of another name, and what it is called. A
# different name is fine; not having one is not.
EXPIRY_UNDER_ANOTHER_NAME = {
    # assignment_link_state() reports 'expired' from this (0120).
    "assignment": "due_at",
    # A referee's link runs out on its own clock, at most 30 days out (0078).
    "referee": "link_expires_at",
}

# token_hash columns stored as text rather than char(64). Both hold a SHA-256
# hex digest and neither holds a usable secret; these two predate the
# convention. Anything new uses char(64).
WIDER_THAN_NEEDED = {"scheduling_request", "scim_token"}


def token_tables(conn) -> dict[str, dict]:
    rows = conn.execute(
        """
        select c.relname as table_name, a.attname as column_name,
               format_type(a.atttypid, a.atttypmod) as type
          from pg_class c
          join pg_namespace n on n.oid = c.relnamespace
          join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
         where n.nspname = 'public' and c.relkind = 'r'
        """
    ).fetchall()
    tables: dict[str, dict] = {}
    for row in rows:
        tables.setdefault(row["table_name"], {})[row["column_name"]] = row["type"]
    return {
        name: columns
        for name, columns in tables.items()
        if any(column.endswith("token_hash") or column == "token_hash" for column in columns)
    }


def test_a_token_is_never_stored_in_a_form_that_could_be_used(conn):
    """Only ever the hash, and always the same width, so none is a raw secret."""
    found = token_tables(conn)
    assert len(found) >= 12, f"expected the known token tables, found {sorted(found)}"
    wrong = {
        f"{table}.{column}": kind
        for table, columns in found.items()
        for column, kind in columns.items()
        if column.endswith("token_hash")
        and not kind.startswith("character(64)")
        and table not in WIDER_THAN_NEEDED
    }
    assert wrong == {}, "a token column that is not a 64-character hash"
    # And no table keeps the token itself beside its hash.
    raw = {
        f"{table}.{column}"
        for table, columns in found.items()
        for column in columns
        if column in {"token", "secret_token", "plaintext_token"}
    }
    assert raw == set()


def test_every_token_is_unique_so_one_cannot_stand_for_another(conn):
    without = []
    for table in token_tables(conn):
        indexes = conn.execute(
            "select indexdef from pg_indexes where schemaname='public' and tablename=%s",
            (table,),
        ).fetchall()
        if not any(
            "UNIQUE" in row["indexdef"] and "token_hash" in row["indexdef"] for row in indexes
        ):
            without.append(table)
    assert without == [], "a token column with no unique index"


def test_a_link_that_is_meant_to_run_out_says_when(conn):
    without = sorted(
        table
        for table, columns in token_tables(conn).items()
        if "expires_at" not in columns
        and table not in NEVER_EXPIRES
        and EXPIRY_UNDER_ANOTHER_NAME.get(table) not in columns
    )
    assert without == [], "a token table with no expiry"
    # The ones that call it something else still have to have it.
    for table, column in EXPIRY_UNDER_ANOTHER_NAME.items():
        assert column in token_tables(conn)[table], f"{table}.{column} has gone"


def test_a_single_use_link_is_consumed_in_the_same_statement_that_checks_it(conn):
    """The check and the consume must be one update, or two arrivals both win.

    Reading `consumed_at is null` and then updating in a second statement is a
    race: two openings of the same emailed link can both pass the read. Every
    consume here is one `update ... where consumed_at is null`, which exactly
    one of them can win.
    """
    single_use = sorted(
        table
        for table, columns in token_tables(conn).items()
        if "consumed_at" in columns and table not in MANY_USES
    )
    assert single_use, "no single-use token tables found at all"

    bodies = [
        row["prosrc"]
        for row in conn.execute(
            "select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
            " where n.nspname = 'public'"
        ).fetchall()
    ]
    unguarded: dict[str, list[str]] = {}
    for table in single_use:
        for body in bodies:
            # Each `update <table> ... set ... consumed_at` up to its terminator.
            for statement in re.findall(
                rf"update\s+{re.escape(table)}\b.*?(?=;|$)", body, re.S | re.I
            ):
                if "consumed_at" not in statement.split("where")[0]:
                    continue  # not a consume: some other column changing
                condition = statement.split("where", 1)[1] if "where" in statement else ""
                if "consumed_at is null" not in condition.lower():
                    unguarded.setdefault(table, []).append(" ".join(statement.split())[:120])
    assert unguarded == {}, f"a consume that does not guard on consumed_at: {unguarded}"
