"""Explicit workflows for recipients supplied by the signed-in workspace owner."""
import hashlib
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

from flask import jsonify, request, send_from_directory
from app import app, db
import outreach_automation as oa
from campaign_jobs import CampaignExecutionJob, enqueue_execution, _view
from workspace_security import OWNER, current_workspace, owns, claim, scope
from src.outreach_execution import EMAIL_RE
from src.lead_pdf_import import MAX_PDF_BYTES, extract_contacts
from src import hiring_resume

_active = ContextVar('provided_email_send', default=None)
POLICY = 'user-provided-email-v1'
STOPPED = {'archived', 'unsubscribed', 'opted_out', 'completed_no_reply'}


class EmailWorkflowContact(db.Model):
    __tablename__ = 'email_workflow_contact'
    id = db.Column(db.String(64), primary_key=True)
    workspace_id = db.Column(db.String(96), nullable=False, index=True)
    email = db.Column(db.String(254), nullable=False)
    lead_id = db.Column(db.Integer, nullable=False)
    last_job_id = db.Column(db.String(48))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class EmailWorkflowContactDetails(db.Model):
    """Imported address-book details, separate from send qualification evidence."""
    __tablename__ = 'email_workflow_contact_details'
    contact_id = db.Column(db.String(64), primary_key=True)
    name = db.Column(db.String(300), default='')
    phone = db.Column(db.String(80), default='')
    company = db.Column(db.String(300), default='')


class ImportedIntroduction(db.Model):
    contact_id = db.Column(db.String(64), primary_key=True)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    purpose = db.Column(db.String(32), nullable=False)


def _imported_for_lead(lead):
    row = EmailWorkflowContact.query.filter_by(workspace_id=OWNER, lead_id=lead.id,
                                               email=oa.normalize_email(lead.contact_email)).first()
    return db.session.get(ImportedIntroduction, row.id) if row else None


def authorized_custom_intro(lead):
    return bool(permitted(lead, "initial") and _imported_for_lead(lead))


def is_hiring(lead):
    saved = _imported_for_lead(lead)
    return bool(saved and saved.purpose == "job")


def initial_hiring_attachment(lead):
    grant = _active.get()
    if not grant or not permitted(lead, "initial"):
        return None
    job = _binding(lead, grant[2])
    selection = next((item for item in _json(job.payload_json).get("recipients", [])
                      if item.get("lead_id") == lead.id), {})
    configured = hiring_resume.resume()
    if not configured or selection.get("resume_sha") != configured[1]:
        return None
    return configured


@app.get('/api/chat/email-workflows/hiring-introduction')
def hiring_introduction():
    if not _owner():
        return jsonify(ok=False, error='Sign in first.'), 403
    return jsonify(ok=True, introduction=hiring_resume.introduction(),
                   attachment=hiring_resume.FILENAME if hiring_resume.resume() else None)


def imported_draft(row, lead):
    from src.outreach_copy import approved_initial
    saved = db.session.get(ImportedIntroduction, row.id)
    if not saved:
        return approved_initial(lead, oa._server_qualification_inputs(lead)[2])
    values = {'company': lead.company or 'your company',
              'first_name': (lead.contact_name or 'there').split()[0]}
    def render(value):
        for key, replacement in values.items():
            value = value.replace('{{'+key+'}}', replacement)
        return value
    return {'subject': render(saved.subject), 'body': render(saved.body)}


class ImportedPhoneContact(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    workspace_id = db.Column(db.String(96), nullable=False, index=True)
    phone = db.Column(db.String(80), nullable=False)
    company = db.Column(db.String(300), default='')
    name = db.Column(db.String(300), default='')

    def view(self):
        return {'phone': self.phone, 'company': self.company, 'name': self.name}


class CallLeadList(db.Model):
    __tablename__ = 'call_lead_list'
    id = db.Column(db.String(64), primary_key=True)
    workspace_id = db.Column(db.String(96), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    purpose = db.Column(db.String(32), nullable=False)
    contact_keys = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class ProspectCallNotes(db.Model):
    __tablename__ = 'prospect_call_notes'
    workspace_id = db.Column(db.String(96), primary_key=True)
    contact_key = db.Column(db.String(66), primary_key=True)
    notes = db.Column(db.Text, nullable=False, default='')
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


with app.app_context():
    db.create_all()


def _json(value):
    try:
        result = json.loads(value or '{}')
        return result if isinstance(result, dict) else {}
    except (TypeError, ValueError):
        return {}


def _owner():
    return current_workspace() == OWNER


def _usable(lead):
    return bool(lead and owns('lead', lead.id, OWNER) and EMAIL_RE.fullmatch(oa.normalize_email(lead.contact_email))
                and lead.status not in STOPPED and not oa._is_suppressed(lead.contact_email)
                and oa._recipient_mailbox_allowed(lead.contact_email))


def _binding(lead, job_id):
    job = db.session.get(CampaignExecutionJob, job_id)
    if not job or not owns('campaign', job_id, OWNER):
        return None
    payload = _json(job.payload_json)
    if payload.get('_provided_email_policy') != POLICY or payload.get('_selected_workspace') != OWNER:
        return None
    address = oa.normalize_email(lead.contact_email)
    for item in payload.get('recipients') or []:
        row = db.session.get(EmailWorkflowContact, item.get('id'))
        if (row and row.workspace_id == OWNER and row.lead_id == lead.id == item.get('lead_id')
                and row.email == address == item.get('email')):
            return job
    return None


def permitted(lead, kind):
    """A typed address is not researched/verified evidence or a general send grant."""
    if not _usable(lead):
        return False
    address = oa.normalize_email(lead.contact_email)
    if kind == 'initial':
        grant = _active.get()
        if not grant or grant[:2] != (lead.id, address):
            return False
        job = _binding(lead, grant[2])
        return bool(job and job.status == 'running')
    if kind not in {'followup', 'automatic_reply', 'booking_confirmation', 'booking'}:
        return False
    initial = oa.OutreachSendAttempt.query.filter_by(lead_id=lead.id, recipient=address, kind='initial', status='sent').first()
    if not initial or not initial.message_id:
        return False
    audit = oa.OperatorAuditEvent.query.filter_by(lead_id=lead.id, action='provided_email_workflow_approved').order_by(oa.OperatorAuditEvent.id.desc()).first()
    approved = _json(audit.request_json) if audit else {}
    return bool(approved.get('recipient') == address and _binding(lead, approved.get('job_id')))


@contextmanager
def authorize(lead, job_id):
    job = _binding(lead, job_id)
    if not job or job.status != 'running' or not _usable(lead):
        yield False
        return
    oa._audit_actor(lead.id, 'provided_email_workflow_approved',
                    {'recipient': oa.normalize_email(lead.contact_email), 'job_id': job_id, 'policy': POLICY},
                    {'basis': 'explicit_user_provided_recipient', 'source_verified': False}, 'customer')
    db.session.commit()
    token = _active.set((lead.id, oa.normalize_email(lead.contact_email), job_id))
    try:
        yield True
    finally:
        _active.reset(token)


def contact_view(row):
    lead = db.session.get(oa.OutreachLead, row.lead_id)
    details = db.session.get(EmailWorkflowContactDetails, row.id)
    job = db.session.get(CampaignExecutionJob, row.last_job_id) if row.last_job_id else None
    state, reason = 'idle', ''
    confirmed = (oa.OutreachSendAttempt.query.filter_by(lead_id=row.lead_id, recipient=row.email, kind='initial', status='sent')
                 .filter(oa.OutreachSendAttempt.message_id != '', oa.OutreachSendAttempt.thread_id != '').first())
    receipt_complete = bool(lead and lead.gmail_message_id and lead.gmail_thread_id and lead.sent_at)
    if confirmed or receipt_complete:
        state = 'active'
    elif lead and (lead.gmail_message_id or lead.gmail_thread_id or lead.sent_at):
        state, reason = 'review', 'Existing email history needs review before another initial message can be sent.'
    elif job and job.status in {'queued', 'running'}:
        state = job.status
    elif job:
        outcomes = _json(job.result_json).get('email_workflows') or (_json(job.result_json).get('progress') or {}).get('email_workflows') or []
        result = next((item for item in outcomes if item.get('id') == row.id), {})
        state = result.get('status') or 'held'
        reason = result.get('reason') or job.error or ''
    if lead and (lead.status in STOPPED or oa._is_suppressed(row.email)):
        state, reason = 'stopped', 'This contact is stopped or has opted out.'
    attempts = oa.OutreachSendAttempt.query.filter_by(recipient=row.email, kind='initial').join(oa.OutreachLead, oa.OutreachLead.id == oa.OutreachSendAttempt.lead_id).filter(scope(oa.OutreachLead, 'lead', OWNER)).all()
    unsafe = any(a.status in {'pending', 'uncertain', 'failed'} for a in attempts)
    if unsafe and state not in {'active', 'queued', 'running', 'stopped'}:
        state, reason = 'review', 'An earlier send attempt needs review. No email will be resent automatically.'
    metadata = next((entry for entry in oa._server_qualification_inputs(lead)[2]
                     if entry.get('source') == 'user_provided_email'), {}) if lead else {}
    return {'name': (details.name if details else '') or (lead.contact_name if lead else ''),
            'phone': (details.phone if details else '') or metadata.get('phone', ''),
            'company': (details.company if details else '') or (lead.company if lead and lead.company != 'Email contact' else ''),
            'id': row.id, 'email': row.email, 'lead_id': row.lead_id, 'status': state, 'reason': reason,
            'can_activate': state in {'idle', 'held'} and _usable(lead) and not unsafe,
            'job_id': row.last_job_id, 'source': 'Added by you',
            'follow_up_due_at': lead.follow_up_due_at.isoformat()+'Z' if lead and lead.follow_up_due_at else None}


@app.get('/api/operator/call-contacts')
def call_contacts():
    """Read-only directory of imported contacts in the signed-in owner workspace."""
    if not oa._operator_session_authorized() or not _owner():
        return jsonify(ok=False, error='Sign in to your owner workspace to see imported leads.'), 401

    # Join only to workspace-owned leads for legacy contact details. Never expose
    # campaign state, email contents, or someone else's lead through this directory.
    lead = oa.OutreachLead
    rows = (db.session.query(EmailWorkflowContact.id, EmailWorkflowContact.email, EmailWorkflowContactDetails.name,
                             EmailWorkflowContactDetails.phone, EmailWorkflowContactDetails.company,
                             lead.contact_name, lead.company, lead.evidence_json, ImportedIntroduction.purpose)
            .outerjoin(EmailWorkflowContactDetails, EmailWorkflowContactDetails.contact_id == EmailWorkflowContact.id)
            .outerjoin(lead, (lead.id == EmailWorkflowContact.lead_id) & scope(lead, 'lead', OWNER))
            .outerjoin(ImportedIntroduction, ImportedIntroduction.contact_id == EmailWorkflowContact.id)
            .filter(EmailWorkflowContact.workspace_id == OWNER).all())

    def identity(phone, company, name):
        digits = re.sub(r'\D', '', phone)
        if len(digits) == 11 and digits.startswith('1'):
            digits = digits[1:]
        return (digits, company.casefold().strip(), name.casefold().strip())

    contacts, represented, aliases = [], {}, {}
    for contact_id, email, name, phone, company, lead_name, lead_company, evidence, purpose in rows:
        if not phone and evidence:
            try:
                items = json.loads(evidence)
            except (ValueError, TypeError):
                items = None
            if isinstance(items, list):
                phone = next((entry['phone'] for entry in items if isinstance(entry, dict)
                              and entry.get('source') == 'user_provided_email'
                              and isinstance(entry.get('phone'), str) and entry['phone']), '')
        name = name or lead_name or ''
        company = company or (lead_company if lead_company != 'Email contact' else '') or ''
        phone = phone or ''
        if phone:
            represented.setdefault(identity(phone, company, name), 'e-' + contact_id)
        contacts.append(dict(id="e-" + contact_id, email=email, name=name, phone=phone, company=company,
                             purpose={'job': 'automation', 'partner': 'business'}.get(purpose, '')))

    for row in ImportedPhoneContact.query.filter_by(workspace_id=OWNER).all():
        name, company, phone = row.name or '', row.company or '', row.phone
        key = identity(phone, company, name)
        if key not in represented:
            represented[key] = 'p-' + row.id
            contacts.append(dict(id='p-' + row.id, email='', name=name, phone=phone, company=company, purpose=''))
        aliases['p-' + row.id] = represented[key]

    contacts.sort(key=lambda item: (item['company'] or item['name'] or item['email'] or item['phone']).casefold())
    available = {item['id'] for item in contacts}
    lists = []
    for row in CallLeadList.query.filter_by(workspace_id=OWNER).order_by(CallLeadList.created_at.desc()).all():
        keys = list(dict.fromkeys(aliases.get(key, key) for key in json.loads(row.contact_keys)))
        lists.append(dict(id=row.id, name=row.name, purpose=row.purpose,
                          contact_ids=[key for key in keys if key in available]))
    return jsonify(ok=True, contacts=contacts, lists=lists, csrf_token=oa._csrf_token())


@app.route('/api/operator/call-contacts/<key>/notes', methods=['GET', 'PUT'])
def call_contact_notes(key):
    if not oa._operator_session_authorized() or not _owner():
        return jsonify(ok=False, error='Sign in to your owner workspace.'), 401
    if not re.fullmatch(r'[ep]-[a-f0-9]{64}', key):
        return jsonify(ok=False, error='Contact not found.'), 404
    model = EmailWorkflowContact if key.startswith('e-') else ImportedPhoneContact
    if not model.query.filter_by(id=key[2:], workspace_id=OWNER).first():
        return jsonify(ok=False, error='Contact not found.'), 404
    row = db.session.get(ProspectCallNotes, (OWNER, key))
    if request.method == 'GET':
        return jsonify(ok=True, notes=row.notes if row else '')
    if not oa._csrf_ok():
        return jsonify(ok=False, error='Reload the page and sign in before saving notes.'), 403
    data = request.get_json(silent=True)
    notes = data.get('notes') if isinstance(data, dict) else None
    if not isinstance(notes, str) or len(notes) > 4000:
        return jsonify(ok=False, error='Enter up to 4,000 characters of notes.'), 400
    if row is None:
        row = ProspectCallNotes(workspace_id=OWNER, contact_key=key)
        db.session.add(row)
    row.notes, row.updated_at = notes, datetime.utcnow()
    db.session.commit()
    return jsonify(ok=True)


@app.post('/api/chat/email-workflows/pdf-preview')
def preview_lead_pdf():
    if not _owner():
        return jsonify(ok=False, error='Sign in to the connected workspace to import leads.'), 403
    if request.content_length and request.content_length > MAX_PDF_BYTES + 65536:
        return jsonify(ok=False, error='Use a PDF up to 5 MB.'), 413
    upload = request.files.get('pdf')
    raw = upload.read(MAX_PDF_BYTES + 1) if upload else b''
    if len(raw) > MAX_PDF_BYTES:
        return jsonify(ok=False, error='Use a PDF up to 5 MB.'), 413
    from pypdf.errors import PyPdfError
    try:
        rows = extract_contacts(raw)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except (PyPdfError, OSError, OverflowError, RecursionError):
        return jsonify(ok=False, error='This PDF could not be read. Try another copy or paste your leads.'), 400
    return jsonify(ok=True, contacts=rows)


@app.route('/api/chat/email-workflows', methods=['GET', 'POST'])
def email_workflow_contacts():
    if not _owner():
        return jsonify(ok=False, error='Sign in to the connected workspace to manage email workflows.'), 403
    if request.method == 'GET':
        rows = EmailWorkflowContact.query.filter_by(workspace_id=OWNER).order_by(EmailWorkflowContact.created_at.desc()).limit(500).all()
        phones = ImportedPhoneContact.query.filter_by(workspace_id=OWNER).all()
        return jsonify(ok=True, contacts=[contact_view(row) for row in rows], phones=[row.view() for row in phones])
    data = request.get_json(silent=True) or {}
    supplied = data.get('contacts') if isinstance(data, dict) else None
    if supplied is None and isinstance(data, dict) and isinstance(data.get('emails'), list):
        supplied = [{'email': email} for email in data['emails']]
    if not isinstance(supplied, list) or not 1 <= len(supplied) <= 100:
        return jsonify(ok=False, error='Add between 1 and 100 contacts at a time.'), 400
    call_list = data.get('call_list')
    if call_list is not None:
        if (not oa._operator_session_authorized() or not oa._csrf_ok()):
            return jsonify(ok=False, error='Sign in again before importing call leads.'), 403
        if (not isinstance(call_list, dict) or not isinstance(call_list.get('name'), str)
                or not 1 <= len(call_list['name'].strip()) <= 120
                or call_list.get('purpose') not in {'automation', 'business', 'custom'}):
            return jsonify(ok=False, error='Enter a list name and call purpose.'), 400
    intro = data.get('introduction')
    if intro is not None:
        if (not isinstance(intro, dict) or intro.get('purpose') not in {'job','partner','custom'}
                or not isinstance(intro.get('subject'), str) or not isinstance(intro.get('body'), str)
                or not 1 <= len(intro['subject'].strip()) <= 200
                or not 1 <= len(intro['body'].strip()) <= 10000
                or '\r' in intro['subject'] or '\n' in intro['subject']):
            return jsonify(ok=False, error='Enter a valid introduction subject and message.'), 400
    if intro and intro['purpose'] == 'job':
        intro = dict(intro, body=hiring_resume.with_required_links(intro['body']))
        if len(intro['body']) > 10000:
            return jsonify(ok=False, error='Shorten the introduction to accommodate the portfolio links.'), 400
    contacts = {}
    phones = {}
    fields = {'email': 254, 'name': 300, 'phone': 80, 'company': 300}
    for item in supplied:
        if not isinstance(item, dict) or any(not isinstance(item.get(field, ''), str) for field in fields):
            return jsonify(ok=False, error='Check the contact fields before adding them.'), 400
        details = {field: ' '.join(item.get(field, '').split()) for field in fields}
        email = oa.normalize_email(details['email'])
        if not email and re.fullmatch(r'[+0-9(). -]+', details['phone']) and 7 <= len(re.sub(r'\D', '', details['phone'])) <= 15 and all(len(details[f]) <= limit for f,limit in fields.items()):
            identity = [OWNER, re.sub(r'\D', '', details['phone']), details['company'].casefold(), details['name'].casefold()]
            phones[hashlib.sha256(json.dumps(identity).encode()).hexdigest()] = details
            continue
        if not EMAIL_RE.fullmatch(email) or any(len(details[field]) > limit for field, limit in fields.items()):
            return jsonify(ok=False, error='Check the email addresses and contact field lengths.'), 400
        contacts.setdefault(email, details)
    rows = []
    from v1_orchestration import discovery_lock
    for email, details in contacts.items():
        key = hashlib.sha256((OWNER+'\0'+email).encode()).hexdigest()
        with discovery_lock('provided-email-contact', email) as acquired:
            if not acquired:
                return jsonify(ok=False, error='This address is being added. Refresh to check it.'), 409
            row = db.session.get(EmailWorkflowContact, key)
            if not row:
                existing = oa.OutreachLead.query.filter_by(contact_email=email).filter(scope(oa.OutreachLead, 'lead', OWNER)).order_by(oa.OutreachLead.id).all()
                lead = next((lead for lead in existing if lead.gmail_message_id), existing[0] if existing else None)
                if not lead:
                    lead = oa.OutreachLead(company=details['company'] or 'Email contact', source_url='',
                                           contact_email=email, contact_name=details['name'], status='needs_evidence',
                                           verification='USER_PROVIDED', score=0, evidence_json=json.dumps([
                                               {'source': 'user_provided_email', 'email': email, 'phone': details['phone']}]))
                    db.session.add(lead); db.session.flush(); claim('lead', lead.id, OWNER)
                row = EmailWorkflowContact(id=key, workspace_id=OWNER, email=email, lead_id=lead.id)
                db.session.add(row)
            lead = db.session.get(oa.OutreachLead, row.lead_id)
            if any(details[field] for field in ('name', 'phone', 'company')):
                saved_details = db.session.get(EmailWorkflowContactDetails, row.id)
                if saved_details is None:
                    saved_details = EmailWorkflowContactDetails(contact_id=row.id)
                    db.session.add(saved_details)
                for field in ('name', 'phone', 'company'):
                    if details[field]:
                        setattr(saved_details, field, details[field])
            if (lead and lead.verification == 'USER_PROVIDED' and any(details[field] for field in ('name', 'phone', 'company'))
                    and contact_view(row)['status'] == 'idle'):
                lead.contact_name = lead.contact_name or details['name']
                if lead.company == 'Email contact' and details['company']:
                    lead.company = details['company']
                evidence = oa._server_qualification_inputs(lead)[2]
                for entry in evidence:
                    if entry.get('source') == 'user_provided_email' and not entry.get('phone'):
                        entry['phone'] = details['phone']
                lead.evidence_json = json.dumps(evidence)
            if intro and not row.last_job_id and contact_view(row)['status'] == 'idle':
                db.session.merge(ImportedIntroduction(contact_id=row.id, subject=intro['subject'].strip(),
                    body=intro['body'].strip(), purpose=intro['purpose']))
            db.session.commit()
            rows.append(contact_view(row))
    for key, details in phones.items():
        with discovery_lock('provided-phone-contact', key) as acquired:
            if not acquired:
                return jsonify(ok=False, error='Phone import in progress. Retry this import.'), 409
            db.session.merge(ImportedPhoneContact(id=key, workspace_id=OWNER, phone=details['phone'],
                                                 company=details['company'], name=details['name']))
            db.session.commit()
    list_id = None
    if call_list is not None:
        keys = sorted(['e-' + row['id'] for row in rows] + ['p-' + key for key in phones])
        name, purpose = call_list['name'].strip(), call_list['purpose']
        list_id = hashlib.sha256(json.dumps([OWNER, name, purpose, keys]).encode()).hexdigest()
        if not db.session.get(CallLeadList, list_id):
            db.session.add(CallLeadList(id=list_id, workspace_id=OWNER, name=name,
                                      purpose=purpose, contact_keys=json.dumps(keys)))
            db.session.commit()
    return jsonify(ok=True, contacts=rows, list_id=list_id, message='Contacts added and ready to review.')


@app.get('/api/chat/email-workflows/<contact_id>/preview')
def preview_email_workflow(contact_id):
    if not _owner():
        return jsonify(ok=False, error='Sign in first.'), 403
    row = db.session.get(EmailWorkflowContact, contact_id)
    if not row or row.workspace_id != OWNER:
        return jsonify(ok=False, error='Email contact not found.'), 404
    from src.outreach_copy import approved_initial
    lead = db.session.get(oa.OutreachLead, row.lead_id)
    attachment = 'None — website link included'
    if lead and is_hiring(lead):
        attachment = hiring_resume.FILENAME if hiring_resume.resume() else 'Required résumé is not configured; sending is blocked'
    return jsonify(ok=True, preview={'recipient': row.email, **imported_draft(row, lead), 'attachment': attachment})


@app.post('/api/chat/email-workflows/activate')
def activate_email_workflows():
    if not _owner():
        return jsonify(ok=False, error='Sign in to the connected workspace to activate email workflows.'), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(ok=False, error='Invalid activation request.'), 400
    ids = data.get('ids')
    if data.get('activate') is not True or not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(not isinstance(key, str) for key in ids):
        return jsonify(ok=False, error='Select 1–100 email addresses and choose Activate workflow.'), 400
    rows = [db.session.get(EmailWorkflowContact, key) for key in dict.fromkeys(ids)]
    if any(not row or row.workspace_id != OWNER or not owns('lead', row.lead_id, OWNER) for row in rows):
        return jsonify(ok=False, error='A selected email contact was not found.'), 404
    selected = [row for row in rows if contact_view(row)['can_activate']]
    if not selected:
        jobs = [db.session.get(CampaignExecutionJob, row.last_job_id) for row in rows if row.last_job_id]
        if jobs:
            return jsonify(_view(jobs[0])), 202
        return jsonify(ok=False, error='The selected contacts are already active, stopped, or need review.'), 409
    offer = str(data.get('offer') or 'Inquiry follow-up and appointment scheduling automation')[:1200]
    recipients = []
    for row in selected:
        item = {'id': row.id, 'email': row.email, 'lead_id': row.lead_id}
        intro = db.session.get(ImportedIntroduction, row.id)
        if intro and intro.purpose == 'job':
            configured = hiring_resume.resume()
            if not configured:
                return jsonify(ok=False, error='Hiring résumé not configured. No emails queued.'), 409
            item['resume_sha'] = configured[1]
        recipients.append(item)
    binding_fields = [OWNER, sorted((row.id, row.last_job_id or '') for row in selected), offer]
    attachment_versions = sorted((item['id'], item['resume_sha']) for item in recipients if 'resume_sha' in item)
    if attachment_versions:
        binding_fields.append(attachment_versions)
    binding = json.dumps(binding_fields)
    key = 'provided-email:'+hashlib.sha256(binding.encode()).hexdigest()
    response = app.make_response(enqueue_execution('campaign', {'_provided_email_policy': POLICY, '_selected_workspace': OWNER,
        'recipients': recipients, 'offer': offer, 'target_customer': 'Email workflows', 'target_count': len(recipients)}, key))
    job_id = (response.get_json() or {}).get('job_id')
    if job_id and response.status_code == 202:
        for row in selected:
            row.last_job_id = job_id
        db.session.commit()
    return response


def run_email_workflows(data, job_id):
    import gmail_reconciliation  # noqa: F401 - isolated workers need command-bound send receipts too
    from src.execution_deadline import checkpoint
    from src.outreach_copy import approved_initial
    from v1_orchestration import discovery_lock
    if data.get('_provided_email_policy') != POLICY or data.get('_selected_workspace') != OWNER:
        return None, 'authorization', 'EMAIL_WORKFLOW_AUTHORIZATION_REQUIRED'
    results = []
    for item in data.get('recipients') or []:
        checkpoint('activating_email_batch', email_workflows=results, batch_requested=len(data['recipients']), batch_completed=len(results))
        row = db.session.get(EmailWorkflowContact, item['id'])
        lead = db.session.get(oa.OutreachLead, row.lead_id) if row else None
        result = {'id': item['id'], 'email': item['email'], 'status': 'held', 'reason': ''}
        if not lead or not _binding(lead, job_id) or not _usable(lead):
            result['reason'] = 'This contact is stopped, unavailable, or no longer matches the selected address.'
            results.append(result); continue
        try:
            with discovery_lock('selected-recipient', row.email) as acquired:
                if not acquired:
                    result['reason'] = 'Another workflow is checking this recipient. Refresh its status.'
                else:
                    prior = oa.OutreachSendAttempt.query.filter_by(recipient=row.email, kind='initial').join(oa.OutreachLead, oa.OutreachLead.id == oa.OutreachSendAttempt.lead_id).filter(scope(oa.OutreachLead, 'lead', OWNER)).first()
                    if lead.gmail_message_id or lead.gmail_thread_id or lead.sent_at:
                        result['status'] = 'active' if lead.gmail_message_id and lead.gmail_thread_id and lead.sent_at else 'review'
                        result['reason'] = 'This contact already has email history; another initial email was not sent.'
                    elif prior:
                        result['status'] = 'active' if prior.status == 'sent' and prior.message_id and prior.thread_id else 'review'
                        result['reason'] = 'A workflow has already sent to this address.' if result['status'] == 'active' else 'An earlier send attempt requires review before another email can be sent.'
                    else:
                        oa.gmail_access_token()
                        draft = imported_draft(row, lead)
                        lead.subject, lead.body = draft['subject'], draft['body']; db.session.commit()
                        with authorize(lead, job_id) as allowed:
                            if not allowed:
                                result['reason'] = 'The selected workflow authorization is no longer valid.'
                            else:
                                response = app.make_response(oa.send_outreach(lead.id))
                                outcome = response.get_json() or {}
                                if outcome.get('ok') and lead.gmail_message_id and lead.gmail_thread_id:
                                    result.update(status='active', sent=True, reason='Email sent. Follow-ups are scheduled; replies stop follow-ups automatically.')
                                else:
                                    reasons = (outcome.get('gate') or {}).get('reasons') or []
                                    result['reason'] = outcome.get('error') or ', '.join(reasons) or 'Sending could not be confirmed. Review this contact before retrying.'
        except Exception:
            app.logger.exception('EMAIL_WORKFLOW_FAILED job_id=%s contact_id=%s',job_id,item['id'])
            db.session.rollback()
            result['reason'] = 'The workflow could not finish. Check Google connection and saved send status before retrying.'
        results.append(result)
    checkpoint('activating_email_batch', email_workflows=results, batch_requested=len(results), batch_completed=len(results))
    return {'ok': True, 'email_workflows': results, 'outreach': {'sent': sum(item.get('sent') is True for item in results)}}, None, None


@app.get('/api/chat/email-workflows/verified-available')
def available_verified_workflow_contacts():
    """Read-only picker: verified decision makers without prior outreach activation."""
    if not _owner():
        return jsonify(ok=False, error='Sign in to your workspace.'), 403
    from src.verified_contacts import verified_contacts
    results = []
    for person in verified_contacts():
        email = oa.normalize_email(person.get('email') or '')
        if not email or not EMAIL_RE.fullmatch(email) or oa._is_suppressed(email):
            continue
        key = hashlib.sha256((OWNER+'\0'+email).encode()).hexdigest()
        row = db.session.get(EmailWorkflowContact, key)
        if row and (row.last_job_id or not contact_view(row)['can_activate']):
            continue
        leads = oa.OutreachLead.query.filter_by(contact_email=email).filter(
            scope(oa.OutreachLead, 'lead', OWNER)).all()
        if any(lead.status in STOPPED or lead.gmail_message_id or lead.gmail_thread_id
               or lead.sent_at or lead.follow_up_count for lead in leads):
            continue
        prior = oa.OutreachSendAttempt.query.filter_by(recipient=email, kind='initial').join(
            oa.OutreachLead, oa.OutreachLead.id == oa.OutreachSendAttempt.lead_id).filter(
            scope(oa.OutreachLead, 'lead', OWNER)).first()
        if prior:
            continue
        results.append({key: person.get(key) for key in ('email', 'name', 'role', 'company', 'checked_at')})
    response = jsonify(ok=True, contacts=results, count=len(results))
    response.headers['Cache-Control'] = 'no-store'
    return response
