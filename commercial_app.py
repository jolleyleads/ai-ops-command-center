from app import app
from flask import send_from_directory

@app.route('/chat-operator')
def chat_operator_ui():
    return send_from_directory('demo', 'index.html')

@app.route('/chat-operator/dashboard.js')
def customer_dashboard_script():
    response = send_from_directory('demo', 'dashboard.js', mimetype='application/javascript')
    response.headers['Cache-Control'] = 'no-cache'
    return response

@app.route('/chat-operator/access.js')
def customer_access_script():
    response = send_from_directory('demo', 'access.js', mimetype='application/javascript')
    response.headers['Cache-Control'] = 'no-cache'
    return response

@app.route('/chat-operator/automake-logo.svg')
def automake_logo():
    return send_from_directory('demo', 'automake-logo.svg', mimetype='image/svg+xml')

# Public marketing landing page. Existing login and customer routes remain unchanged.
from flask import request, Response
from pathlib import Path
_AUTOMAKE_HOME = (Path(__file__).parent / 'templates' / 'public_home.html').read_text(encoding='utf-8')
@app.before_request
def automake_public_homepage():
    if request.path == '/' and request.method in ('GET', 'HEAD'):
        return Response(_AUTOMAKE_HOME, mimetype='text/html')

import db_resilience  # noqa: F401
import gmail_connect  # noqa: F401
import search_overrides  # noqa: F401
import contractor_intent  # noqa: F401
import places_diagnostic  # noqa: F401
import permit_leads  # noqa: F401
import local_jobs  # noqa: F401
import rag_research  # noqa: F401
import smart_search  # noqa: F401
import background_research  # noqa: F401
import automation_monitor  # noqa: F401
import provider_circuit_breaker  # noqa: F401
import outreach_automation  # noqa: F401
import production_e2e  # noqa: F401
import operator_e2e_ui  # noqa: F401
import gmail_reconciliation  # noqa: F401
import v1_orchestration  # noqa: F401
import lead_recovery  # noqa: F401
import operator_inbound_ui  # noqa: F401
import operator_conversation_import  # noqa: F401
import outreach_scheduler  # noqa: F401
import db_diagnostic  # noqa: F401
import provider_acceptance_ui  # noqa: F401
import customer_demo  # noqa: F401
import customer_dashboard  # noqa: F401
import customer_auth  # noqa: F401
import google_drive_connect  # noqa: F401
import crm_catalog_api  # noqa: F401
import crm_oauth_api  # noqa: F401

import workspace_security  # noqa: F401
import src.selection_workflows  # noqa: F401
import src.email_workflows  # noqa: F401
import src.campaign_reporting  # noqa: F401
import src.progressive_campaign  # noqa: F401
import src.owned_research  # noqa: F401
import omniscope_integration  # noqa: F401

# The invoice API is dormant until the payment/provisioning control plane is configured.
from app import db
from src.customer_provisioning import register_invoice_provisioning
from outreach_automation import _operator_session_authorized, _csrf_token, _csrf_ok
from workspace_security import current_workspace, OWNER
register_invoice_provisioning(app, db,
    owner_session=lambda: _operator_session_authorized() and current_workspace() == OWNER,
    csrf_token=_csrf_token, csrf_ok=_csrf_ok)
from src.job_apply import register_job_apply
register_job_apply(app, db,
    owner_session=lambda: _operator_session_authorized() and current_workspace() == OWNER,
    csrf_token=_csrf_token, csrf_ok=_csrf_ok)
from src.projects import register_projects
register_projects(app, db,
    owner_session=lambda: _operator_session_authorized() and current_workspace() == OWNER,
    csrf_token=_csrf_token, csrf_ok=_csrf_ok)
from src.owner_invoices import register_owner_invoices
register_owner_invoices(app, db,
    owner_session=lambda: _operator_session_authorized() and current_workspace() == OWNER,
    csrf_token=_csrf_token, csrf_ok=_csrf_ok)
with app.app_context():
    db.create_all()

rag_research.init_rag_tables()

from owner_test_cleanup import run_startup_cleanup
run_startup_cleanup()

from configured_campaign import start_configured_campaign
start_configured_campaign()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=10000)
