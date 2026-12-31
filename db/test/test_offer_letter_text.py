"""Filling an offer letter's wording from the offer's terms."""

from __future__ import annotations

from decimal import Decimal

from ats.core.offer_letters import LetterFacts, fill

TEMPLATE = (
    "Dear {{candidate_first_name}},\n"
    "Your base salary will be {{base_salary}} per {{pay_interval}}.\n"
    "Bonus: {{bonus}}\n"
    "Equity: {{equity}}\n"
    "Start date: {{start_date}}"
)


def facts(bonus=None, equity=None):
    return LetterFacts(
        candidate_first_name="Tom", candidate_full_name="Tom Referral",
        job_title="Platform Engineer", organization_name="Dev Co",
        base_salary=Decimal("95000"), currency="EUR", pay_interval="year",
        bonus=bonus, equity=equity, start_date=None, expires_at=None, sender_name="Riley",
    )


def test_a_bonus_or_equity_the_offer_lacks_is_left_out_not_written_as_none():
    assert fill(TEMPLATE, facts()) == (
        "Dear Tom,\n"
        "Your base salary will be EUR 95,000 per year.\n"
        "Start date: To be agreed"
    )


def test_a_bonus_and_equity_the_offer_has_are_written():
    letter = fill(TEMPLATE, facts(bonus=Decimal("5000"), equity="1,000 options"))
    assert "Bonus: EUR 5,000\nEquity: 1,000 options\n" in letter
