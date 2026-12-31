"""The question bank over HTTP: curation, kits, dividing a panel, recording notes."""

from __future__ import annotations

import uuid

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def sign_in(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def ask(client, prompt="Describe a system you designed.", **fields):
    response = client.post(
        "/api/settings/question-bank/questions", json={"prompt": prompt, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def make_kit(client, name="Backend phone screen", question_ids=()):
    response = client.post(
        "/api/settings/question-bank/kits",
        json={"name": name, "question_ids": list(question_ids)},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def stage_of(db, data):
    return db.execute(
        "select id from job_stage where job_id=%s order by position limit 1", (data["job"],)
    ).fetchone()["id"]


def interview_for(db, data, application_id, stage_id=None):
    return db.execute(
        "insert into interview(org_id,application_id,job_stage_id,kind,title)"
        " values(%s,%s,%s,'technical','System design') returning id",
        (data["org"], application_id, stage_id or stage_of(db, data)),
    ).fetchone()["id"]


def scorecard_for(db, data, application_id, user_id):
    template = db.execute(
        "select id from scorecard_template where org_id=%s limit 1", (data["org"],)
    ).fetchone()["id"]
    return db.execute(
        "insert into scorecard(org_id,application_id,template_id,submitted_by)"
        " values(%s,%s,%s,%s) returning id",
        (data["org"], application_id, template, user_id),
    ).fetchone()["id"]


# ---------------------------------------------------------------------------
# Curating the bank
# ---------------------------------------------------------------------------


def test_a_question_is_created_with_its_guidance_and_tags(http):
    client, db, data = http
    login(client, data)

    question = ask(
        client,
        prompt="Tell me about a production incident.",
        guidance="Listen for what they changed afterwards.",
        tags=["ownership", "incident response"],
    )

    listed = client.get("/api/settings/question-bank").json()
    row = next(q for q in listed["questions"] if q["id"] == question)
    assert row["guidance"] == "Listen for what they changed afterwards."
    assert row["tags"] == ["ownership", "incident response"]
    assert row["asked"] is False


def test_duplicate_and_blank_tags_are_dropped(http):
    client, db, data = http
    login(client, data)

    question = ask(client, tags=["Python", "  ", "python", "rust "])

    listed = client.get("/api/settings/question-bank").json()
    row = next(q for q in listed["questions"] if q["id"] == question)
    assert row["tags"] == ["Python", "rust"]


def test_only_an_administrator_curates_the_bank(http):
    client, db, data = http
    email = uuid.uuid4().hex + "@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in(client, email)

    refused = client.post(
        "/api/settings/question-bank/questions", json={"prompt": "Improvised question"}
    )
    assert refused.status_code == 403, refused.text
    assert client.get("/api/settings/question-bank").status_code == 403


def test_a_question_may_name_the_criterion_it_scores(http):
    client, db, data = http
    login(client, data)
    attribute = db.execute(
        "select id from scorecard_attribute where org_id=%s order by position limit 1",
        (data["org"],),
    ).fetchone()["id"]

    question = ask(client, attribute_id=str(attribute))

    listed = client.get("/api/settings/question-bank").json()
    row = next(q for q in listed["questions"] if q["id"] == question)
    assert row["attribute_name"]
    assert row["template_name"]


def test_an_unknown_criterion_is_refused(http):
    client, db, data = http
    login(client, data)

    response = client.post(
        "/api/settings/question-bank/questions",
        json={"prompt": "Anything", "attribute_id": str(uuid.uuid4())},
    )
    assert response.status_code == 404, response.text


def test_a_blank_prompt_is_refused(http):
    client, db, data = http
    login(client, data)

    refused = client.post("/api/settings/question-bank/questions", json={"prompt": "   "})
    assert refused.status_code == 422, refused.text


# ---------------------------------------------------------------------------
# Retiring rather than deleting
# ---------------------------------------------------------------------------


def test_an_unused_question_is_deleted_outright(http):
    client, db, data = http
    login(client, data)
    question = ask(client, prompt="A question nobody ever asked")

    assert client.delete(f"/api/settings/question-bank/questions/{question}").status_code == 204
    listed = client.get("/api/settings/question-bank").json()
    assert all(q["id"] != question for q in listed["questions"])


def test_a_question_that_has_been_asked_is_retired_not_deleted(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    application = apply(client, data)
    card = scorecard_for(db, data, application, data["user"])
    saved = client.put(
        f"/api/interviews/scorecards/{card}/questions/{question}",
        json={"note": "Walked through a sharded queue."},
    )
    assert saved.status_code == 200, saved.text

    refused = client.delete(f"/api/settings/question-bank/questions/{question}")
    assert refused.status_code == 409
    assert "retire it" in refused.json()["detail"]

    done = client.post(f"/api/settings/question-bank/questions/{question}/retire")
    assert done.status_code == 200, done.text
    listed = client.get("/api/settings/question-bank").json()
    row = next(q for q in listed["questions"] if q["id"] == question)
    assert row["retired_at"] and row["asked"] is True


def test_a_question_inside_a_kit_cannot_be_deleted(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    make_kit(client, question_ids=[question])

    refused = client.delete(f"/api/settings/question-bank/questions/{question}")
    assert refused.status_code == 409
    assert "kit" in refused.json()["detail"]


def test_a_retired_question_can_be_restored(http):
    client, db, data = http
    login(client, data)
    question = ask(client)

    client.post(f"/api/settings/question-bank/questions/{question}/retire")
    done = client.post(f"/api/settings/question-bank/questions/{question}/restore")
    assert done.status_code == 200, done.text

    listed = client.get("/api/settings/question-bank").json()
    assert next(q for q in listed["questions"] if q["id"] == question)["retired_at"] is None


def test_a_retired_question_is_not_editable(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    client.post(f"/api/settings/question-bank/questions/{question}/retire")

    refused = client.put(
        f"/api/settings/question-bank/questions/{question}", json={"prompt": "Reworded"}
    )
    assert refused.status_code == 404


# ---------------------------------------------------------------------------
# Kits
# ---------------------------------------------------------------------------


def test_a_kit_keeps_the_order_it_was_given(http):
    client, db, data = http
    login(client, data)
    first = ask(client, prompt="One")
    second = ask(client, prompt="Two")
    third = ask(client, prompt="Three")

    kit = make_kit(client, question_ids=[third, first, second])

    listed = client.get("/api/settings/question-bank").json()
    row = next(k for k in listed["kits"] if k["id"] == kit)
    assert [q["prompt"] for q in row["questions"]] == ["Three", "One", "Two"]
    assert row["size"] == 3


def test_a_kit_name_is_unique(http):
    client, db, data = http
    login(client, data)
    make_kit(client, "Backend phone screen")

    response = client.post(
        "/api/settings/question-bank/kits",
        json={"name": "Backend phone screen", "question_ids": []},
    )
    assert response.status_code == 409


def test_a_kit_refuses_the_same_question_twice(http):
    client, db, data = http
    login(client, data)
    question = ask(client)

    response = client.post(
        "/api/settings/question-bank/kits",
        json={"name": "Doubled", "question_ids": [question, question]},
    )
    assert response.status_code == 422


def test_a_kit_refuses_a_retired_question(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    client.post(f"/api/settings/question-bank/questions/{question}/retire")

    response = client.post(
        "/api/settings/question-bank/kits",
        json={"name": "Stale", "question_ids": [question]},
    )
    assert response.status_code == 404


def test_a_kit_attached_to_a_stage_cannot_be_deleted(http):
    client, db, data = http
    login(client, data)
    kit = make_kit(client, question_ids=[ask(client)])
    stage = stage_of(db, data)

    assert client.put(
        f"/api/settings/question-bank/stages/{stage}", json={"set_id": kit}
    ).status_code == 200

    # The bank lists the stage with the kit it now asks.
    listed = {row["id"]: row for row in client.get("/api/settings/question-bank").json()["stages"]}
    assert listed[str(stage)]["set_id"] == kit
    assert listed[str(stage)]["job_title"]

    refused = client.delete(f"/api/settings/question-bank/kits/{kit}")
    assert refused.status_code == 409

    # Detaching frees it.
    client.put(f"/api/settings/question-bank/stages/{stage}", json={"set_id": None})
    assert client.delete(f"/api/settings/question-bank/kits/{kit}").status_code == 204


# ---------------------------------------------------------------------------
# What this panel asks
# ---------------------------------------------------------------------------


def test_the_stage_kit_is_suggested_for_its_interview(http):
    client, db, data = http
    login(client, data)
    question = ask(client, prompt="Describe a system you designed.")
    stage = stage_of(db, data)
    client.put(
        f"/api/settings/question-bank/stages/{stage}",
        json={"set_id": make_kit(client, question_ids=[question])},
    )
    interview = interview_for(db, data, apply(client, data), stage)

    body = client.get(f"/api/interviews/{interview}/questions").json()
    assert [q["prompt"] for q in body["suggested"]] == ["Describe a system you designed."]
    assert body["assigned"] == []


def test_a_retired_question_drops_out_of_the_suggestion(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    stage = stage_of(db, data)
    client.put(
        f"/api/settings/question-bank/stages/{stage}",
        json={"set_id": make_kit(client, question_ids=[question])},
    )
    interview = interview_for(db, data, apply(client, data), stage)
    client.post(f"/api/settings/question-bank/questions/{question}/retire")

    body = client.get(f"/api/interviews/{interview}/questions").json()
    assert body["suggested"] == []


def test_a_question_belongs_to_one_interviewer(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    interview = interview_for(db, data, apply(client, data))

    refused = client.put(
        f"/api/interviews/{interview}/questions",
        json={
            "assignments": [
                {"question_id": question, "assigned_to": None},
                {"question_id": question, "assigned_to": None},
            ]
        },
    )
    assert refused.status_code == 422


def test_questions_are_divided_across_the_panel(http):
    client, db, data = http
    login(client, data)
    first = ask(client, prompt="One")
    second = ask(client, prompt="Two")
    interview = interview_for(db, data, apply(client, data))
    email = uuid.uuid4().hex + "@example.test"
    interviewer = add_member(db, data["org"], "interviewer", email, "Ivy Interviewer")
    db.execute(
        "insert into interview_participant(org_id,interview_id,user_id,role)"
        " values(%s,%s,%s,'interviewer')",
        (data["org"], interview, interviewer),
    )

    saved = client.put(
        f"/api/interviews/{interview}/questions",
        json={
            "assignments": [
                {"question_id": first, "assigned_to": str(interviewer)},
                {"question_id": second, "assigned_to": None},
            ]
        },
    )
    assert saved.status_code == 200, saved.text

    body = client.get(f"/api/interviews/{interview}/questions").json()
    by_prompt = {q["prompt"]: q for q in body["assigned"]}
    assert by_prompt["One"]["assigned_to_name"] == "Ivy Interviewer"
    assert by_prompt["Two"]["assigned_to"] is None
    assert [p["full_name"] for p in body["panel"]] == ["Ivy Interviewer"]


def test_a_question_cannot_be_given_to_someone_off_the_panel(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    interview = interview_for(db, data, apply(client, data))
    outsider = add_member(db, data["org"], "interviewer", uuid.uuid4().hex + "@example.test")

    refused = client.put(
        f"/api/interviews/{interview}/questions",
        json={"assignments": [{"question_id": question, "assigned_to": str(outsider)}]},
    )
    assert refused.status_code == 404


def test_an_interviewer_reads_the_plan_but_cannot_change_it(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    interview = interview_for(db, data, apply(client, data))
    email = uuid.uuid4().hex + "@example.test"
    interviewer = add_member(db, data["org"], "interviewer", email, "Ivy Interviewer")
    # Being booked puts her on the job's team as an interviewer (0084).
    db.execute(
        "insert into interview_participant(org_id,interview_id,user_id,role)"
        " values(%s,%s,%s,'interviewer')",
        (data["org"], interview, interviewer),
    )
    client.put(
        f"/api/interviews/{interview}/questions",
        json={"assignments": [{"question_id": question, "assigned_to": str(interviewer)}]},
    )

    sign_in(client, email)
    assert client.get(f"/api/interviews/{interview}/questions").status_code == 200
    refused = client.put(
        f"/api/interviews/{interview}/questions", json={"assignments": []}
    )
    assert refused.status_code == 404


# ---------------------------------------------------------------------------
# What the candidate said
# ---------------------------------------------------------------------------


def test_a_note_is_recorded_and_revised_by_its_author(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    card = scorecard_for(db, data, apply(client, data), data["user"])

    client.put(
        f"/api/interviews/scorecards/{card}/questions/{question}",
        json={"note": "Walked through a sharded queue."},
    )
    client.put(
        f"/api/interviews/scorecards/{card}/questions/{question}",
        json={"note": "Walked through a sharded queue, then its failure modes."},
    )

    body = client.get(f"/api/interviews/scorecards/{card}/questions").json()
    assert len(body["notes"]) == 1
    assert body["notes"][0]["note"].endswith("then its failure modes.")


def test_a_note_is_refused_on_a_colleagues_scorecard(http):
    client, db, data = http
    login(client, data)
    question = ask(client)
    application = apply(client, data)
    email = uuid.uuid4().hex + "@example.test"
    colleague = add_member(db, data["org"], "recruiter", email)
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'recruiter')",
        (data["org"], data["job"], colleague),
    )
    card = scorecard_for(db, data, application, colleague)

    refused = client.put(
        f"/api/interviews/scorecards/{card}/questions/{question}",
        json={"note": "Sounded fine to me."},
    )
    assert refused.status_code == 404


def test_a_note_keeps_the_question_as_it_was_asked(http):
    client, db, data = http
    login(client, data)
    question = ask(client, prompt="Describe a system you designed.")
    card = scorecard_for(db, data, apply(client, data), data["user"])
    client.put(
        f"/api/interviews/scorecards/{card}/questions/{question}",
        json={"note": "Walked through a sharded queue."},
    )

    client.put(
        f"/api/settings/question-bank/questions/{question}",
        json={"prompt": "Describe a system you scaled."},
    )

    body = client.get(f"/api/interviews/scorecards/{card}/questions").json()
    assert body["notes"][0]["prompt"] == "Describe a system you designed."
