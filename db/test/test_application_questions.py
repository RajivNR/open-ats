"""Application questions: managed per job, answered on the careers site, flagged not rejected."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def add(client, data, **question):
    response = client.post(f"/api/jobs/{data['job']}/questions", json=question)
    assert response.status_code == 201, response.text
    return response.json()


def ask_everything(client, data):
    """One question of each kind, three of them with requirements."""
    return {
        "authorized": add(
            client,
            data,
            prompt="Are you authorized to work in the UK?",
            kind="yes_no",
            is_required=True,
            required_answer="yes",
        ),
        "years": add(
            client,
            data,
            prompt="Years of Python experience",
            kind="number",
            is_required=True,
            minimum_number=3,
        ),
        "office": add(
            client,
            data,
            prompt="Which office suits you?",
            kind="single_choice",
            options=[{"label": "London", "accepted": True}, {"label": "Remote"}],
        ),
        "languages": add(
            client,
            data,
            prompt="Languages you use",
            kind="multiple_choice",
            options=[{"label": "Python"}, {"label": "Rust"}, {"label": "Go"}],
        ),
        "why": add(client, data, prompt="Why this role?", kind="long_text", is_required=True),
        "portfolio": add(client, data, prompt="Portfolio link", kind="short_text"),
    }


def option(question, label):
    return next(o["id"] for o in question["options"] if o["label"] == label)


def submit(client, data, answers, email="ada@example.test"):
    return client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": email,
            "consent_to_processing": True,
            "answers": answers,
        },
    )


def answers_for(q, *, authorized=True, years=5, office="London"):
    return [
        {"question_id": q["authorized"]["id"], "value": authorized},
        {"question_id": q["years"]["id"], "value": years},
        {"question_id": q["office"]["id"], "value": option(q["office"], office)},
        {
            "question_id": q["languages"]["id"],
            "value": [option(q["languages"], "Rust"), option(q["languages"], "Python")],
        },
        {"question_id": q["why"]["id"], "value": "  I like compilers.  "},
        {"question_id": q["portfolio"]["id"], "value": ""},
    ]


def test_questions_are_managed_in_order_with_their_requirements(http):
    client, _, data = http
    login(client, data)
    q = ask_everything(client, data)
    listed = client.get(f"/api/jobs/{data['job']}/questions").json()
    assert [row["prompt"] for row in listed][:2] == [
        "Are you authorized to work in the UK?",
        "Years of Python experience",
    ]
    assert listed[0]["required_answer"] == "yes"
    assert listed[1]["minimum_number"] == 3
    assert [o["accepted"] for o in q["office"]["options"]] == [True, False]

    order = [row["id"] for row in reversed(listed)]
    reordered = client.put(f"/api/jobs/{data['job']}/question-order", json={"question_ids": order})
    assert [row["id"] for row in reordered.json()] == order
    stale = client.put(f"/api/jobs/{data['job']}/question-order", json={"question_ids": order[1:]})
    assert stale.status_code == 409

    edited = client.put(
        f"/api/jobs/{data['job']}/questions/{q['office']['id']}",
        json={
            "prompt": "Which office suits you best?",
            "kind": "single_choice",
            "options": [
                {"id": option(q["office"], "London"), "label": "London (King's Cross)"},
                {"id": option(q["office"], "Remote"), "label": "Remote", "accepted": True},
                {"label": "Manchester", "accepted": True},
            ],
        },
    )
    assert edited.status_code == 200, edited.text
    kept = edited.json()["options"]
    assert kept[0]["id"] == option(q["office"], "London") and kept[0]["accepted"] is False
    assert kept[1]["id"] == option(q["office"], "Remote") and kept[1]["accepted"] is True
    assert kept[2]["id"] not in {o["id"] for o in q["office"]["options"]}


def test_malformed_questions_are_refused_with_a_reason(http):
    client, _, data = http
    login(client, data)
    url = f"/api/jobs/{data['job']}/questions"
    cases = [
        (
            {"prompt": "Pick", "kind": "single_choice", "options": [{"label": "Only"}]},
            "at least two",
        ),
        (
            {
                "prompt": "Pick",
                "kind": "single_choice",
                "options": [{"label": "A"}, {"label": "a"}],
            },
            "its own label",
        ),
        (
            {
                "prompt": "Pick",
                "kind": "multiple_choice",
                "options": [{"label": "A", "accepted": True}, {"label": "B"}],
            },
            "Only single-choice",
        ),
        (
            {
                "prompt": "Pick",
                "kind": "single_choice",
                "options": [{"label": "A", "accepted": True}, {"label": "B", "accepted": True}],
            },
            "leave the requirement off",
        ),
        ({"prompt": "Name", "kind": "short_text", "required_answer": "yes"}, "Only yes/no"),
        ({"prompt": "Name", "kind": "short_text", "minimum_number": 2}, "Only number"),
        ({"prompt": "Name", "kind": "short_text", "options": [{"label": "A"}]}, "Only choice"),
        ({"prompt": "   ", "kind": "short_text"}, "Write the question"),
    ]
    for body, reason in cases:
        response = client.post(url, json=body)
        assert response.status_code == 422, body
        assert reason in response.json()["detail"], response.text


def test_only_people_who_manage_the_job_change_its_questions(http):
    client, db, data = http
    login(client, data)
    question = add(client, data, prompt="Why?", kind="short_text")
    add_member(db, data["org"], "interviewer", "ivy@example.test")
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role)"
        " select %s,%s,id,'interviewer' from app_user where email='ivy@example.test'",
        (data["org"], data["job"]),
    )
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "ivy@example.test", "password": PASSWORD})
    assert len(client.get(f"/api/jobs/{data['job']}/questions").json()) == 1
    url = f"/api/jobs/{data['job']}/questions"
    assert client.post(url, json={"prompt": "Mine", "kind": "short_text"}).status_code == 403
    assert client.delete(f"{url}/{question['id']}").status_code == 403


def test_applicants_see_questions_but_not_requirements(http):
    client, _, data = http
    login(client, data)
    ask_everything(client, data)
    client.post("/api/auth/logout")
    detail = client.get(f"/api/careers/{data['slug']}/jobs/{data['job']}").json()
    assert len(detail["questions"]) == 6
    first = detail["questions"][0]
    assert first["prompt"] == "Are you authorized to work in the UK?" and first["is_required"]
    text = str(detail["questions"])
    assert "accepted" not in text and "required_answer" not in text and "minimum" not in text


def test_an_application_needs_its_required_answers_and_valid_choices(http):
    client, db, data = http
    login(client, data)
    q = ask_everything(client, data)
    client.post("/api/auth/logout")

    missing = [a for a in answers_for(q) if a["question_id"] != q["why"]["id"]]
    refused = submit(client, data, missing)
    assert refused.status_code == 422
    assert refused.json()["detail"] == 'Answer the question "Why this role?".'
    assert (
        db.execute(
            "select count(*) as n from application where job_id=%s", (data["job"],)
        ).fetchone()["n"]
        == 0
    )

    bad_choice = answers_for(q)
    bad_choice[2]["value"] = "not-an-option"
    assert submit(client, data, bad_choice).status_code == 422
    wrong_type = answers_for(q)
    wrong_type[1]["value"] = "five"
    assert "with a number" in submit(client, data, wrong_type).json()["detail"]
    unknown = [*answers_for(q), {"question_id": str(data["job"]), "value": "x"}]
    assert "no longer asked" in submit(client, data, unknown).json()["detail"]
    assert (
        db.execute(
            "select count(*) as n from application where job_id=%s", (data["job"],)
        ).fetchone()["n"]
        == 0
    )


def test_answers_are_kept_as_asked_and_missed_requirements_are_flagged(http):
    client, db, data = http
    login(client, data)
    q = ask_everything(client, data)
    client.post("/api/auth/logout")

    applied = submit(client, data, answers_for(q, authorized=False, years=2, office="London"))
    assert applied.status_code == 200, applied.text
    application = applied.json()["application_id"]
    row = db.execute(
        "select candidate_id, status::text as status from application where id=%s", (application,)
    ).fetchone()
    assert row["status"] == "active"

    login(client, data)
    # Rewording afterwards does not change what Ada was asked.
    client.put(
        f"/api/jobs/{data['job']}/questions/{q['why']['id']}",
        json={"prompt": "What draws you to this role?", "kind": "long_text", "is_required": True},
    )
    profile = client.get(f"/api/candidates/{row['candidate_id']}/profile").json()
    app_row = profile["applications"][0]
    answers = {a["prompt"]: a for a in app_row["answers"]}
    assert [a["prompt"] for a in app_row["answers"]][0] == "Are you authorized to work in the UK?"
    assert answers["Are you authorized to work in the UK?"]["value"] is False
    assert answers["Are you authorized to work in the UK?"]["meets_requirement"] is False
    assert answers["Years of Python experience"]["meets_requirement"] is False
    assert answers["Which office suits you?"] == {
        **answers["Which office suits you?"],
        "value": "London",
        "meets_requirement": True,
    }
    assert answers["Languages you use"]["value"] == ["Python", "Rust"]
    assert answers["Languages you use"]["meets_requirement"] is None
    assert answers["Why this role?"]["value"] == "I like compilers."
    assert "Portfolio link" not in answers
    assert app_row["unmet_requirements"] == 2

    card = client.get(f"/api/jobs/{data['job']}/board").json()["cards"][0]
    assert card["unmet_requirements"] == 2
    listed = client.get(f"/api/jobs/{data['job']}/applications").json()[0]
    assert listed["unmet_requirements"] == 2

    # Applying again to the same role replaces the answers on the same application.
    client.post("/api/auth/logout")
    again = submit(client, data, answers_for(q))
    assert again.json()["application_id"] == application
    login(client, data)
    profile = client.get(f"/api/candidates/{row['candidate_id']}/profile").json()
    assert profile["applications"][0]["unmet_requirements"] == 0
    reworded = next(a for a in profile["applications"][0]["answers"] if a["kind"] == "long_text")
    assert reworded["prompt"] == "What draws you to this role?"


def test_answered_questions_are_retired_not_deleted(http):
    client, db, data = http
    login(client, data)
    q = ask_everything(client, data)
    unused = add(client, data, prompt="Anything else?", kind="short_text")
    client.post("/api/auth/logout")
    assert submit(client, data, answers_for(q)).status_code == 200

    login(client, data)
    base = f"/api/jobs/{data['job']}/questions"
    kind_change = client.put(
        f"{base}/{q['portfolio']['id']}", json={"prompt": "Portfolio", "kind": "long_text"}
    )
    assert kind_change.status_code == 200  # never answered: Ada left it blank
    changed = client.put(f"{base}/{q['why']['id']}", json={"prompt": "Why?", "kind": "short_text"})
    assert changed.status_code == 409

    assert client.delete(f"{base}/{unused['id']}").json() == {"status": "deleted"}
    assert client.delete(f"{base}/{q['why']['id']}").json() == {"status": "retired"}
    assert client.delete(f"{base}/{q['why']['id']}").status_code == 404
    assert q["why"]["id"] not in {row["id"] for row in client.get(base).json()}
    public = client.get(f"/api/careers/{data['slug']}/jobs/{data['job']}").json()
    assert q["why"]["id"] not in {row["id"] for row in public["questions"]}
    kept = db.execute(
        "select count(*) as n from application_answer where question_id=%s", (q["why"]["id"],)
    ).fetchone()
    assert kept["n"] == 1


def test_answers_are_exported_and_erased_with_the_person(http):
    client, db, data = http
    login(client, data)
    q = ask_everything(client, data)
    client.post("/api/auth/logout")
    application = submit(client, data, answers_for(q, years=1)).json()["application_id"]
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    login(client, data)
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "access"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    exported = client.get(base + "/export").json()["data"]["application_answers"]
    years = next(a for a in exported if a["question"] == "Years of Python experience")
    assert years["answer"] == 1 and years["meets_requirement"] is False
    assert years["job_title"] == "Engineer"

    erasure = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "erasure"}
    ).json()
    erase = f"/api/privacy/requests/{erasure['id']}"
    client.patch(erase, json={"candidate_id": str(candidate), "status": "verifying"})
    erased = client.post(erase + "/erase", json={"confirm_email": "ada@example.test"})
    assert erased.status_code == 200, erased.text
    remaining = db.execute(
        "select count(*) as n from application_answer where application_id=%s", (application,)
    ).fetchone()
    assert remaining["n"] == 0


def test_several_questions_are_added_together_or_not_at_all(http):
    client, db, data = http
    login(client, data)
    add(client, data, prompt="Already asked", kind="short_text")
    url = f"/api/jobs/{data['job']}/questions/batch"

    added = client.post(
        url,
        json={
            "questions": [
                {"prompt": "Notice period?", "kind": "short_text"},
                {"prompt": "Right to work?", "kind": "yes_no", "is_required": True},
                {
                    "prompt": "How did you hear about us?",
                    "kind": "single_choice",
                    "options": [{"label": "Referral"}, {"label": "Job board"}],
                },
            ]
        },
    )
    assert added.status_code == 201, added.text
    listed = added.json()
    assert [row["prompt"] for row in listed] == [
        "Already asked",
        "Notice period?",
        "Right to work?",
        "How did you hear about us?",
    ]
    assert [row["position"] for row in listed] == [0, 1, 2, 3]

    # One bad question refuses the whole batch, with the reason, and adds nothing.
    refused = client.post(
        url,
        json={
            "questions": [
                {"prompt": "Fine", "kind": "short_text"},
                {"prompt": "Pick", "kind": "single_choice", "options": [{"label": "Only"}]},
            ]
        },
    )
    assert refused.status_code == 422
    assert "at least two" in refused.json()["detail"]
    assert len(client.get(f"/api/jobs/{data['job']}/questions").json()) == 4

    # The per-job limit counts the questions already there.
    too_many = client.post(
        url, json={"questions": [{"prompt": f"Q{i}", "kind": "short_text"} for i in range(27)]}
    )
    assert too_many.status_code == 422
    assert "at most 30" in too_many.json()["detail"]

    add_member(db, data["org"], "interviewer", "ian.batch@example.test")
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "ian.batch@example.test", "password": PASSWORD})
    blocked = client.post(url, json={"questions": [{"prompt": "Mine", "kind": "short_text"}]})
    assert blocked.status_code in (403, 404)


# ---------------------------------------------------------------------------
# The library shared across jobs (migration 0065)
# ---------------------------------------------------------------------------

LIBRARY = "/api/application-question-library"


def share(client, **question):
    response = client.post(LIBRARY, json=question)
    assert response.status_code == 201, response.text
    return response.json()


def second_job(client, data, title="Second role"):
    response = client.post(
        "/api/jobs",
        json={
            "title": title,
            "reference": f"REF-{title.replace(' ', '-')}",
            "employment_type": "full_time",
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["job_id"]


def test_a_library_question_is_copied_into_a_job_and_stays_that_job_s_own(http):
    client, db, data = http
    login(client, data)
    shared = share(
        client,
        prompt="Do you have the right to work in the UK?",
        kind="yes_no",
        is_required=True,
        required_answer="yes",
    )
    assert shared["used_by_jobs"] == 0 and shared["required_answer"] == "yes"

    copied = client.post(
        f"/api/jobs/{data['job']}/questions/from-library",
        json={"library_question_ids": [shared["id"]]},
    )
    assert copied.status_code == 201, copied.text
    [question] = copied.json()
    assert question["prompt"] == shared["prompt"] and question["from_library"] is True
    assert question["required_answer"] == "yes" and question["is_required"] is True
    assert client.get(LIBRARY).json()[0]["used_by_jobs"] == 1

    # The job's copy is its own: editing it leaves the library alone.
    edited = client.put(
        f"/api/jobs/{data['job']}/questions/{question['id']}",
        json={"prompt": "Right to work in the UK?", "kind": "yes_no", "is_required": False},
    )
    assert edited.status_code == 200, edited.text
    assert client.get(LIBRARY).json()[0]["prompt"] == "Do you have the right to work in the UK?"

    # And editing the library leaves the job's copy alone.
    reworded = client.put(
        f"{LIBRARY}/{shared['id']}",
        json={
            "prompt": "Are you eligible to work in the UK?",
            "kind": "yes_no",
            "is_required": True,
        },
    )
    assert reworded.status_code == 200, reworded.text
    [asked] = client.get(f"/api/jobs/{data['job']}/questions").json()
    assert asked["prompt"] == "Right to work in the UK?" and asked["is_required"] is False


def test_a_job_does_not_take_the_same_library_question_twice(http):
    client, db, data = http
    login(client, data)
    shared = share(client, prompt="What is your notice period?", kind="short_text")
    body = {"library_question_ids": [shared["id"]]}
    first = client.post(f"/api/jobs/{data['job']}/questions/from-library", json=body)
    assert len(first.json()) == 1
    again = client.post(f"/api/jobs/{data['job']}/questions/from-library", json=body)
    assert again.status_code == 201 and len(again.json()) == 1

    # A question that has left the library cannot be copied at all.
    assert client.delete(f"{LIBRARY}/{shared['id']}").json() == {"status": "retired"}
    gone = client.post(f"/api/jobs/{data['job']}/questions/from-library", json=body)
    assert gone.status_code == 404
    # The copy already asked is untouched by the removal.
    assert len(client.get(f"/api/jobs/{data['job']}/questions").json()) == 1


def test_two_jobs_ask_the_same_shared_question_independently(http):
    client, db, data = http
    login(client, data)
    shared = share(client, prompt="Where are you based?", kind="short_text")
    other = second_job(client, data)
    for job in (data["job"], other):
        copied = client.post(
            f"/api/jobs/{job}/questions/from-library", json={"library_question_ids": [shared["id"]]}
        )
        assert copied.status_code == 201, copied.text
    assert client.get(LIBRARY).json()[0]["used_by_jobs"] == 2

    # One job editing its copy changes nothing on the other.
    [mine] = client.get(f"/api/jobs/{data['job']}/questions").json()
    client.put(
        f"/api/jobs/{data['job']}/questions/{mine['id']}",
        json={"prompt": "Which city are you in?", "kind": "short_text"},
    )
    assert client.get(f"/api/jobs/{other}/questions").json()[0]["prompt"] == "Where are you based?"


def test_the_library_is_curated_by_administrators_and_read_by_everyone(http):
    client, db, data = http
    login(client, data)
    shared = share(client, prompt="Do you need visa sponsorship?", kind="yes_no")
    duplicate = client.post(
        LIBRARY, json={"prompt": " do you NEED visa sponsorship? ", "kind": "yes_no"}
    )
    assert duplicate.status_code == 409

    recruiter = f"rex-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", recruiter)
    client.post("/api/auth/logout")
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": recruiter, "password": PASSWORD})
    # A recruiter copies from it but does not curate it.
    assert [q["id"] for q in client.get(LIBRARY).json()] == [shared["id"]]
    assert client.post(LIBRARY, json={"prompt": "Mine", "kind": "short_text"}).status_code == 403
    assert client.put(
        f"{LIBRARY}/{shared['id']}", json={"prompt": "Changed", "kind": "yes_no"}
    ).status_code == 403
    assert client.delete(f"{LIBRARY}/{shared['id']}").status_code == 403


def test_a_job_s_own_question_is_saved_into_the_library(http):
    client, db, data = http
    login(client, data)
    question = add(client, data, prompt="Which office suits you?", kind="single_choice",
                   options=[{"label": "London", "accepted": True}, {"label": "Remote"}])
    saved = client.post(f"/api/jobs/{data['job']}/questions/{question['id']}/to-library")
    assert saved.status_code == 201, saved.text
    assert saved.json()["prompt"] == "Which office suits you?"
    assert [o["label"] for o in saved.json()["options"]] == ["London", "Remote"]
    assert saved.json()["required_answer"] is None
    assert [o["accepted"] for o in saved.json()["options"]] == [True, False]
    assert saved.json()["used_by_jobs"] == 1

    # The job's question now says where it came from, and is not saved twice.
    [asked] = [q for q in client.get(f"/api/jobs/{data['job']}/questions").json()
               if q["id"] == question["id"]]
    assert asked["from_library"] is True
    assert client.post(
        f"/api/jobs/{data['job']}/questions/{question['id']}/to-library"
    ).status_code == 409


def test_answers_are_unaffected_by_what_the_library_does_later(http):
    client, db, data = http
    login(client, data)
    shared = share(client, prompt="Are you authorized to work in the UK?", kind="yes_no",
                   is_required=True, required_answer="yes")
    client.post(f"/api/jobs/{data['job']}/questions/from-library",
                json={"library_question_ids": [shared["id"]]})
    [question] = client.get(f"/api/jobs/{data['job']}/questions").json()

    client.post("/api/auth/logout")
    client.cookies.clear()
    applied = submit(client, data, [{"question_id": question["id"], "value": False}])
    assert applied.status_code == 200, applied.text

    login(client, data)
    client.put(f"{LIBRARY}/{shared['id']}",
               json={"prompt": "Different wording entirely", "kind": "yes_no"})
    answer = db.execute(
        "select prompt, meets_requirement from application_answer where question_id = %s",
        (question["id"],),
    ).fetchone()
    assert answer["prompt"] == "Are you authorized to work in the UK?"
    assert answer["meets_requirement"] is False


def test_a_retired_library_question_can_be_put_back(http):
    client, db, data = http
    login(client, data)
    shared = share(client, prompt="Can you start within a month?", kind="yes_no")
    copied = client.post(
        f"/api/jobs/{data['job']}/questions/from-library",
        json={"library_question_ids": [shared["id"]]},
    )
    assert copied.status_code == 201, copied.text
    assert client.delete(f"{LIBRARY}/{shared['id']}").json() == {"status": "retired"}
    assert client.get(LIBRARY).json() == []
    [kept] = client.get(f"{LIBRARY}?include_retired=true").json()
    assert kept["id"] == shared["id"] and kept["retired_at"] is not None

    # A live question with the same wording keeps it from coming back twice.
    again = share(client, prompt="can you start within a month?", kind="yes_no")
    clash = client.post(f"{LIBRARY}/{shared['id']}/restore")
    assert clash.status_code == 409
    assert client.delete(f"{LIBRARY}/{again['id']}").json() == {"status": "deleted"}

    back = client.post(f"{LIBRARY}/{shared['id']}/restore")
    assert back.status_code == 200, back.text
    assert back.json()["retired_at"] is None and back.json()["used_by_jobs"] == 1
    assert client.post(f"{LIBRARY}/{shared['id']}/restore").status_code == 404
