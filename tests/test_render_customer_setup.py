from types import SimpleNamespace
from unittest.mock import Mock

from src.render_customer_setup import Config, SetupError, advance_job, _service

T = "a"*20
EMAIL = "customer@example.com"
CFG = Config("tea-abc", "evm-abc", "a"*40, "client", "secret",
             "https://automakeai.live/oauth/google/callback", "master-key-with-at-least-32-characters", 3)


def record(state="queued"):
    invoice = SimpleNamespace(id="AM-"+T, customer_email=EMAIL)
    job = SimpleNamespace(state=state, render_resources={"database":"automake-customer-"+T+"-db",
                          "web":"automake-customer-"+T})
    return invoice, job


def test_timeout_after_create_is_not_retried():
    inv, job = record()
    states = []
    db = SimpleNamespace(session=Mock())
    db.session.commit.side_effect = lambda: states.append(job.state)
    render = Mock()
    render.call.side_effect = [[], SetupError("render_response_unconfirmed")]
    advance_job(CFG, render, inv, job, db)
    advance_job(CFG, render, inv, job, db)
    assert states == ["db_creating", "setup_review"]
    assert [call.args[0] for call in render.call.call_args_list] == ["GET","POST"]
    assert job.render_resources["issue"] == "render_response_unconfirmed"


def test_interrupted_create_never_reissues_paid_request():
    inv, job = record("web_creating")
    render, db = Mock(), Mock()
    advance_job(CFG, render, inv, job, db)
    assert job.state == "setup_review"
    render.call.assert_not_called()


def test_new_service_has_only_fresh_customer_settings():
    render = Mock()
    name = "automake-customer-"+T
    render.call.side_effect = [[], {"internalConnectionString":"postgresql://new:test@dpg-new-a/db"},
       {"service":{"id":"srv-new","name":name,"ownerId":"tea-abc","environmentId":"evm-abc",
                   "serviceDetails":{"url":f"https://{name}.onrender.com"}}}]
    assert _service(CFG, render, T, EMAIL, "dpg-new") == "srv-new"
    payload = render.call.call_args.kwargs["json"]
    env = {i["key"]:i["value"] for i in payload["envVars"]}
    assert env["GMAIL_FROM_EMAIL"] == EMAIL and env["AUTOMAKE_CUSTOMER_ID"] == T
    assert env["SECRET_KEY"] != env["OPERATOR_CONTROL_TOKEN"]
    assert not ({"GOOGLE_REFRESH_TOKEN", "GMAIL_ACCESS_TOKEN", "OPENAI_API_KEY", "HUNTER_API_KEY",
                 "AUTOMAKE_GOOGLE_BROKER_KEY", "AUTOMAKE_PROVISIONER_RENDER_KEY", "AUTOMAKE_CUSTOMER_OUTREACH_ENABLED"} & env.keys())
    assert "environmentGroupIds" not in payload


def test_public_readiness_does_not_unlock_without_verified_database(monkeypatch):
    inv, job = record("web_created")
    job.render_resources["web_id"] = "srv-new"
    render, db = Mock(), Mock()
    monkeypatch.setattr("src.render_customer_setup._web_live", lambda *a:False)
    advance_job(CFG, render, inv, job, db)
    assert job.state == "web_created"
    assert "verified_customer_web_url" not in job.render_resources
    monkeypatch.setattr("src.render_customer_setup._web_live", lambda *a:True)
    advance_job(CFG, render, inv, job, db)
    assert job.state == "google_ready" and job.render_resources["verified_customer_web_url"].endswith(".onrender.com")
