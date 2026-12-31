"""Follow-up automation: the database guarantees."""

from __future__ import annotations

import psycopg
import pytest
from conftest import one
from test_ai_oversight import acting_as, member
from test_spine import rejects


@pytest.fixture
def auto(conn, org):
    """An administrator, an email template, and the candidate's address."""
    admin = member(conn, org["org"], "admin")
    template = one(
        conn,
        "insert into email_template (org_id, name, kind, subject, body_md)"
        " values (%s,'Thanks','acknowledgement','Thanks, {{candidate_first_name}}',"
        " 'We received your application for {{job_title}} at {{organization_name}}.')"
        " returning id",
        (org["org"],),
    )["id"]
    conn.execute(
        "insert into candidate_email (org_id, candidate_id, email, is_primary)"
        " values (%s,%s,'ada@example.test',true)",
        (org["org"], org["candidate"]),
    )
    return {**org, "admin": admin, "template": template}


def rule(conn, data, **fields):
    values = {
        "name": "Rule",
        "trigger": "application_received",
        "action": "email_candidate",
        "template_id": data["template"],
        **fields,
    }
    columns = ", ".join(values)
    placeholders = ", ".join(["%s"] * len(values))
    row = one(
        conn,
        f"insert into automation_rule (org_id, {columns}) values (%s, {placeholders}) returning id",
        (data["org"], *values.values()),
    )
    conn.execute(
        "update automation_rule set is_active = true, activated_by = %s where id = %s",
        (data["admin"], row["id"]),
    )
    return row["id"]


def apply_at(conn, data, stage_index=0):
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id) values (%s,%s,'apply',%s,'user',%s)",
        (data["org"], data["application"], data["stages"][stage_index]["id"], data["user"]),
    )


def process(conn, org_id=None):
    return one(conn, "select * from automation_process(100, %s)", (org_id,))


def runs(conn, rule_id):
    return conn.execute(
        "select status::text as status, outcome, message_id, task_id from automation_run"
        " where rule_id = %s order by created_at",
        (rule_id,),
    ).fetchall()


def make_due(conn, rule_id):
    conn.execute(
        "update automation_run set due_at = now() - interval '1 second'"
        " where rule_id = %s and status = 'scheduled'",
        (rule_id,),
    )


def test_an_application_is_acknowledged_once_with_the_template_filled_in(conn, auto):
    rule_id = rule(conn, auto)
    apply_at(conn, auto)
    assert process(conn) == {"done": 1, "skipped": 0, "cancelled": 0}
    assert process(conn) == {"done": 0, "skipped": 0, "cancelled": 0}

    [run] = runs(conn, rule_id)
    message = one(conn, "select * from message where id = %s", (run["message_id"],))
    assert message["status"] == "queued" and message["to_addresses"] == ["ada@example.test"]
    assert message["subject"] == "Thanks, Ada"
    assert message["body_text"] == "We received your application for Backend Engineer at Acme."
    assert message["sent_by"] == auto["admin"] and message["template_id"] == auto["template"]


def test_events_before_activation_are_left_alone(conn, auto):
    apply_at(conn, auto)
    rule_id = rule(conn, auto)
    conn.execute(
        "update automation_rule set activated_at = now() + interval '1 minute' where id = %s",
        (rule_id,),
    )
    process(conn)
    assert runs(conn, rule_id) == []


def test_idle_stays_count_only_once_they_become_idle_after_activation(conn, auto):
    other = one(
        conn,
        "insert into candidate (org_id, first_name) values (%s,'Grace') returning id",
        (auto["org"],),
    )["id"]
    second = one(
        conn,
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (auto["org"], other, auto["job"]),
    )["id"]
    apply_at(conn, auto, 2)
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id) values (%s,%s,'apply',%s,'user',%s)",
        (auto["org"], second, auto["stages"][2]["id"], auto["user"]),
    )
    rule_id = rule(
        conn,
        auto,
        name="Stalled in screen",
        trigger="stage_idle",
        stage_kind="screen",
        idle_days=7,
        action="follow_up_task",
        template_id=None,
        assignee="job_recruiter",
        task_title="Follow up with {{candidate_name}} for {{job_title}}",
    )
    conn.execute(
        "update automation_rule set activated_at = now() - interval '5 days' where id = %s",
        (rule_id,),
    )
    conn.execute("set local session_replication_role = replica")
    # Idle three days ago: after activation, so it counts.
    conn.execute(
        "update application_stage_entry set entered_at = now() - interval '10 days'"
        " where application_id = %s",
        (auto["application"],),
    )
    # Idle eight days ago: before activation, so switching the rule on ignores it.
    conn.execute(
        "update application_stage_entry set entered_at = now() - interval '15 days'"
        " where application_id = %s",
        (second,),
    )
    conn.execute("set local session_replication_role = origin")

    assert process(conn)["done"] == 1
    task = one(conn, "select * from follow_up_task where rule_id = %s", (rule_id,))
    assert task["application_id"] == auto["application"]
    # No recruiter on the team, so the job's creator is responsible.
    assert task["assignee_id"] == auto["user"]
    assert task["title"] == "Follow up with Ada Lovelace for Backend Engineer"


def test_a_delayed_message_is_re_checked_when_it_is_due(conn, auto):
    rule_id = rule(
        conn,
        auto,
        name="Welcome to screen",
        trigger="stage_entered",
        stage_kind="screen",
        delay_minutes=60,
    )
    apply_at(conn, auto, 2)
    process(conn)
    assert [r["status"] for r in runs(conn, rule_id)] == ["scheduled"]

    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id) values (%s,%s,'advance',%s,'user',%s)",
        (auto["org"], auto["application"], auto["stages"][3]["id"], auto["user"]),
    )
    make_due(conn, rule_id)
    process(conn)
    [run] = runs(conn, rule_id)
    assert run["status"] == "skipped" and "moved on" in run["outcome"]
    assert run["message_id"] is None


@pytest.mark.parametrize(
    "change, reason",
    [
        (
            "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
            " values (%(org)s, %(candidate)s, 'application_processing', false, 'staff')",
            "withdrew consent",
        ),
        ("delete from candidate_email where candidate_id = %(candidate)s", "no email address"),
        (
            "update email_template set body_md = 'Hi {{recruiter_phone}}' where id = %(template)s",
            "cannot fill in",
        ),
        ("update email_template set is_active = false where id = %(template)s", "inactive"),
        ("select erase_candidate_internal(%(candidate)s, 'test', null, null)", "erased"),
        ("update membership set is_active = false where user_id = %(admin)s", "no longer"),
    ],
)
def test_nothing_is_sent_when_sending_has_become_wrong(conn, auto, change, reason):
    rule_id = rule(conn, auto, delay_minutes=30)
    apply_at(conn, auto)
    process(conn)
    conn.execute(change, auto)
    make_due(conn, rule_id)
    process(conn)
    [run] = runs(conn, rule_id)
    assert run["status"] == "skipped" and reason in run["outcome"], run["outcome"]
    assert one(conn, "select count(*) n from message")["n"] == 0


def test_switching_a_rule_off_cancels_what_it_scheduled_and_fixes_its_meaning(conn, auto):
    rule_id = rule(conn, auto, delay_minutes=30)
    apply_at(conn, auto)
    process(conn)
    rejects(
        conn,
        "update automation_rule set delay_minutes = 0 where id = %s",
        (rule_id,),
        "Switch the rule off",
    )
    conn.execute("update automation_rule set is_active = false where id = %s", (rule_id,))
    [run] = runs(conn, rule_id)
    assert run["status"] == "cancelled"


def test_overdue_feedback_reminds_the_interviewer_until_they_submit(conn, auto):
    interviewer = member(conn, auto["org"], "interviewer")
    apply_at(conn, auto, 3)
    rule_id = rule(
        conn,
        auto,
        name="Chase feedback",
        trigger="feedback_overdue",
        overdue_hours=24,
        action="follow_up_task",
        template_id=None,
        assignee="interviewer",
        task_title="Submit feedback for {{candidate_name}}",
    )
    conn.execute(
        "update automation_rule set activated_at = now() - interval '3 days' where id = %s",
        (rule_id,),
    )
    interview = one(
        conn,
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end) values (%s,%s,'technical','Tech','completed',"
        " now() - interval '2 days 1 hour', now() - interval '2 days') returning id",
        (auto["org"], auto["application"]),
    )["id"]
    conn.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (auto["org"], interview, interviewer),
    )
    assert process(conn)["done"] == 1
    task = one(conn, "select assignee_id, title from follow_up_task where rule_id=%s", (rule_id,))
    assert task == {"assignee_id": interviewer, "title": "Submit feedback for Ada Lovelace"}
    assert process(conn)["done"] == 0


def test_feedback_rules_never_write_to_candidates(conn, auto):
    rejects(
        conn,
        "insert into automation_rule (org_id, name, trigger, overdue_hours, action, template_id)"
        " values (%s,'x','feedback_overdue',24,'email_candidate',%s)",
        (auto["org"], auto["template"]),
        "automation_rule_feedback",
    )


def test_every_organization_starts_with_candidate_emails_switched_off(conn, auto):
    from ats.api.routers.automation import _PLACEHOLDER, EMAIL_PLACEHOLDERS

    def defaults():
        return conn.execute(
            "select r.id, r.trigger::text as trigger, r.delay_minutes, r.is_active,"
            " t.name as template, t.subject, t.body_md"
            "  from automation_rule r join email_template t on t.id = r.template_id"
            " where r.org_id = %s and t.name in ('Application received', 'Not progressing')"
            " order by r.trigger",
            (auto["org"],),
        ).fetchall()

    rules = defaults()
    assert [(r["trigger"], r["template"], r["delay_minutes"], r["is_active"]) for r in rules] == [
        ("application_received", "Application received", 0, False),
        # A day, so a rejection recorded by mistake can be undone before it is sent.
        ("application_rejected", "Not progressing", 1440, False),
    ]
    for r in rules:
        used = {m.strip() for m in _PLACEHOLDER.findall(f"{r['subject']} {r['body_md']}")}
        assert used <= set(EMAIL_PLACEHOLDERS), used

    # Switched off, they write to nobody.
    apply_at(conn, auto)
    process(conn)
    assert conn.execute(
        "select count(*) as n from automation_run where rule_id = any(%s)",
        ([r["id"] for r in rules],),
    ).fetchone()["n"] == 0

    # Installing again adds nothing twice.
    conn.execute("select install_email_defaults(%s)", (auto["org"],))
    assert [r["id"] for r in defaults()] == [r["id"] for r in rules]


def test_rules_are_for_administrators_and_tasks_for_their_assignees(conn, auto):
    rule_id = rule(
        conn,
        auto,
        trigger="application_received",
        action="follow_up_task",
        template_id=None,
        assignee="job_owner",
        task_title="Call {{candidate_name}}",
    )
    apply_at(conn, auto)
    process(conn)
    task = one(conn, "select id from follow_up_task where rule_id = %s", (rule_id,))["id"]
    outsider = member(conn, auto["org"], "recruiter")

    with acting_as(conn, auto["org"], auto["user"]) as c:
        assert c.execute("select id from automation_rule").fetchall() == []
        assert [r["id"] for r in c.execute("select id from follow_up_task").fetchall()] == [task]
        c.execute(
            "update follow_up_task set completed_at = now(), completed_by = %s where id = %s",
            (auto["user"], task),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                c.execute("update follow_up_task set title = 'changed'")

    with acting_as(conn, auto["org"], outsider) as c:
        assert c.execute("select id from follow_up_task").fetchall() == []

    with acting_as(conn, auto["org"], auto["admin"]) as c:
        # Alongside the switched-off defaults every organization starts with (0071).
        assert rule_id in {r["id"] for r in c.execute("select id from automation_rule").fetchall()}
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("delete from automation_rule")


# ---------------------------------------------------------------------------
# A missed requirement (migrations 0065 and 0066)
# ---------------------------------------------------------------------------


def question_with_requirement(conn, data, prompt="Do you have the right to work here?"):
    return one(
        conn,
        "insert into job_question (org_id, job_id, prompt, kind, is_required, accepted_answers)"
        " values (%s, %s, %s, 'yes_no', true, array['yes']) returning id",
        (data["org"], data["job"], prompt),
    )["id"]


def answer(conn, data, question, *, meets):
    return one(
        conn,
        "insert into application_answer (org_id, application_id, question_id, prompt, kind,"
        " value, meets_requirement) values (%s, %s, %s, 'Prompt', 'yes_no', %s, %s) returning id",
        (data["org"], data["application"], question, "true" if meets else "false", meets),
    )["id"]


def missed_rule(conn, data, **fields):
    return rule(
        conn,
        data,
        name="Review missed requirements",
        trigger="requirement_missed",
        action="follow_up_task",
        template_id=None,
        assignee="job_owner",
        task_title="Review {{candidate_name}}'s answers for {{job_title}}",
        **fields,
    )


def test_a_missed_requirement_asks_a_person_to_look(conn, auto):
    rule_id = missed_rule(conn, auto)
    question = question_with_requirement(conn, auto)
    answer(conn, auto, question, meets=False)
    apply_at(conn, auto)

    assert process(conn) == {"done": 1, "skipped": 0, "cancelled": 0}
    task = one(conn, "select assignee_id, title from follow_up_task where rule_id = %s", (rule_id,))
    assert task["title"] == "Review Ada Lovelace's answers for Backend Engineer"
    # And only once, however often the scheduler runs.
    assert process(conn) == {"done": 0, "skipped": 0, "cancelled": 0}


def test_several_missed_requirements_are_one_person_to_look_at(conn, auto):
    rule_id = missed_rule(conn, auto)
    for prompt in ("Right to work?", "Notice period under a month?", "Based in the country?"):
        answer(conn, auto, question_with_requirement(conn, auto, prompt), meets=False)
    apply_at(conn, auto)

    assert process(conn)["done"] == 1
    assert (
        conn.execute(
            "select count(*) as n from follow_up_task where rule_id = %s", (rule_id,)
        ).fetchone()["n"]
        == 1
    )


def test_answers_that_meet_their_requirement_ask_nobody_anything(conn, auto):
    missed_rule(conn, auto)
    answer(conn, auto, question_with_requirement(conn, auto), meets=True)
    # And an answer to a question with no requirement at all.
    plain = one(
        conn,
        "insert into job_question (org_id, job_id, prompt, kind)"
        " values (%s,%s,'Why us?','long_text') returning id",
        (auto["org"], auto["job"]),
    )["id"]
    one(
        conn,
        "insert into application_answer (org_id, application_id, question_id, prompt, kind, value)"
        " values (%s,%s,%s,'Why us?','long_text','\"Because\"') returning id",
        (auto["org"], auto["application"], plain),
    )
    assert process(conn) == {"done": 0, "skipped": 0, "cancelled": 0}


def test_an_answer_from_before_the_rule_was_switched_on_is_left_alone(conn, auto):
    rule_id = missed_rule(conn, auto)
    question = question_with_requirement(conn, auto)
    missed = answer(conn, auto, question, meets=False)
    conn.execute(
        "update application_answer set answered_at = now() - interval '2 days' where id = %s",
        (missed,),
    )
    assert process(conn) == {"done": 0, "skipped": 0, "cancelled": 0}
    assert runs(conn, rule_id) == []


def test_a_closed_application_is_not_chased_about_a_requirement(conn, auto):
    rule_id = missed_rule(conn, auto, delay_minutes=60)
    answer(conn, auto, question_with_requirement(conn, auto), meets=False)
    apply_at(conn, auto)
    assert process(conn)["done"] == 0  # waiting out its delay

    conn.execute(
        "insert into decision (org_id, application_id, decision_type, reason_code_id, actor_kind,"
        " actor_user_id) values (%s,%s,'reject',(select id from reason_code where org_id = %s"
        " and category = 'rejection' and not requires_note order by code limit 1),'user',%s)",
        (auto["org"], auto["application"], auto["org"], auto["user"]),
    )
    make_due(conn, rule_id)
    assert process(conn) == {"done": 0, "skipped": 1, "cancelled": 0}
    [run] = runs(conn, rule_id)
    assert run["outcome"] == "The application is closed."


def test_a_missed_requirement_never_writes_to_the_candidate(conn, auto):
    rejects(
        conn,
        "insert into automation_rule (org_id, name, trigger, action, template_id)"
        " values (%s,'x','requirement_missed','email_candidate',%s)",
        (auto["org"], auto["template"]),
        "never emails the candidate",
    )
    rejects(
        conn,
        "insert into automation_rule (org_id, name, trigger, action, assignee, task_title)"
        " values (%s,'x','requirement_missed','follow_up_task','interviewer','Look')",
        (auto["org"],),
        "Choose who reviews it",
    )
