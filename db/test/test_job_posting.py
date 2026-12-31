"""Google for Jobs markup, built without a database."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ats.core.job_posting import Place, description_html, job_posting

POSTED = dt.datetime(2026, 9, 1, 9, 30, tzinfo=dt.UTC)


def posting(**overrides):
    fields = {
        "title": "Engineer",
        "body_md": "Build things.",
        "published_at": POSTED,
        "organization": "Acme",
        "reference": "ENG-1",
        "employment_type": "full_time",
        "is_remote": False,
        "places": [Place(city="London", region=None, country_code="GB")],
    }
    return job_posting(**{**fields, **overrides})


def test_on_site_job_carries_required_properties():
    markup = posting()
    assert markup is not None
    assert markup["@context"] == "https://schema.org/"
    assert markup["@type"] == "JobPosting"
    assert markup["title"] == "Engineer"
    assert markup["datePosted"] == "2026-09-01T09:30:00+00:00"
    assert markup["hiringOrganization"] == {"@type": "Organization", "name": "Acme"}
    assert markup["identifier"] == {"@type": "PropertyValue", "name": "Acme", "value": "ENG-1"}
    assert markup["employmentType"] == "FULL_TIME"
    assert markup["directApply"] is True
    assert markup["jobLocation"] == [
        {
            "@type": "Place",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "London",
                "addressCountry": "GB",
            },
        }
    ]
    assert "jobLocationType" not in markup
    assert "baseSalary" not in markup


def test_remote_job_names_countries_instead_of_an_office():
    markup = posting(
        is_remote=True,
        places=[
            Place(city=None, region=None, country_code="fr"),
            Place(city="Berlin", region=None, country_code="DE"),
            Place(city=None, region=None, country_code="FR"),
        ],
    )
    assert markup is not None
    assert markup["jobLocationType"] == "TELECOMMUTE"
    assert markup["applicantLocationRequirements"] == [
        {"@type": "Country", "name": "DE"},
        {"@type": "Country", "name": "FR"},
    ]
    assert "jobLocation" not in markup


def test_nothing_is_published_without_a_country_or_a_date():
    assert posting(places=[]) is None
    assert posting(places=[Place(city="London", region=None, country_code=None)]) is None
    assert posting(is_remote=True, places=[]) is None
    assert posting(published_at=None) is None
    assert posting(body_md="   ") is None


def test_places_without_a_country_are_left_out():
    markup = posting(
        places=[
            Place(city="Somewhere", region=None, country_code=None),
            Place(city="Leeds", region="England", country_code="GB"),
        ]
    )
    assert markup is not None
    assert [p["address"] for p in markup["jobLocation"]] == [
        {
            "@type": "PostalAddress",
            "addressLocality": "Leeds",
            "addressRegion": "England",
            "addressCountry": "GB",
        }
    ]


def test_pay_range_single_figure_and_incomplete_pay():
    ranged = posting(
        salary_min=Decimal("60000.00"),
        salary_max=Decimal("75000.50"),
        salary_currency="gbp",
        salary_interval="year",
    )
    assert ranged is not None
    assert ranged["baseSalary"] == {
        "@type": "MonetaryAmount",
        "currency": "GBP",
        "value": {
            "@type": "QuantitativeValue",
            "unitText": "YEAR",
            "minValue": 60000,
            "maxValue": 75000.5,
        },
    }

    single = posting(salary_max=25.0, salary_currency="EUR", salary_interval="hour")
    assert single is not None
    assert single["baseSalary"]["value"] == {
        "@type": "QuantitativeValue",
        "unitText": "HOUR",
        "value": 25,
    }

    assert "baseSalary" not in (posting(salary_min=100.0, salary_currency="EUR") or {})


def test_employment_types_use_google_vocabulary():
    assert (posting(employment_type="contract") or {})["employmentType"] == "CONTRACTOR"
    assert (posting(employment_type="internship") or {})["employmentType"] == "INTERN"
    assert (posting(employment_type="apprenticeship") or {})["employmentType"] == "OTHER"


def test_description_is_escaped_html_in_the_page_layout():
    body = "About <the> role & team\nsecond line\n\n\n  Apply </script> now  "
    assert description_html(body) == (
        "<p>About &lt;the&gt; role &amp; team<br>second line</p>"
        "<p>Apply &lt;/script&gt; now</p>"
    )


def test_description_keeps_the_postings_formatting():
    body = (
        "# About us\n"
        "We are **small** and *calm*.\n\n"
        "## What you'll do\n"
        "- Build **things**\n"
        "- Ship them\n\n"
        "### Steps\n"
        "1. Apply\n"
        "2) Talk to us\n\n"
        "Read [our blog](https://example.test/blog?a=1&b=2) or email first_last@example.test"
    )
    assert description_html(body) == (
        "<h2>About us</h2>"
        "<p>We are <strong>small</strong> and <em>calm</em>.</p>"
        "<h3>What you&#x27;ll do</h3>"
        "<ul><li>Build <strong>things</strong></li><li>Ship them</li></ul>"
        "<h4>Steps</h4>"
        "<ol><li>Apply</li><li>Talk to us</li></ol>"
        '<p>Read <a href="https://example.test/blog?a=1&amp;b=2">our blog</a>'
        " or email first_last@example.test</p>"
    )


def test_description_formatting_cannot_smuggle_markup_or_scripts():
    body = (
        "- **<img src=x onerror=alert(1)>**\n\n"
        "[click](javascript:alert(1)) and [ok](https://example.test/\"onmouseover=x)"
    )
    rendered = description_html(body)
    assert "<img" not in rendered
    assert '<a href="javascript' not in rendered
    assert "<li><strong>&lt;img src=x onerror=alert(1)&gt;</strong></li>" in rendered
    assert "[click](javascript:alert(1))" in rendered
    assert 'href="https://example.test/&quot;onmouseover=x"' in rendered
