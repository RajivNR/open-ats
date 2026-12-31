"""Historical and paged-review cases, confined to the disposable browser-test database."""

import os
import uuid

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

url = os.environ["DATABASE_URL"]
database = conninfo_to_dict(url).get("dbname", "")
if database != "ats_e2e" and not database.startswith("ats_test_browser_"):
    raise SystemExit("Workflow browser fixtures require the disposable ats_e2e database")

with psycopg.connect(url, row_factory=dict_row) as db:
    actor = db.execute(
        "select m.org_id,m.user_id,j.id as job_id from membership m "
        "join app_user u on u.id=m.user_id join job j on j.org_id=m.org_id "
        "where u.email='dev@example.test' and m.is_active and j.status='open' "
        "order by j.created_at,j.id limit 1"
    ).fetchone()
    assert actor, "The seeded administrator needs an open job"
    stage = db.execute(
        "select id from job_stage where job_id=%s and kind='applied' limit 1",
        (actor["job_id"],),
    ).fetchone()["id"]
    for index in range(30):
        candidate = db.execute(
            "insert into candidate(org_id,first_name,last_name,created_by) "
            "values(%s,'Workflow',%s,%s) returning id",
            (actor["org_id"], f"Reviewer {index}", actor["user_id"]),
        ).fetchone()["id"]
        db.execute(
            "insert into candidate_email(org_id,candidate_id,email,is_primary)"
            " values(%s,%s,%s,true)",
            (actor["org_id"], candidate, f"handoff-{uuid.uuid4().hex}@example.test"),
        )
        if index >= 2:
            continue
        days = 20 - index * 10
        application = db.execute(
            "insert into application(org_id,candidate_id,job_id,applied_at) "
            "values(%s,%s,%s,now()-make_interval(days=>%s)) returning id",
            (actor["org_id"], candidate, actor["job_id"], days),
        ).fetchone()["id"]
        db.execute(
            "insert into decision(org_id,application_id,decision_type,to_stage_id,actor_kind,"
            "actor_user_id,occurred_at) values(%s,%s,'apply',%s,'user',%s,"
            "now()-make_interval(days=>%s))",
            (actor["org_id"], application, stage, actor["user_id"], days),
        )
