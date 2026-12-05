import base64
import hashlib
import json
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace

import pytest
import outreach_automation as oa
import gmail_reconciliation as gmail
from src import outreach_copy as copy


def lead():
    return SimpleNamespace(company='Acme Comfort', contact_name='Jane Doe', source_url='https://acme.example/',
                           evidence_json='[]', location='Norfolk', score=80, verification='VERIFIED')


def test_selected_quote_must_be_exactly_supported_on_primary_company_page():
    x=lead()
    row={'url':x.source_url,'directly_fetched':True,'http_status':200,
         'page_text':'We provide heating and cooling services throughout Norfolk.'}
    valid=copy.initial_email(x,[row],'heating and cooling services throughout Norfolk')
    assert valid['compliment_source_backed']
    assert 'heating and cooling services throughout Norfolk' in valid['body']
    for rows,quote in [([row],'five star customer reviews'),([{**row,'directly_fetched':False}],'heating and cooling services throughout Norfolk'),([{**row,'url':'https://other.example'}],'heating and cooling services throughout Norfolk')]:
        assert not copy.initial_email(x,rows,quote)['compliment_source_backed']


def test_template_is_stable_personal_and_does_not_invent_private_response_metrics(monkeypatch):
    monkeypatch.setattr(oa,'run_ai',lambda **kw:{'ok':True,'output':json.dumps({'compliment_quote':''})})
    draft=oa._draft_email(lead())
    assert draft['body'].startswith('Hey Jane,\n\nWhat happens')
    assert 'Would you like to see a quick example' in draft['body']
    assert 'reply unsubscribe' in draft['body']
    assert 'lower than average' not in draft['body']
    assert 'I’ve noticed your competition' not in draft['body']
    assert copy.WEBSITE in draft['body']
    monkeypatch.setattr(oa,'run_ai',lambda **kw:{'ok':False})
    assert oa._draft_email(lead())['body']==draft['body']


@pytest.mark.parametrize('identified',[True,False])
def test_actual_gmail_transport_contains_website_and_no_attachment(monkeypatch,identified):
    bodies=[]
    monkeypatch.setattr(oa,'gmail_access_token',lambda:'test')
    monkeypatch.setattr('app.gmail_access_token',lambda:'test')
    monkeypatch.setattr(gmail,'gmail_access_token',lambda:'test')
    monkeypatch.setattr(gmail.requests,'post',lambda url,**kw:bodies.append(kw['json']) or SimpleNamespace(ok=True,json=lambda:{'id':'sent-id','threadId':'thread-id'}))
    draft=copy.initial_email(lead(),[])
    if identified:
        result=gmail._gmail_send_identified('jane@acme.example',draft['subject'],draft['body'],command_key='a'*64)
    else:
        result=oa._gmail_send('jane@acme.example',draft['subject'],draft['body'])
    assert result['ok'] and result['message_id']=='sent-id'
    message=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(bodies[0]['raw']+'==='))
    assert message['To']=='jane@acme.example'
    assert message.get_body(preferencelist=('plain',)).get_content().strip()==draft['body']
    attachment=list(message.iter_attachments())
    assert not attachment
    assert copy.WEBSITE in message.get_body(preferencelist=('plain',)).get_content()
    if identified:
        assert message['Message-ID']==gmail._message_identity('a'*64)
        assert message['X-AI-Ops-Command-ID']=='a'*64


def test_followups_use_distinct_offers_and_keep_website():
    x=lead(); x.subject='Missed inquiries?'
    first=copy.followup_email(x,1); last=copy.followup_email(x,2)
    assert first['subject']==last['subject']==x.subject
    assert first['body']!=last['body']
    assert all(copy.WEBSITE in item['body'] and 'unsubscribe' in item['body'] for item in (first,last))


def test_stable_subject_variants_and_industry_opening():
    variants=set()
    for i in range(20):
        x=lead(); x.company=f'Acme HVAC {i}'
        draft=copy.initial_email(x,[])
        assert 'service job?' in draft['body']
        assert draft==copy.initial_email(x,[])
        variants.add(copy.subject_variant(draft['subject']))
    assert variants=={'Missed inquiries','Open estimates'}


def test_approved_template_recognition_keeps_source_compliment_and_rejects_old_copy():
    x = lead()
    rows = [{'url': x.source_url, 'directly_fetched': True, 'http_status': 200,
             'page_text': 'heating and cooling services throughout Norfolk'}]
    draft = copy.initial_email(x, rows, rows[0]['page_text'])
    assert copy.matches_initial_email(x, rows, draft['subject'], draft['body'])
    assert not copy.matches_initial_email(x, rows, 'Hello', 'Generic old message')
    assert not copy.matches_initial_email(x, [], draft['subject'], draft['body'])
    assert not copy.matches_initial_email(x, rows, draft['subject'], draft['body'].replace('757 840 9648', ''))


@pytest.mark.parametrize('saved_history', [False, True])
def test_explicit_send_refreshes_legacy_unsent_copy_only(monkeypatch, saved_history):
    monkeypatch.setitem(oa.app.config, "TESTING", True)
    monkeypatch.setenv('OPERATOR_CONTROL_TOKEN', 'approved-copy-test')
    monkeypatch.setattr(oa, '_qualification_gate', lambda row: {'ok': True})
    monkeypatch.setattr(oa, 'run_ai', lambda **kw: {'ok': False})
    captured = []
    monkeypatch.setattr(oa, '_safe_send', lambda row, **kw: captured.append(kw) or
                        {'ok': False, 'stage': 'blocked', 'gate': {'reasons': ['TEST_NO_SEND']}})
    with oa.app.app_context():
        oa.db.session.remove(); oa.db.drop_all(); oa.db.create_all()
        try:
            row = oa.OutreachLead(company='Acme Comfort', contact_name='Jane Doe',
                contact_email='jane@acme.example', source_url='https://acme.example/',
                subject='Old subject', body='Old saved copy', gmail_message_id='prior-message' if saved_history else '')
            oa.db.session.add(row); oa.db.session.commit()
            result = oa.app.test_client().post('/api/outreach/leads/%s/send' % row.id,
                headers={'X-Operator-Token': 'approved-copy-test'})
            assert result.status_code == 409
            if saved_history:
                assert captured[0]['body'] == 'Old saved copy'
            else:
                expected = copy.initial_email(row, [])
                assert captured[0]['body'] == expected['body']
                assert captured[0]['subject'] == expected['subject']
                assert row.body == expected['body']
                assert copy.WEBSITE in row.body and '757 840 9648' in row.body
        finally:
            oa.db.session.remove(); oa.db.drop_all()


def test_verified_service_leads_and_is_shared_by_preview_and_send(monkeypatch):
    x = lead()
    x.company, x.contact_name = "Air Cooled Solutions", "Billy Weinreich"
    row = {"url": x.source_url + "services", "directly_fetched": True, "http_status": 200,
           "page_text": "We install and service geothermal heat pump systems that use stable ground temperatures."}
    x.evidence_json = json.dumps([row])
    preview = copy.approved_initial(x, [row])
    monkeypatch.setattr(oa, "run_ai", lambda **_: {"ok": False})
    send = oa._draft_email(x)
    assert send['body'] == preview['body'] and send['subject'] == preview['subject']
    assert send['body'].startswith("Hey Billy,\n\nI saw on your site that you handle geothermal systems.")
    assert "follow up on geothermal estimates and book appointments" in send['body']
    assert copy.SIGNATURE in send['body'] and "reply unsubscribe" in send['body']
    assert len(send['body'].split()) <= 95
    assert copy.matches_initial_email(x, [row], send['subject'], send['body'])
    assert not copy.matches_initial_email(x, [], send['subject'], send['body'])


@pytest.mark.parametrize("changes", [
    {"url": "https://not-acme.example/services"},
    {"directly_fetched": False},
    {"http_status": 302},
    {"page_text": "We don't install geothermal systems."},
    {"page_text": "A competitor offers geothermal installation."},
    {"page_text": "We offer geothermal services. We no longer offer geothermal services."},
])
def test_service_is_not_claimed_without_current_positive_owned_evidence(changes):
    x = lead()
    row = {"url": x.source_url, "directly_fetched": True, "http_status": 200,
           "page_text": "We install geothermal systems."}
    row.update(changes)
    draft = copy.approved_initial(x, [row])
    assert not draft['compliment_source_backed'] and 'geothermal' not in draft['body']
    assert draft['body'].startswith('Hey Jane,\n\nWhat happens')
