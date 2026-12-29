import json
from datetime import datetime
import pytest
import commercial_app
from app import app, db
import outreach_automation as oa
import campaign_jobs as jobs
from src import email_workflows as desk
from workspace_security import OWNER, claim

HEADERS={'X-Operator-Token':'provided-workflow-test'}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('OPERATOR_CONTROL_TOKEN','provided-workflow-test')
    monkeypatch.setattr(jobs,'kick_execution_worker',lambda:None)
    monkeypatch.setattr(oa,'gmail_access_token',lambda:'test-access-token')
    monkeypatch.setattr(oa,'_independent_mailbox_gate',lambda *a:pytest.fail('A provided recipient was sent through a research/enrichment gate'))
    with app.app_context():
        db.session.remove();db.drop_all();db.create_all()
        yield app.test_client()
        db.session.remove();db.drop_all()


def add(client,*emails):
    response=client.post('/api/chat/email-workflows',headers=HEADERS,json={'emails':list(emails)})
    assert response.status_code==200,response.json
    return response.json['contacts']


def activate(client,ids):
    return client.post('/api/chat/email-workflows/activate',headers=HEADERS,json={'activate':True,'ids':ids})


def run_job(response):
    assert response.status_code==202,response.json
    job=db.session.get(jobs.CampaignExecutionJob,response.json['job_id'])
    job.status='running';job.started_at=datetime.utcnow();db.session.commit()
    assert jobs.execute_claimed_job(job.id)['processed']==1
    db.session.refresh(job)
    return job,json.loads(job.result_json)


def test_add_is_durable_deduplicated_and_never_sends_or_qualifies(client,monkeypatch):
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:pytest.fail('Adding sent mail'))
    rows=add(client,'Owner@Example.com','owner@example.com','person@gmail.com')
    assert len(rows)==2 and desk.EmailWorkflowContact.query.count()==2
    assert jobs.CampaignExecutionJob.query.count()==0
    assert all(row['status']=='idle' and row['can_activate'] for row in rows)
    assert client.get('/api/chat/email-workflows',headers=HEADERS).json['contacts']
    assert all(lead.verification=='USER_PROVIDED' and not lead.source_url for lead in oa.OutreachLead.query.all())
    assert not any(oa._qualification_gate(lead)['ok'] for lead in oa.OutreachLead.query.all())


def test_invalid_input_has_no_partial_saved_contacts(client):
    for value in [{'emails':['good@example.com','bad address']},{'emails':['good@example.com',42]},['bad']]:
        assert client.post('/api/chat/email-workflows',headers=HEADERS,json=value).status_code==400
    assert desk.EmailWorkflowContact.query.count()==0
    assert oa.OutreachLead.query.count()==0


def test_selective_activation_only_sends_selected_and_starts_followups(client,monkeypatch):
    sent=[]
    monkeypatch.setattr(oa,'_gmail_send',lambda email,*a:(sent.append(email) or {'ok':True,'message_id':'message-'+email,'thread_id':'thread-'+email}))
    rows=add(client,'first@example.com','second@gmail.com','excluded@example.com')
    response=activate(client,[rows[0]['id'],rows[1]['id']])
    # Queuing and status reads cannot execute a send.
    assert not sent
    assert client.get('/api/chat/email-workflows',headers=HEADERS).status_code==200
    assert not sent
    job,result=run_job(response)
    assert job.status=='completed' and set(sent)=={'first@example.com','second@gmail.com'}, result
    assert len(result['email_workflows'])==2
    assert all(row['status']=='active' for row in result['email_workflows'])
    assert db.session.get(oa.OutreachLead,rows[2]['lead_id']).gmail_message_id in (None,'')
    for row in rows[:2]:
        lead=db.session.get(oa.OutreachLead,row['lead_id'])
        assert lead.follow_up_due_at and not oa._qualification_gate(lead)['ok']
        assert desk.permitted(lead,'followup') and not desk.permitted(lead,'initial')
    # Existing explicit workflow grants do not authorize a different recipient.
    lead.contact_email='changed@example.com';db.session.commit()
    assert not desk.permitted(lead,'followup')


def test_double_activation_reuses_pending_job_and_cannot_duplicate_send(client,monkeypatch):
    sent=[]
    monkeypatch.setattr(oa,'_gmail_send',lambda email,*a:(sent.append(email) or {'ok':True,'message_id':'m','thread_id':'t'}))
    row=add(client,'owner@example.com')[0]
    first=activate(client,[row['id']]);second=activate(client,[row['id']])
    assert first.json['job_id']==second.json['job_id']
    run_job(first)
    third=activate(client,[row['id']])
    assert third.json['job_id']==first.json['job_id'] and sent==['owner@example.com']
    assert oa.OutreachSendAttempt.query.count()==1


def test_initial_send_has_no_permission_without_exact_running_job_grant(client):
    row=add(client,'owner@example.com')[0]
    lead=db.session.get(oa.OutreachLead,row['lead_id'])
    assert not desk.permitted(lead,'initial') and not desk.permitted(lead,'followup')
    assert not oa._send_authorization_gate(lead,'initial')['ok']
    assert client.post('/api/outreach/leads/'+str(lead.id)+'/send',headers=HEADERS).status_code==409
    response=activate(client,[row['id']])
    with desk.authorize(lead,response.json['job_id']) as allowed:assert not allowed
    job=db.session.get(jobs.CampaignExecutionJob,response.json['job_id']);job.status='running';db.session.commit()
    with desk.authorize(lead,job.id) as allowed:
        assert allowed and desk.permitted(lead,'initial')
    assert not desk.permitted(lead,'initial')


def test_foreign_selection_and_missing_activation_cannot_schedule_work(client):
    row=add(client,'owner@example.com')[0]
    assert client.post('/api/chat/email-workflows/activate',headers=HEADERS,json={'ids':[row['id']]}).status_code==400
    assert activate(client,[row['id'],'foreign-id']).status_code==404
    assert jobs.CampaignExecutionJob.query.count()==0
    assert client.get('/api/chat/email-workflows').status_code==401
    assert client.post('/api/chat/email-workflows',json={'emails':['test@example.com']}).status_code==401


def test_preview_is_read_only_and_uses_the_same_unresearched_message(client,monkeypatch):
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:pytest.fail('Preview sent mail'))
    row=add(client,'owner@example.com')[0]
    preview=client.get('/api/chat/email-workflows/'+row['id']+'/preview',headers=HEADERS).json['preview']
    assert preview['recipient']=='owner@example.com' and preview['body'].startswith('Hey there')
    assert 'Your work at' not in preview['body'] and preview['attachment']=='None — website link included'
    assert jobs.CampaignExecutionJob.query.count()==0


def test_suppressed_recipient_cannot_be_activated(client,monkeypatch):
    row=add(client,'owner@example.com')[0]
    monkeypatch.setattr(oa,'_is_suppressed',lambda email:True)
    assert activate(client,[row['id']]).status_code==409
    assert jobs.CampaignExecutionJob.query.count()==0


def test_uncertain_provider_receipt_is_not_reported_sent_or_retried(client,monkeypatch):
    calls=[]
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:(calls.append(1) or {'ok':True,'message_id':'incomplete'}))
    row=add(client,'owner@example.com')[0]
    _,result=run_job(activate(client,[row['id']]))
    assert result['email_workflows'][0]['status']!='active'
    assert not desk.permitted(db.session.get(oa.OutreachLead,row['lead_id']),'followup')
    latest=client.get('/api/chat/email-workflows',headers=HEADERS).json['contacts'][0]
    assert latest['status']=='review' and not latest['can_activate']
    activate(client,[row['id']])
    assert calls==[1]


def test_spoken_addresses_normalize_without_sending_or_page_actions():
    import subprocess
    script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let sent=0;
const context={window:{location:{search:''}},Set,Array,String,URLSearchParams,workspaceMutation:()=>{sent++;}};
vm.runInNewContext(fs.readFileSync('static/email-workflows.js','utf8'),context);
const parse=context.window.parseWorkflowEmails;
assert.equal(JSON.stringify(parse('Owner at Company dot com\nowner@company.com; person@gmail.com')),JSON.stringify(['owner@company.com','person@gmail.com']));
assert.equal(JSON.stringify(parse('first underscore last at coastal dash hvac dot com')),JSON.stringify(['first_last@coastal-hvac.com']));
assert.equal(JSON.stringify(parse('name @ example . com')),JSON.stringify(['name@example.com']));
assert.equal(sent,0);
'''
    subprocess.run(['node','-e',script],check=True,capture_output=True,text=True)


def test_isolated_worker_loads_command_bound_gmail_sender(tmp_path):
    import os,subprocess,sys
    env=dict(os.environ,DATABASE_URL='sqlite:///'+str(tmp_path/'isolated-worker.db'))
    script="""
from app import app
with app.app_context():
    import customer_demo
    import outreach_automation as oa
    from src.email_workflows import run_email_workflows
    assert run_email_workflows({},'not-a-job')[1]=='authorization'
    assert oa._safe_send.__module__=='gmail_reconciliation'
"""
    subprocess.run([sys.executable,'-c',script],env=env,check=True,capture_output=True,text=True)


@pytest.mark.parametrize('complete',[True,False])
def test_existing_gmail_history_cannot_be_resent_without_an_attempt_row(client,complete,monkeypatch):
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:pytest.fail('Existing conversation was resent'))
    lead=oa.OutreachLead(company='Existing contact',contact_email='already@example.com',gmail_message_id='old-message',
                         gmail_thread_id='old-thread' if complete else '',sent_at=datetime.utcnow() if complete else None)
    db.session.add(lead);db.session.flush();claim('lead',lead.id,OWNER);db.session.commit()
    row=add(client,'already@example.com')[0]
    assert row['status']==('active' if complete else 'review') and not row['can_activate']
    assert activate(client,[row['id']]).status_code==409
    assert jobs.CampaignExecutionJob.query.count()==0


def test_import_directory_contact_details_without_activating(client):
    from src.lead_pdf_import import parse_directory

    contacts = parse_directory(
        '  1    Example Cooling    757-555-0100    owner@example.com\n'
        '       Casey Example, owner\n\n'
        'General email: office@example.org\n'
    )
    assert contacts == [
        {'email': 'owner@example.com', 'company': 'Example Cooling', 'name': 'Casey Example', 'phone': '757-555-0100'},
        {'email': 'office@example.org'},
    ]
    response = client.post('/api/chat/email-workflows', headers=HEADERS, json={'contacts': contacts})
    assert response.status_code == 200
    rows = {row['email']: row for row in response.json['contacts']}
    assert all(rows['owner@example.com'][key] == value for key, value in contacts[0].items())
    assert all(row['status'] == 'idle' for row in rows.values())
    assert jobs.CampaignExecutionJob.query.count() == 0
    assert client.post('/api/chat/email-workflows/pdf-preview').status_code == 401
    assert client.post('/api/chat/email-workflows/pdf-preview', headers=HEADERS).status_code == 400


def test_import_card_directory_preserves_decision_maker_details(client):
    from src.lead_pdf_import import parse_directory
    rows = parse_directory('''  01  Example Cooling                       Virginia Beach

  Casey Example | Owner & President

  owner@example.com                         757-555-0100
  Company website
  SOURCE: Open published listing

  02  Second Heating                        Hampton
  Sam Example | Manager
  sam@example.org                           757-555-0101
''')
    assert rows == [
        {'company':'Example Cooling','name':'Casey Example','email':'owner@example.com','phone':'757-555-0100'},
        {'company':'Second Heating','name':'Sam Example','email':'sam@example.org','phone':'757-555-0101'},
    ]
    result=client.post('/api/chat/email-workflows',headers=HEADERS,json={'contacts':rows})
    assert result.status_code==200
    assert all(row['can_activate'] for row in result.json['contacts'])
    assert jobs.CampaignExecutionJob.query.count()==0


def test_import_details_update_separately_after_workflow_is_active(client,monkeypatch):
    row=add(client,'owner@example.com')[0]
    lead=db.session.get(oa.OutreachLead,row['lead_id'])
    lead.gmail_message_id='existing-message';lead.gmail_thread_id='existing-thread';lead.sent_at=datetime.utcnow()
    original_evidence=lead.evidence_json;db.session.commit()
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:pytest.fail('Saving contact details must never send'))
    response=client.post('/api/chat/email-workflows',headers=HEADERS,json={'contacts':[
        {'email':'owner@example.com','name':'Casey Owner','phone':'757-555-0100','company':'Example Cooling'}]})
    assert response.status_code==200
    result=response.json['contacts'][0]
    assert result['name']=='Casey Owner' and result['phone']=='757-555-0100'
    assert result['status']=='active' and not result['can_activate']
    db.session.refresh(lead)
    assert lead.evidence_json==original_evidence
    assert lead.gmail_message_id=='existing-message'
    # Reopening and adding an email without details preserves the address book.
    reopened=client.get('/api/chat/email-workflows',headers=HEADERS).json['contacts'][0]
    assert reopened['phone']=='757-555-0100'
    assert add(client,'owner@example.com')[0]['name']=='Casey Owner'
    assert jobs.CampaignExecutionJob.query.count()==0


def test_import_mixed_phone_directory_survives_refresh_and_retry(client):
    from src.lead_pdf_import import parse_directory
    rows = parse_directory('1. First Company\nCasey Example, manager\n(757) 555-0100 | Office\n'
                           '2. Second Company\n757-555-0101 | Office | hello@example.com')
    for _ in range(2):
        response = client.post('/api/chat/email-workflows', headers=HEADERS, json={'contacts': rows})
        assert response.status_code == 200
    saved = client.get('/api/chat/email-workflows', headers=HEADERS).json
    assert saved['phones'] == [{'company': 'First Company', 'name': 'Casey Example', 'phone': '(757) 555-0100'}]
    assert [(row['email'], row['phone']) for row in saved['contacts']] == [('hello@example.com', '757-555-0101')]
    assert jobs.CampaignExecutionJob.query.count() == 0


def test_hiring_defaults_preserved_and_pdf_attached_only_by_explicit_activation(client, monkeypatch):
    import base64
    import hashlib
    from email import policy
    from email.parser import BytesParser
    import gmail_reconciliation as gmail
    from src.hiring_resume import FILENAME
    from src.outreach_copy import SHOWCASE_URL

    pdf = b'%PDF-1.7\n% fixture only'
    sha = hashlib.sha256(pdf).hexdigest()
    monkeypatch.setenv('HIRING_RESUME_SHA256', sha)
    encoded = base64.b64encode(pdf).decode()
    monkeypatch.setenv('HIRING_RESUME_B64_1', encoded[:7])
    monkeypatch.setenv('HIRING_RESUME_B64_2', encoded[7:])
    monkeypatch.setenv('HIRING_INTRO_SUBJECT', 'Saved hiring subject')
    monkeypatch.setenv('HIRING_INTRO_BODY', 'Saved hiring body')
    monkeypatch.setattr(gmail, 'gmail_access_token', lambda:'fake-token')
    sent = []

    class Response:
        ok = True
        def json(self):
            return {'id': 'msg'+str(len(sent)), 'threadId': 'thr'+str(len(sent))}

    def fake_send(url, **kwargs):
        assert url == 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'
        raw = kwargs['json']['raw']
        sent.append(BytesParser(policy=policy.default).parsebytes(
            base64.urlsafe_b64decode(raw+'='*((-len(raw))%4))))
        return Response()

    monkeypatch.setattr(gmail.requests, 'post', fake_send)
    config = client.get('/api/chat/email-workflows/hiring-introduction', headers=HEADERS)
    assert config.json['introduction']['subject'] == 'Saved hiring subject'
    assert config.json['attachment'] == FILENAME
    assert client.get('/api/chat/email-workflows/hiring-introduction').status_code in {401,403}
    response = client.post('/api/chat/email-workflows', headers=HEADERS, json={
        'contacts':[{'email':'anna@example.com','name':'Anna Recruiter','company':'Example'}],
        'introduction':{'purpose':'job','subject':'Custom application','body':'Hi {{first_name}}, applying at {{company}}.\nGitHub: https://github.com/jolleyleads'}})
    assert response.status_code == 200, response.json
    hire = response.json['contacts'][0]
    sales = add(client,'hvac@example.com')[0]
    preview = client.get('/api/chat/email-workflows/'+hire['id']+'/preview',headers=HEADERS).json['preview']
    assert preview['attachment'] == FILENAME and 'Anna' in preview['body']
    assert not sent
    queued = activate(client, [hire['id'], sales['id']])
    assert not sent
    _, result = run_job(queued)
    assert len(sent) == 2, result
    hire_mail = next(item for item in sent if str(item['To']) == 'anna@example.com')
    sales_mail = next(item for item in sent if str(item['To']) == 'hvac@example.com')
    assert hire_mail['Subject'] == 'Custom application'
    assert 'Hi Anna, applying at Example.' in hire_mail.get_body().get_content()
    attachment, = hire_mail.iter_attachments()
    assert attachment.get_content_type() == 'application/pdf'
    assert attachment.get_filename() == FILENAME and attachment.get_payload(decode=True) == pdf
    assert not list(sales_mail.iter_attachments())
    assert SHOWCASE_URL in hire_mail.get_body().get_content()
    assert 'https://automakeai.live' in hire_mail.get_body().get_content()
    assert SHOWCASE_URL in sales_mail.get_body().get_content()
    from src.outreach_execution import validate_outreach_message
    assert 'UNSUPPORTED_URL_IN_MESSAGE' in validate_outreach_message(
        {'contact_email':'hvac@example.com'}, 'Subject', 'https://github.com/jolleyleads'
    )['reasons']


def test_hiring_with_missing_resume_blocks_before_queueing(client, monkeypatch):
    monkeypatch.delenv('HIRING_RESUME_SHA256', raising=False)
    monkeypatch.setattr(oa,'_gmail_send',lambda *a:pytest.fail('A hiring email was sent without its PDF'))
    response = client.post('/api/chat/email-workflows', headers=HEADERS, json={
        'emails':['anna@example.com'],
        'introduction':{'purpose':'job','subject':'Automation role','body':'Hello.'}})
    assert response.status_code == 200
    result = activate(client,[response.json['contacts'][0]['id']])
    assert result.status_code == 409 and 'No emails queued' in result.json['error']
    assert jobs.CampaignExecutionJob.query.count()==0


def test_call_contacts_directory_is_owner_only_and_combines_imports(client, monkeypatch):
    monkeypatch.setattr(oa, '_gmail_send', lambda *a: pytest.fail('Directory sent mail'))
    contacts = [
        {'email': 'recruiter@example.com', 'name': 'Pat Example', 'company': 'Hiring Co', 'phone': '(757) 555-0108'},
        {'phone': '+1 757 555 0108', 'name': 'Pat Example', 'company': 'Hiring Co'},
        {'phone': '757-555-0111', 'company': 'Phone Only'},
        {'email': 'emailonly@example.com', 'company': 'Email Only'},
    ]
    result = client.post('/api/chat/email-workflows', headers=HEADERS, json={
        'contacts': contacts, 'introduction': {'purpose': 'job', 'subject': 'Automation', 'body': 'Hello'}
    })
    assert result.status_code == 200, result.json
    db.session.add(desk.ImportedPhoneContact(id='other', workspace_id='other-workspace',
                                            company='Another workspace', phone='757-555-0199'))
    db.session.commit()
    url = '/api/operator/call-contacts'
    assert client.get(url).status_code == 401
    with client.session_transaction() as sess:
        sess['operator_auth'] = oa._session_proof()
    found = client.get(url)
    assert found.status_code == 200
    assert 'no-store' in found.headers['Cache-Control']
    rows = {row['company']: row for row in found.json['contacts']}
    assert set(rows) == {'Hiring Co', 'Phone Only', 'Email Only'}
    assert len(found.json['contacts']) == 3
    assert {k: v for k, v in rows['Hiring Co'].items() if k != 'id'} == dict(name='Pat Example', company='Hiring Co', phone='(757) 555-0108',
                                     email='recruiter@example.com', purpose='automation')
    assert rows['Phone Only']['email'] == '' and rows['Email Only']['phone'] == ''
    assert jobs.CampaignExecutionJob.query.count() == 0
    note_url = url + '/' + rows['Hiring Co']['id'] + '/notes'
    assert client.get(note_url).json['notes'] == ''
    assert client.put(note_url, json={'notes': 'Call next Tuesday'}).status_code == 403
    token = found.json['csrf_token']
    assert client.put(note_url, headers={'X-CSRF-Token': token},
                      json={'notes': 'Call next Tuesday'}).status_code == 200
    assert client.get(note_url).json['notes'] == 'Call next Tuesday'
    other = url + '/' + rows['Phone Only']['id'] + '/notes'
    assert client.get(other).json['notes'] == ''
    assert client.get(url + '/p-' + 'a' * 64 + '/notes').status_code == 404
    assert app.test_client().get(note_url).status_code == 401
    assert client.post(url).status_code == 405


def test_named_call_import_lists_persist_and_do_not_activate(client, monkeypatch):
    monkeypatch.setattr(oa, '_gmail_send', lambda *a: pytest.fail('Import sent mail'))
    with client.session_transaction() as sess:
        sess['operator_auth'] = oa._session_proof()
    url = '/api/operator/call-contacts'
    csrf = client.get(url).json['csrf_token']
    headers = {'X-CSRF-Token': csrf}
    payload = {'call_list': {'name': 'HVAC prospects', 'purpose': 'business'}, 'contacts': [
        {'email': 'call@example.com', 'company': 'AC Co', 'phone': '757-555-0108'},
        {'company': 'AC Co', 'phone': '+1 757 555 0108'},
        {'company': 'Phone Co', 'phone': '757-555-0111'}
    ]}
    assert client.post('/api/chat/email-workflows', json=payload).status_code == 403
    first = client.post('/api/chat/email-workflows', headers=headers, json=payload)
    assert first.status_code == 200, first.json
    list_id = first.json['list_id']
    retry = client.post('/api/chat/email-workflows', headers=headers, json=payload)
    assert retry.json['list_id'] == list_id
    second = client.post('/api/chat/email-workflows', headers=headers, json={
        'call_list': {'name': 'Hiring', 'purpose': 'automation'},
        'contacts': [{'email': 'hire@example.com', 'company': 'Hiring Co'}]})
    assert second.status_code == 200, second.json
    directory = client.get(url).json
    lists = {row['id']: row for row in directory['lists']}
    assert len(lists) == 2
    assert lists[list_id]['name'] == 'HVAC prospects'
    assert lists[list_id]['purpose'] == 'business'
    assert len(lists[list_id]['contact_ids']) == 2
    assert len(lists[second.json['list_id']]['contact_ids']) == 1
    assert not set(lists[list_id]['contact_ids']) & set(lists[second.json['list_id']]['contact_ids'])
    assert jobs.CampaignExecutionJob.query.count() == 0
    assert app.test_client().get(url).status_code == 401


def test_default_introductions_include_showcase_without_sending(client, monkeypatch):
    from src.outreach_copy import SHOWCASE_URL, SHOWCASE_LINE, approved_initial, initial_email, matches_initial_email
    from src.outreach_execution import validate_outreach_message
    from src.hiring_resume import introduction
    monkeypatch.setattr(oa, '_gmail_send', lambda *a: pytest.fail('Preview sent email'))
    monkeypatch.setenv('HIRING_INTRO_SUBJECT', 'Automation opportunities')
    monkeypatch.setenv('HIRING_INTRO_BODY', 'My existing hiring introduction.')
    hiring = client.get('/api/chat/email-workflows/hiring-introduction', headers=HEADERS).json['introduction']
    assert hiring == {'subject': 'Automation opportunities',
                      'body': 'My existing hiring introduction.\n\nPortfolio: https://automakeai.live\n\n' + SHOWCASE_LINE}
    monkeypatch.setenv('HIRING_INTRO_BODY', hiring['body'])
    assert introduction()['body'].count(SHOWCASE_URL) == 1
    row = add(client, 'owner@example.com')[0]
    preview = client.get('/api/chat/email-workflows/'+row['id']+'/preview',headers=HEADERS).json['preview']
    assert preview['body'].count(SHOWCASE_URL) == 1
    assert 'https://automakeai.live' in preview['body'] and 'unsubscribe' in preview['body']
    assert validate_outreach_message({'contact_email': row['email']}, preview['subject'], preview['body'])['ok']
    assert 'UNSUPPORTED_URL_IN_MESSAGE' in validate_outreach_message(
        {'contact_email': row['email']}, preview['subject'], preview['body'] + '\nhttps://made-up.example/demo')['reasons']
    lead = db.session.get(oa.OutreachLead, row['lead_id'])
    draft = initial_email(lead, [])
    legacy = draft['body'].replace(SHOWCASE_LINE + '\n\n', '', 1)
    lead.subject, lead.body = draft['subject'], legacy
    assert matches_initial_email(lead, [], lead.subject, lead.body)
    assert approved_initial(lead, [])['body'] == legacy
    assert not jobs.CampaignExecutionJob.query.count()
