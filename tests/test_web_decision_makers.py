from types import SimpleNamespace

import pytest

from src import web_decision_makers as web


COMPANY = {"company": "Air Cooled Solutions", "website": "https://aircooledsolutions.com/"}
PERSON = {"website": COMPANY["website"], "name": "Billy Weinreich", "role": "Owner",
          "source_url": "https://aircooledsolutions.com/team",
          "evidence_quote": "Billy Weinreich - Owner"}


def lookup(person=None, url=None, html=None):
    person = PERSON if person is None else person
    url = person["source_url"] if url is None else url
    html = "<p>Air Cooled Solutions</p><p>Billy Weinreich - Owner</p>" if html is None else html
    return web.lookup([COMPANY], "Virginia Beach, VA", "20 HVAC decision makers",
                      candidate_provider=lambda *args: ([(person, url)], ""),
                      fetch=lambda url, **kw: SimpleNamespace(url=url, status_code=200, text=html))[0]


def test_source_supported_name_is_research_only():
    hit = lookup()["aircooledsolutions.com"][0]
    assert hit["name"] == "Billy Weinreich" and hit["role"] == "Owner"
    assert hit["source_url"] == PERSON["source_url"]
    assert hit["research_only"] and not hit["email"]
    assert not hit.get("mailbox_validation")


def test_bbb_can_support_a_name_but_must_identify_business():
    url = "https://www.bbb.org/us/va/profile/air-cooled-solutions"
    assert lookup(url=url)["aircooledsolutions.com"]
    assert not lookup(url=url, html="<p>Billy Weinreich - Owner</p>")


@pytest.mark.parametrize("html", [
    "<p>Billy Weinreich - Repair Technician</p><p>Thomas Hess - Owner</p>",
    "<p>Former Billy Weinreich - Owner</p>",
    "<p>Billy Weinreich - Owner, now retired</p>",
])
def test_never_invents_or_reuses_stale_role(html):
    assert lookup(html=html) == {}


def test_unrelated_hosts_are_not_fetched():
    assert not lookup(url="https://example.com/team")


def test_requires_source_from_provider_citation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unit-test")
    seen = []
    def reply(url, **kwargs):
        seen.append(kwargs["json"])
        return SimpleNamespace(ok=True, json=lambda: {"output": [
            {"type": "web_search_call", "action": {"sources": [{"url": PERSON["source_url"]}]}},
            {"type": "message", "content": [{"type": "output_text",
                "text": __import__("json").dumps({"people": [PERSON, {**PERSON,
                    "source_url": "https://aircooledsolutions.com/uncited"}]})}]}]})
    monkeypatch.setattr(web.requests, "post", reply)
    candidates, _ = web._model_candidates([COMPANY], "Virginia Beach", "HVAC contacts")
    assert [url for _, url in candidates] == [PERSON["source_url"]]
    assert seen[0]["store"] is False
    assert seen[0]["tools"][0]["type"] == "web_search"


def test_public_email_is_display_only_and_has_its_own_source():
    q = "Billy Weinreich - Owner billy@aircooledsolutions.com"
    hit = lookup(person={**PERSON, "email": "billy@aircooledsolutions.com", "evidence_quote": q},
                 html="<article>" + q + "</article>")["aircooledsolutions.com"][0]
    assert hit["email"] == "billy@aircooledsolutions.com" and hit["research_only"]
    assert hit["email_source_url"] == PERSON["source_url"]
    assert hit["email_status"] == "Published · Mailbox not verified"
    from src.owned_research import view
    lead = SimpleNamespace(company=COMPANY["company"],source_url=COMPANY["website"],
                           location="Virginia Beach",contact_email="",status="needs_evidence",id=None,
                           evidence_json="[]",verification="CANDIDATE")
    result = view(lead, {"research_contacts": [hit]})
    assert result["decision_makers"] == [hit]
    assert not result["contact_email"] and not result["contact_check"]["mailbox_verified"]


def test_never_guesses_or_attributes_company_mailbox_to_a_person():
    q = "Billy Weinreich - Owner sales@aircooledsolutions.com"
    for email in ("sales@aircooledsolutions.com", "billy@aircooledsolutions.com"):
        hit = lookup(person={**PERSON, "email": email, "evidence_quote": q},
                     html="<article>" + q + "</article>")["aircooledsolutions.com"][0]
        assert not hit.get("email")


def test_matching_quote_cannot_assign_someone_elses_job_title():
    q = "Billy Weinreich is a technician. The owner is Carla Smith."
    assert not lookup(person={**PERSON, "evidence_quote": q}, html="<p>" + q + "</p>")
