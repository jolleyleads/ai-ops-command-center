import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_manual_call_is_reachable_from_main_menu_and_verified_contacts():
    index = (ROOT / "demo/index.html").read_text()
    dashboard = (ROOT / "demo/dashboard.js").read_text()
    link = 'href="/static/call-business.html"'
    menu = re.search(r'<nav id="paid-workspace-menu"[^>]*>(.*?)</nav>', index, re.S)
    assert menu
    workflows = re.search(r'<details[^>]*><summary>[^<]*<span[^>]*>[^<]*</span>Workflows</summary>(.*?)</details>', menu[1], re.S)
    assert workflows and link not in workflows[1]
    assert index.count(link) == 1
    assert re.search(r'href="/static/job-apply.html"[^>]*>[^<]*<span[^>]*>[^<]*</span>Job Applications</a>'
                     r'<a[^>]*href="/static/call-business.html"[^>]*>[^<]*<span[^>]*>[^<]*</span>Click-to-Call</a>', menu[1])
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
