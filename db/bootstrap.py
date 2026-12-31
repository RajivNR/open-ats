"""Create an organization and its first owner; no sample hiring data.

Set DATABASE_URL and ATS_OWNER_PASSWORD, then run:
python db/bootstrap.py --name Acme --slug acme --email owner@example.com --full-name 'Owner'
"""

from __future__ import annotations

import argparse
import os

import psycopg

from ats.core.auth import hash_password


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("name", "slug", "email", "full-name"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Do nothing if any organization exists (for first-start setup on cloud hosts).",
    )
    args = parser.parse_args()
    if args.if_empty:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            if conn.execute("select exists (select 1 from organization)").fetchone()[0]:  # type: ignore[index]
                print("An organization already exists; first-start setup skipped.")
                return
    password = os.environ.get("ATS_OWNER_PASSWORD", "")
    if len(password) < 12:
        parser.error("Set ATS_OWNER_PASSWORD to at least 12 characters.")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        with conn.transaction():
            org = conn.execute(
                "insert into organization(name,slug) values(%s,%s) returning id",
                (args.name, args.slug),
            ).fetchone()
            user = conn.execute(
                "insert into app_user(email,full_name) values(%s,%s) returning id",
                (args.email, args.full_name),
            ).fetchone()
            assert org and user
            conn.execute(
                "insert into membership(org_id,user_id,role,joined_at) values(%s,%s,'owner',now())",
                (org[0], user[0]),
            )
            conn.execute(
                "insert into user_credential(user_id,kind,secret) values(%s,'password',%s)",
                (user[0], hash_password(password)),
            )
            conn.execute("select install_org_defaults(%s)", (org[0],))
    print(f"Created {args.slug}. Sign in as {args.email}.")


if __name__ == "__main__":
    main()
