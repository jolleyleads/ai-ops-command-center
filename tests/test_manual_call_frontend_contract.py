from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_manual_call_is_reachable_from_workflows_and_verified_contacts():
    index = (ROOT / "demo/index.html").read_text()
    dashboard = (ROOT / "demo/dashboard.js").read_text()
    assert 'href="/static/call-business.html">Call a business</a>' in index
    assert '/static/call-business.html#phone=' in dashboard
    assert "encodeURIComponent(String(c.phone))" in dashboard


def test_manual_call_requires_review_and_never_sends_a_server_request():
    page = (ROOT / "static/call-business.html").read_text()
    script = (ROOT / "static/call-business.js").read_text()
    assert 'id="review" hidden' in page
    assert 'id="dial" class="button">Open phone dialer' in page
    assert "dial.removeAttribute('href')" in script
    assert "dial.setAttribute('href', 'tel:' + number)" in script
    assert "fetch(" not in script
    assert "XMLHttpRequest" not in script
