"""Reading a CV on the profile: inline for PDFs and images, a download otherwise."""

from __future__ import annotations

from test_http import apply, login
from test_http import http as http


def uploaded(client, db, data):
    draft = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\nada@example.test\n", "text/plain")},
    )
    assert draft.status_code == 201, draft.text
    application = apply(client, data, draft.json()["draft_token"])
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    document = db.execute("select id from document where candidate_id=%s", (candidate,)).fetchone()[
        "id"
    ]
    return candidate, document


def test_a_pdf_opens_in_the_page_and_anything_else_downloads(http):
    client, db, data = http
    candidate, document = uploaded(client, db, data)
    login(client, data)
    url = f"/api/candidates/{candidate}/documents/{document}/download"

    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert profile["documents"][0]["mime_type"] == "text/plain"
    # Text could be read as HTML by a careless browser: it is never shown inline.
    text = client.get(url + "?inline=true")
    assert text.headers["content-disposition"].startswith("attachment;")
    assert text.headers["x-content-type-options"] == "nosniff"

    db.execute(
        "update document set mime_type='application/pdf', filename=%s where id=%s",
        ('Zoë Résumé "final".pdf', document),
    )
    shown = client.get(url + "?inline=true")
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "application/pdf"
    disposition = shown.headers["content-disposition"]
    assert disposition.startswith('inline; filename="Zo_ R_sum_ _final_.pdf"')
    assert "filename*=UTF-8''Zo%C3%AB%20R%C3%A9sum%C3%A9%20%22final%22.pdf" in disposition
    assert client.get(url).headers["content-disposition"].startswith("attachment;")


def test_a_merged_persons_documents_open_from_the_profile_they_were_merged_into(http):
    client, db, data = http
    ada, document = uploaded(client, db, data)
    login(client, data)
    ben = db.execute(
        "insert into candidate (org_id, first_name, last_name) values (%s,'Ben','Merged')"
        " returning id",
        (data["org"],),
    ).fetchone()["id"]
    merged = client.post(f"/api/candidates/{ben}/merge", json={"source_candidate_id": str(ada)})
    assert merged.status_code == 200, merged.text

    listed = client.get(f"/api/candidates/{ben}/profile").json()["documents"]
    assert [row["id"] for row in listed] == [str(document)]
    opened = client.get(f"/api/candidates/{ben}/documents/{document}/download")
    assert opened.status_code == 200, opened.text
    assert opened.content == b"Ada Lovelace\nada@example.test\n"
