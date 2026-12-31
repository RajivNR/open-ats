"""Row-level policies call only helpers that are planned once, not on every row.

A SQL function marked security definer, or given its own search_path, can be
neither inlined nor keep its plan: each call parses and plans its body again.
Policies call their helpers for every row they filter, so one such helper made
the Overview take 1.8 seconds and Reports 9 with 200 candidates (see 0059 and
0067). PL/pgSQL keeps its plans for the session; plain SQL functions without
those settings are inlined into the query.
"""

from __future__ import annotations

import re


def test_policies_never_reach_a_sql_function_that_is_planned_per_call(conn):
    functions: dict[str, list[dict]] = {}
    for row in conn.execute(
        """
        select p.proname as name, l.lanname as language, p.prosrc as body,
               p.prosecdef or p.proconfig is not null as planned_per_call
          from pg_proc p
          join pg_language l on l.oid = p.prolang
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public' and l.lanname in ('sql', 'plpgsql')
        """
    ).fetchall():
        functions.setdefault(row["name"], []).append(row)

    def called_in(text: str) -> set[str]:
        return {name for name in functions if re.search(rf"\b{re.escape(name)}\s*\(", text)}

    policies = conn.execute(
        "select string_agg(coalesce(qual, '') || ' ' || coalesce(with_check, ''), ' ') as text"
        "  from pg_policies where schemaname = 'public'"
    ).fetchone()["text"]

    # The helpers the policies name, then everything those call, and so on.
    reached: set[str] = set()
    frontier = called_in(policies)
    while frontier:
        reached |= frontier
        frontier = {
            callee
            for name in frontier
            for function in functions[name]
            for callee in called_in(function["body"])
        } - reached

    assert {"can_view_job", "can_access_candidate", "candidate_family"} <= reached
    slow = sorted(
        name
        for name in reached
        for function in functions[name]
        if function["language"] == "sql" and function["planned_per_call"]
    )
    assert slow == []
