"""Employee referrals over HTTP: submitting, following and reviewing them."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

from ats.core.auth import api_key_may

GRACE = {
    "first_name": "Grace",
    "last_name": "Hopper",
    "email": "Grace@Example.test",
    "phone": "+44 20 7946 0000",
    "linkedin_url": "linkedin.com/in/grace",
    "relationship": "Worked together at Remington Rand",
    "note": "Wrote the first compiler. Ask her about COBOL.",
    "candidate_agreed": True,
}


def sign_in(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def member(db, data, role, name):
    email = f"{name.lower()}@{data['slug']}.test"
    add_member(db, data["org"], role, email, full_name=name)
    return email


def refer(client, data, **overrides):
    return client.post("/api/referrals", json={**GRACE, "job_id": str(data["job"]), **overrides})


def stages(db, job):
    return [
        row["id"]
        for row in db.execute(
            "select id from job_stage where job_id=%s and not is_terminal order by position",
            (job,),
        ).fetchall()
    ]


def test_any_member_refers_and_follows_only_the_broad_outcome(http):
    client, db, data = http
    interviewer = member(db, data, "interviewer", "Ivy")
    sign_in(client, interviewer)

    jobs = client.get("/api/referrals/jobs")
    assert jobs.status_code == 200
    assert [j["job_id"] for j in jobs.json()] == [str(data["job"])]
    # Enough to know the role and pass it on: there is a public post for this one.
    listed = jobs.json()[0]
    assert listed["is_published"] is True and listed["employment_type"] == "full_time"
    assert listed["locations"] == [] and "opened_at" in listed

    assert refer(client, data, candidate_agreed=False).status_code == 422
    assert refer(client, data, linkedin_url="javascript:alert(1)").status_code == 422

    submitted = refer(client, data)
    assert submitted.status_code == 201, submitted.text
    assert submitted.json()["already_referred"] is False

    row = db.execute(
        """
        select r.candidate_id, r.application_id, r.candidate_agreed, cs.kind::text as source,
               a.status::text as status, d.actor_user_id, c.created_by
          from referral r
          join application a on a.id = r.application_id
          join candidate c on c.id = r.candidate_id
          left join candidate_source cs on cs.id = a.source_id
          join decision d on d.application_id = a.id and d.decision_type = 'apply'
         where r.job_id = %s
        """,
        (data["job"],),
    ).fetchone()
    assert row["source"] == "referral" and row["status"] == "active" and row["candidate_agreed"]
    assert row["actor_user_id"] == row["created_by"]
    contact = db.execute(
        "select (select email from candidate_email where candidate_id=%(c)s) as email,"
        " (select url from candidate_link where candidate_id=%(c)s) as link",
        {"c": row["candidate_id"]},
    ).fetchone()
    assert contact == {"email": "grace@example.test", "link": "https://linkedin.com/in/grace"}

    mine = client.get("/api/referrals/mine").json()
    assert [(m["candidate_name"], m["job_title"], m["progress"]) for m in mine] == [
        ("Grace Hopper", "Engineer", "submitted")
    ]
    # Referring is not a way to read the record.
    assert client.get(f"/api/candidates/{row['candidate_id']}/profile").status_code in (403, 404)
    assert client.get("/api/referrals").status_code == 403

    login(client, data)
    profile = client.get(f"/api/candidates/{row['candidate_id']}/profile").json()
    assert [(r["referred_by_name"], r["job_title"], r["note"]) for r in profile["referrals"]] == [
        ("Ivy", "Engineer", GRACE["note"])
    ]
    cards = client.get(f"/api/jobs/{data['job']}/board").json()["cards"]
    assert [c["referred"] for c in cards] == [True]
    first_stage = db.execute(
        "select name from job_stage where id=%s", (stages(db, data["job"])[0],)
    ).fetchone()["name"]
    received = client.get("/api/referrals").json()
    assert [(r["referred_by_name"], r["candidate_name"], r["stage_name"]) for r in received] == [
        ("Ivy", "Grace Hopper", first_stage)
    ]

    advance = client.post(
        f"/api/applications/{row['application_id']}/advance",
        json={"to_stage_id": str(stages(db, data["job"])[1])},
    )
    assert advance.status_code == 200, advance.text
    sign_in(client, interviewer)
    assert client.get("/api/referrals/mine").json()[0]["progress"] == "in_process"

    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{row['application_id']}/reject",
        json={"reason_code_id": str(reason), "note": "Not enough COBOL"},
    )
    assert rejected.status_code == 200, rejected.text
    sign_in(client, interviewer)
    followed = client.get("/api/referrals/mine").json()[0]
    assert followed["progress"] == "not_progressing"
    assert "COBOL" not in str(followed) and set(followed) == {
        "referral_id",
        "job_id",
        "job_title",
        "candidate_name",
        "submitted_at",
        "progress",
    }


def test_an_existing_person_is_matched_not_duplicated_or_edited(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    first = member(db, data, "limited", "Lin")
    second = member(db, data, "hiring_manager", "Hal")

    sign_in(client, first)
    person = {"first_name": "Augusta", "last_name": "Byron", "email": "ADA@example.test"}
    assert refer(client, data, **person).json()["already_referred"] is False
    assert refer(client, data, **person, note="Still keen").json()["already_referred"] is True
    assert client.get("/api/referrals/mine").json()[0]["candidate_name"] == "Augusta Byron"

    sign_in(client, second)
    assert refer(client, data, **person).status_code == 201

    counts = db.execute(
        """
        select (select count(*) from candidate where org_id=%(o)s) as candidates,
               (select count(*) from application where job_id=%(j)s) as applications,
               (select count(*) from referral where job_id=%(j)s) as referrals,
               (select count(distinct application_id) from referral where job_id=%(j)s) as linked,
               (select first_name from candidate where id=%(c)s) as first_name,
               (select note from referral r join app_user u on u.id = r.referred_by
                 where u.full_name = 'Lin') as note
        """,
        {"o": data["org"], "j": data["job"], "c": candidate},
    ).fetchone()
    assert counts == {
        "candidates": 1,
        "applications": 1,
        "referrals": 2,
        "linked": 1,
        "first_name": "Ada",
        "note": "Still keen",
    }


def test_closed_and_confidential_roles_refuse_referrals(http):
    client, db, data = http
    employee = member(db, data, "limited", "Lee")
    db.execute("update job set is_confidential = true where id=%s", (data["job"],))
    sign_in(client, employee)
    assert client.get("/api/referrals/jobs").json() == []
    assert refer(client, data).status_code == 409

    # Someone who can see the confidential role can refer to it.
    login(client, data)
    assert [j["job_id"] for j in client.get("/api/referrals/jobs").json()] == [str(data["job"])]

    db.execute("update job set status = 'closed' where id=%s", (data["job"],))
    assert client.get("/api/referrals/jobs").json() == []
    assert refer(client, data).status_code == 409
    assert (
        db.execute("select count(*) n from candidate where org_id=%s", (data["org"],)).fetchone()[
            "n"
        ]
        == 0
    )


def test_only_the_referrer_attaches_a_resume(http):
    client, db, data = http
    referrer = member(db, data, "interviewer", "Ren")
    other = member(db, data, "interviewer", "Oli")
    sign_in(client, referrer)
    referral = refer(client, data).json()["referral_id"]
    cv = ("grace.txt", b"Grace Hopper\ngrace@example.test\nCOBOL\n", "text/plain")

    sign_in(client, other)
    assert client.post(f"/api/referrals/{referral}/resume", files={"file": cv}).status_code == 404

    sign_in(client, referrer)
    refused = client.post(
        f"/api/referrals/{referral}/resume",
        files={"file": ("x.pdf", b"not a pdf", "application/pdf")},
    )
    assert refused.status_code == 415
    attached = client.post(f"/api/referrals/{referral}/resume", files={"file": cv})
    assert attached.status_code == 201, attached.text

    login(client, data)
    candidate = db.execute("select candidate_id from referral where id=%s", (referral,)).fetchone()[
        "candidate_id"
    ]
    documents = client.get(f"/api/candidates/{candidate}/profile").json()["documents"]
    assert [(d["filename"], d["kind"]) for d in documents] == [("grace.txt", "resume")]

    db.execute(
        "update referral set created_at = now() - interval '2 days' where id=%s", (referral,)
    )
    sign_in(client, referrer)
    late = client.post(
        f"/api/referrals/{referral}/resume",
        files={"file": ("b.txt", b"Grace\nlater\n", "text/plain")},
    )
    assert late.status_code == 409


def test_members_without_access_do_not_see_others_referrals(http):
    client, db, data = http
    sign_in(client, member(db, data, "limited", "Lou"))
    refer(client, data)
    sign_in(client, member(db, data, "recruiter", "Rae"))
    assert client.get("/api/referrals").json() == []
    assert client.get("/api/referrals/mine").json() == []
    assert (
        api_key_may("/api/referrals", "POST", read_only=False) is not None
        and api_key_may("/api/referrals/mine", "GET", read_only=True) is not None
    )


def test_an_access_export_names_the_referrer_and_erasure_removes_the_referral(http):
    client, db, data = http
    referrer = member(db, data, "interviewer", "Ida")
    sign_in(client, referrer)
    refer(client, data)

    login(client, data)
    candidate = db.execute(
        "select candidate_id from referral where job_id=%s", (data["job"],)
    ).fetchone()["candidate_id"]
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "grace@example.test", "kind": "access"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    exported = client.get(base + "/export")
    assert exported.status_code == 200, exported.text
    referrals = exported.json()["data"]["referrals"]
    assert [(r["referred_by"], r["job_title"], r["candidate_agreed"]) for r in referrals] == [
        ("Ida", "Engineer", True)
    ]
    assert exported.json()["data"]["emails"] == [
        {"email": "grace@example.test", "is_primary": True}
    ]

    erasure = client.post(
        "/api/privacy/requests", json={"subject_email": "grace@example.test", "kind": "erasure"}
    ).json()
    erase_base = f"/api/privacy/requests/{erasure['id']}"
    client.patch(erase_base, json={"candidate_id": str(candidate), "status": "in_progress"})
    erased = client.post(erase_base + "/erase", json={"confirm_email": "grace@example.test"})
    assert erased.status_code == 200, erased.text
    assert (
        db.execute(
            "select count(*) n from referral where candidate_id=%s", (candidate,)
        ).fetchone()["n"]
        == 0
    )

    sign_in(client, referrer)
    assert client.get("/api/referrals/mine").json() == []


def test_a_referral_leaves_a_follow_up_for_the_jobs_recruiter(http):
    """Nobody was told a referral had arrived (0086)."""
    client, db, data = http
    recruiter = add_member(db, data["org"], "recruiter", f"rae@{data['slug']}.test", "Rae")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,'recruiter')",
        (data["org"], data["job"], recruiter),
    )
    sign_in(client, member(db, data, "interviewer", "Ivy"))
    assert refer(client, data).status_code == 201

    tasks = db.execute(
        "select assignee_id, title from follow_up_task t join referral r"
        " on r.application_id = t.application_id where r.job_id = %s",
        (data["job"],),
    ).fetchall()
    assert [(t["assignee_id"], t["title"]) for t in tasks] == [
        (recruiter, "Review Ivy's referral: Grace Hopper")
    ]


def test_the_referrer_is_emailed_once_as_the_referral_moves_and_never_why(http):
    client, db, data = http
    interviewer = member(db, data, "interviewer", "Ivy")
    sign_in(client, interviewer)
    assert refer(client, data).status_code == 201
    application = db.execute(
        "select application_id from referral where job_id=%s", (data["job"],)
    ).fetchone()["application_id"]

    def told():
        db.execute("select referral_updates('https://ats.example.test', 200)")
        return [
            (row["subject"], row["body_text"])
            for row in db.execute(
                "select subject, body_text from system_email"
                " where purpose='referral_update' and to_address=%s order by created_at",
                (interviewer,),
            ).fetchall()
        ]

    # Submitted is no news.
    assert told() == []
    login(client, data)
    advance = client.post(
        f"/api/applications/{application}/advance",
        json={"to_stage_id": str(stages(db, data["job"])[1])},
    )
    assert advance.status_code == 200, advance.text
    emails = told()
    assert [subject for subject, _ in emails] == [
        "Your referral: Grace Hopper is being considered for Engineer"
    ]
    assert "https://ats.example.test/referrals" in emails[0][1]
    # Moving again within the process tells them nothing new.
    advance = client.post(
        f"/api/applications/{application}/advance",
        json={"to_stage_id": str(stages(db, data["job"])[2])},
    )
    assert advance.status_code == 200, advance.text
    assert len(told()) == 1

    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{application}/reject",
        json={"reason_code_id": str(reason), "note": "Not enough COBOL"},
    )
    assert rejected.status_code == 200, rejected.text
    emails = told()
    assert [subject for subject, _ in emails][1:] == [
        "Your referral: Grace Hopper is not going ahead for Engineer"
    ]
    assert "COBOL" not in emails[1][1] and "skills" not in emails[1][1].lower()
    assert len(told()) == 2


def test_no_referral_email_for_someone_who_switched_notifications_off(http):
    client, db, data = http
    interviewer = member(db, data, "interviewer", "Ivy")
    sign_in(client, interviewer)
    assert refer(client, data).status_code == 201
    db.execute("update app_user set email_notifications=false where email=%s", (interviewer,))
    application = db.execute(
        "select application_id from referral where job_id=%s", (data["job"],)
    ).fetchone()["application_id"]
    login(client, data)
    client.post(
        f"/api/applications/{application}/advance",
        json={"to_stage_id": str(stages(db, data["job"])[1])},
    )
    db.execute("select referral_updates('https://ats.example.test', 200)")
    db.execute("update app_user set email_notifications=true where email=%s", (interviewer,))
    db.execute("select referral_updates('https://ats.example.test', 200)")
    # Recorded while switched off, so switching back on sends no old news.
    sent = db.execute(
        "select subject from system_email where purpose='referral_update' and to_address=%s",
        (interviewer,),
    ).fetchall()
    assert sent == []


def test_the_hiring_team_reads_a_referral_resume_into_the_profile(http):
    """A referral's resume is stored unread (0047); the hiring team reads it on demand."""
    client, db, data = http
    referrer = member(db, data, "interviewer", "Ren")
    sign_in(client, referrer)
    referral = refer(client, data).json()["referral_id"]
    cv = (
        "grace.txt",
        b"Grace Hopper\ngrace@example.test\n\nExperience\nSenior Engineer, Remington Rand"
        b"\n2010 - 2020\n\nSkills\nCOBOL, Python\n",
        "text/plain",
    )
    assert client.post(f"/api/referrals/{referral}/resume", files={"file": cv}).status_code == 201
    candidate = db.execute(
        "select candidate_id from referral where id=%s", (referral,)
    ).fetchone()["candidate_id"]

    # The referrer cannot read it in: that writes profile rows they may not write.
    document = db.execute(
        "select id from document where candidate_id=%s", (candidate,)
    ).fetchone()["id"]
    url = f"/api/candidates/{candidate}/documents/{document}/read"
    assert client.post(url).status_code in (403, 404)

    login(client, data)
    [unread] = client.get(f"/api/candidates/{candidate}/profile").json()["documents"]
    assert unread["is_read"] is False
    read = client.post(url)
    assert read.status_code == 200, read.text
    assert read.json()["profile"]["latest_parse"] is not None
    [after] = read.json()["profile"]["documents"]
    assert after["is_read"] is True
    skills = {s["name"].lower() for s in read.json()["profile"]["skills"]}
    assert "python" in skills

    # Anything but a resume is refused.
    db.execute("update document set kind='other' where id=%s", (document,))
    assert client.post(url).status_code == 422
