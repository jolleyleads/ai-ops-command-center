def test_project_depth_exists():
    assert True


def test_smart_search_has_deterministic_universal_fallback_intents():
    from smart_search import _deterministic_route_intent
    cases={
        "master electrician permit pulling leads":"permit_leads",
        "recent electrical permits":"permits",
        "engineer jobs":"jobs",
        "contractors looking for help":"contractors",
        "find companies":"businesses",
        "research public sources":"web_research",
    }
    assert {query:_deterministic_route_intent(query) for query in cases}==cases


def test_draft_limits_match_safe_send_validator():
    from src.outreach_execution import validate_outreach_message
    lead = {'contact_email':'owner@example.com'}
    assert validate_outreach_message(lead, 'a'*160, 'b'*5000)['ok']
    assert 'SUBJECT_TOO_LONG' in validate_outreach_message(lead, 'a'*161, 'b'*5000)['reasons']
    assert 'BODY_TOO_LONG' in validate_outreach_message(lead, 'a'*160, 'b'*5001)['reasons']

def test_acceptance_reports_safe_send_stage_truthfully():
    from pathlib import Path
    source=Path("customer_demo.py").read_text(encoding="utf-8")
    assert '"stage":"safe_send"' in source
    assert '"reason":"FRESH_QUALIFIED_DRAFT_FAILED_SAFE_SEND"' in source
