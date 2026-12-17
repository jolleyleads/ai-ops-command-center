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
                     r'<a[^>]*href="/static/call-business.html"[^>]*>[^<]*<span[^>]*>[^<]*</span>Click to Call</a>', menu[1])
    assert '/static/call-business.html#phone=' in dashboard
    assert "encodeURIComponent(String(c.phone))" in dashboard


def test_call_page_only_reads_directory_and_hands_off_to_dialer():
    page = (ROOT / "static/call-business.html").read_text()
    script = (ROOT / "static/call-business.js").read_text()
    assert 'id="review" hidden' in page
    assert 'id="dial" class="button">Open phone dialer' in page
    assert "dial.removeAttribute('href')" in script
    assert "dial.setAttribute('href', 'tel:' + number)" in script
    assert "window.location.assign('tel:' + number)" in script
    assert "id=\"prospect-notes\"" in page
    assert "fetch(notesPath(selected)" in script
    assert "fetch('/api/operator/call-contacts', {method: 'GET'" in script
    assert 'Automation job inquiry' in page and 'Business inquiry' in page
    assert "XMLHttpRequest" not in script


def test_find_leads_renders_selectable_results_as_you_type():
    page = (ROOT / "static/call-business.html").read_text()
    script = (ROOT / "static/call-business.js").read_text()
    assert '<label for="lead-filter">Find Leads</label>' in page
    assert 'aria-controls="lead-results"' in page
    assert 'id="lead-picker"' not in page
    assert "filter.addEventListener('input', renderResults)" in script
    assert "button.addEventListener('click', () => chooseLead(item))" in script
    assert "results.replaceChildren(...rows)" in script
    assert "showSelection(selected)" in script


def test_call_page_imports_and_opens_named_lists_without_leaving():
    page = (ROOT / "static/call-business.html").read_text()
    script = (ROOT / "static/call-business.js").read_text()
    assert 'id="call-import"' in page and 'id="call-list"' in page
    assert 'id="import-file"' in page and 'id="import-preview"' in page
    assert "parseLeadCsv(await file.text())" in script
    assert "'/api/chat/email-workflows/pdf-preview'" in script
    assert "call_list: {name, purpose:" in script
    assert "loadDirectory(data.list_id)" in script
    assert "listedContacts().filter" in script
    assert "/api/chat/email-workflows/activate" not in script
