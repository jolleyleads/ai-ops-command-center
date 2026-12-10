"""Fail-closed worker for paid AutoMake invoices. The web app never runs it inline."""
import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests
from sqlalchemy import func, text

from src.customer_google_broker import customer_origin, tenant_key, valid_broker_url

API = "https://api.render.com/v1"
REPO = "https://github.com/jolleyleads/ai-ops-command-center"
LOCK = 420193603
PENDING = ("db_creating", "web_creating")
ACTIVE = ("queued", "db_created", "web_created", *PENDING)


class SetupError(RuntimeError):
    pass


@dataclass
class Config:
    owner: str
    environment: str
    release_sha: str
    google_client: str
    google_secret: str = field(repr=False)
    google_callback: str
    broker_key: str = field(repr=False)
    max_workspaces: int

    @classmethod
    def from_env(cls):
        if (os.getenv("AUTOMAKE_CUSTOMER_PROVISIONER_ENABLED") != "true"
                or os.getenv("AUTOMAKE_CUSTOMER_INSTANCE") == "true"
                or os.getenv("AUTOMAKE_CUSTOMER_GOOGLE_APPROVED") != "true"):
            raise SetupError("provisioning_not_enabled")
        config = cls(*(os.getenv(k, "") for k in (
            "AUTOMAKE_RENDER_WORKSPACE_ID", "AUTOMAKE_RENDER_ENVIRONMENT_ID",
            "AUTOMAKE_CUSTOMER_RELEASE_SHA", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
            "AUTOMAKE_GOOGLE_BROKER_CALLBACK", "AUTOMAKE_GOOGLE_BROKER_KEY")),
            max_workspaces=int(os.getenv("AUTOMAKE_MAX_PROVISIONED_CUSTOMERS", "0")))
        if (not re.fullmatch(r"tea-[a-z0-9]+", config.owner)
                or not re.fullmatch(r"evm-[a-z0-9]+", config.environment)
                or not re.fullmatch(r"[0-9a-f]{40}", config.release_sha)
                or not valid_broker_url(config.google_callback)
                or not config.google_client or not config.google_secret
                or len(config.broker_key) < 32 or not 1 <= config.max_workspaces <= 100):
            raise SetupError("provisioning_configuration_incomplete")
        return config


class Render:
    def __init__(self, key):
        if not key:
            raise SetupError("render_key_missing")
        self.http = requests.Session()
        self.http.headers.update({"Authorization": "Bearer " + key, "Accept": "application/json"})

    def call(self, method, path, **kwargs):
        try:
            response = self.http.request(method, API+path, timeout=(5, 12),
                                         allow_redirects=False, **kwargs)
            if not 200 <= response.status_code < 300:
                raise SetupError("render_http_" + str(response.status_code))
            return response.json()
        except (requests.RequestException, ValueError):
            raise SetupError("render_response_unconfirmed") from None


def _update(job, db, state, **changes):
    job.render_resources = {**job.render_resources, **changes}
    job.state = state
    db.session.commit()


def _database(cfg, render, name):
    match = render.call("GET", "/postgres", params={"ownerId":cfg.owner, "name":name, "limit":20})
    if any((row.get("postgres") or {}).get("name") == name for row in match):
        raise SetupError("database_name_already_present")
    result = render.call("POST", "/postgres", json={"name":name, "ownerId":cfg.owner,
        "environmentId":cfg.environment, "plan":"basic_256mb", "region":"oregon",
        "version":"16", "databaseName":"automake_"+name.removeprefix("automake-customer-").removesuffix("-db"), "diskSizeGB":1, "enableDiskAutoscaling":False, "ipAllowList":[]})
    database_id = result.get("id", "")
    if (result.get("name") != name or (result.get("owner") or {}).get("id") != cfg.owner
            or result.get("environmentId") != cfg.environment
            or not re.fullmatch(r"dpg-[a-z0-9]+(?:-a)?", database_id)):
        raise SetupError("database_receipt_unconfirmed")
    return database_id


def _service(cfg, render, tenant, email, database_id):
    name = "automake-customer-" + tenant
    match = render.call("GET", "/services", params={"ownerId":cfg.owner, "name":name, "limit":20})
    if any((row.get("service") or {}).get("name") == name for row in match):
        raise SetupError("service_name_already_present")
    conn = render.call("GET", f"/postgres/{database_id}/connection-info")
    url = conn.get("internalConnectionString", "")
    parsed = urlsplit(url)
    if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {database_id, database_id+"-a"}:
        raise SetupError("internal_database_url_unconfirmed")
    if parsed.scheme == "postgres":
        url = "postgresql:" + url.split(":", 1)[1]
    # Never clone an environment group or copy personal grants and provider keys.
    env = {"AUTOMAKE_CUSTOMER_INSTANCE":"true","AUTOMAKE_CUSTOMER_ID":tenant,
        "AUTOMAKE_CUSTOMER_EMAIL":email, "DATABASE_URL":url,
        "AUTOMAKE_GOOGLE_TENANT_KEY":tenant_key(cfg.broker_key, tenant),
        "GOOGLE_CLIENT_ID":cfg.google_client, "GOOGLE_CLIENT_SECRET":cfg.google_secret,
        "AUTOMAKE_GOOGLE_BROKER_CALLBACK":cfg.google_callback, "GMAIL_FROM_EMAIL":email,
        "SECRET_KEY":secrets.token_urlsafe(48), "OPERATOR_CONTROL_TOKEN":secrets.token_urlsafe(48)}
    payload = {"name":name, "type":"web_service", "ownerId":cfg.owner, "environmentId":cfg.environment,
        "repo":REPO, "branch":"main", "autoDeployTrigger":"off",
        "envVars":[{"key":k,"value":v} for k,v in env.items()],
        "serviceDetails":{"runtime":"python", "region":"oregon", "plan":"starter",
            "healthCheckPath":"/api/health", "envSpecificDetails":{
            "buildCommand":"pip install -r requirements.txt", "startCommand":"gunicorn commercial_app:app"}}}
    result = render.call("POST", "/services", json=payload).get("service", {})
    service_id = result.get("id", "")
    if (result.get("name") != name or result.get("ownerId") != cfg.owner
            or result.get("environmentId") != cfg.environment
            or not re.fullmatch(r"srv-[a-z0-9]+", service_id)
            or (result.get("serviceDetails") or {}).get("url") != customer_origin(tenant)):
        raise SetupError("service_receipt_unconfirmed")
    return service_id


def _web_live(cfg, render, tenant, service_id):
    results = render.call("GET", f"/services/{service_id}/deploys", params={"limit":10})
    if results and (results[0].get("deploy") or {}).get("status") in {"build_failed", "update_failed", "pre_deploy_failed"}:
        raise SetupError("customer_app_deploy_failed")
    if not any((d.get("deploy") or {}).get("status")=="live"
               and ((d.get("deploy") or {}).get("commit") or {}).get("id")==cfg.release_sha
               for d in results):
        return False
    challenge = secrets.token_urlsafe(32)
    url = customer_origin(tenant)+"/api/customer-instance/readiness"
    try:
        res = requests.get(url, params={"challenge":challenge}, timeout=(5, 8), allow_redirects=False)
        if res.status_code != 200:
            return False
        expected = hmac.new(tenant_key(cfg.broker_key, tenant).encode(), challenge.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(str(res.json().get("proof", "")), expected)
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return False


def advance_job(cfg, render, inv, job, db):
    """Precommit every paid write; uncertain creates require review, never retry."""
    tenant = inv.id[3:]
    data = job.render_resources
    if inv.id != "AM-" + tenant or data.get("web") != "automake-customer-" + tenant or data.get("database") != "automake-customer-" + tenant + "-db" or not re.fullmatch(r"[0-9a-f]{20}", tenant):
        return _update(job, db, "setup_review", issue="invalid_resource_plan")
    if job.state == "queued":
        _update(job, db, "db_creating")
        try:
            resource = _database(cfg, render, data["database"])
        except SetupError as e:
            return _update(job, db, "setup_review", issue=str(e))
        return _update(job, db, "db_created", database_id=resource)
    if job.state == "db_created":
        dbid = data.get("database_id", "")
        if not re.fullmatch(r"dpg-[a-z0-9]+(?:-a)?", dbid):
            return _update(job, db, "setup_review", issue="invalid_database_id")
        try:
            provider_db = render.call("GET", f"/postgres/{dbid}")
        except SetupError:
            return  # Read-only check is safe to retry.
        if (provider_db.get("name") != data.get("database")
                or (provider_db.get("owner") or {}).get("id") != cfg.owner
                or provider_db.get("environmentId") != cfg.environment
                or provider_db.get("databaseName") != "automake_" + tenant
                or provider_db.get("region") != "oregon"):
            return _update(job, db, "setup_review", issue="database_identity_mismatch")
        if provider_db.get("status") != "available":
            return
        _update(job, db, "web_creating")
        try:
            service = _service(cfg, render, tenant, inv.customer_email, dbid)
        except SetupError as e:
            return _update(job, db, "setup_review", issue=str(e))
        return _update(job, db, "web_created", web_id=service)
    if job.state == "web_created":
        service = data.get("web_id", "")
        if not re.fullmatch(r"srv-[a-z0-9]+", service):
            return _update(job, db, "setup_review", issue="invalid_web_id")
        try:
            ready = _web_live(cfg, render, tenant, service)
        except SetupError as e:
            if str(e) == "customer_app_deploy_failed":
                return _update(job, db, "setup_review", issue=str(e))
            return
        if ready:
            return _update(job, db, "google_ready", verified_customer_web_url=customer_origin(tenant))
    if job.state in PENDING:
        return _update(job, db, "setup_review", issue="previous_create_interrupted")


def run_once(db, invoice_model, provisioning_model, cfg, render):
    """Single writer, a small installation cap, and one durable stage per run."""
    if db.engine.dialect.name != "postgresql":
        raise SetupError("requires_controller_postgres")
    with db.engine.connect() as lock:
        if not lock.execute(text("SELECT pg_try_advisory_lock(:lock)"), {"lock":LOCK}).scalar():
            return
        try:
            provisioned = db.session.query(func.count()).select_from(provisioning_model).filter(
                provisioning_model.state != "queued").scalar()
            allowed = ACTIVE if provisioned < cfg.max_workspaces else tuple(x for x in ACTIVE if x!="queued")
            result = (db.session.query(invoice_model, provisioning_model)
                .join(provisioning_model, provisioning_model.invoice_id==invoice_model.id)
                .filter(provisioning_model.state.in_(allowed))
                .order_by(provisioning_model.state=="queued", provisioning_model.verified_at)
                .first())
            if result:
                advance_job(cfg, render, result[0], result[1], db)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:lock)"), {"lock":LOCK})
