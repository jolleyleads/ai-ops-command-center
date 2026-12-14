import pytest
from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy
from src import job_apply


@pytest.fixture
def setup(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True)
    db = SQLAlchemy(app)
    job_apply.register_job_apply(app, db,
        owner_session=lambda: request.headers.get("X-Test-User") == "owner",
        csrf_token=lambda: "test-csrf", csrf_ok=lambda: request.headers.get("X-CSRF-Token") == "test-csrf")
    with app.app_context():
        db.create_all()
    calls = []
    def ai(*args):
        calls.append(args)
        return [{"id":1,"answer":"I built a booking workflow in Python.","missing":""},
                {"id":2,"answer":"Yes, I am a citizen."},
                {"id":3,"answer":"I have 9 years.","missing":"Years are not documented."}]
    monkeypatch.setattr(job_apply, "model_answers", ai)
    monkeypatch.setattr(job_apply, "resume_facts", lambda: "Python booking workflows")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key-not-a-real-secret")
    return app.test_client(), calls


ROOT = "/api/operator/job-apply"
OWNER = {"X-Test-User":"owner", "X-CSRF-Token":"test-csrf"}
BODY = {"title":"Automation Engineer", "company":"Fixture Employer",
        "url":"https://work.example.test/jobs?gh_jid=123&token=private#private",
        "questions":["Describe your Python experience.", "Are you a U.S. citizen?", "How many years of UiPath experience?"]}


def test_drafts_review_and_applied_tracking(setup):
    client, calls = setup
    r = client.post(ROOT+"/activate", json=BODY, headers=OWNER)
    assert r.status_code == 200
    data = r.json
    assert data["application"]["status"] == "review"
    assert data["application"]["url"] == "https://work.example.test/jobs?gh_jid=123"
    assert data["drafts"][0]["answer"] == "I built a booking workflow in Python."
    assert data["drafts"][1]["answer"] == ""
    assert data["drafts"][2]["answer"] == ""
    assert [q["id"] for q in calls[0][2]] == [1,3]
    assert r.headers["Cache-Control"] == "private, no-store"
    job = data["application"]["id"]
    endpoint = ROOT+"/"+job+"/applied"
    assert client.post(endpoint, json={"submitted":False}, headers=OWNER).status_code == 400
    assert client.get(ROOT, headers=OWNER).json["rows"][0]["status"] == "review"
    assert client.post(endpoint, json={"submitted":True}, headers=OWNER).json["application"]["status"] == "applied"
    assert client.post(ROOT+"/activate", json=BODY, headers=OWNER).json["application"]["status"] == "applied"
    assert len(client.get(ROOT, headers=OWNER).json["rows"]) == 1


def test_reject_unauthorized_and_invalid_inputs(setup):
    client, calls = setup
    assert client.get(ROOT).status_code == 403
    assert client.post(ROOT+"/activate", json=BODY, headers={"X-Test-User":"owner"}).status_code == 403
    assert client.post(ROOT+"/activate", json=BODY, headers=dict(OWNER, **{"Sec-Fetch-Site":"cross-site"})).status_code == 403
    for bad in ("javascript:alert(1)", "https://name:pass@valid.example/", "https://invalid.example:abc/"):
        assert client.post(ROOT+"/activate", json=dict(BODY,url=bad), headers=OWNER).status_code == 400
    assert not calls


def test_no_provider_call_for_manual_questions(setup, monkeypatch):
    client, calls = setup
    monkeypatch.delenv("OPENAI_API_KEY")
    assert client.post(ROOT+"/activate", json=BODY, headers=OWNER).status_code == 503
    r = client.post(ROOT+"/activate", json=dict(BODY,questions=["What salary do you expect?", "Do you need visa sponsorship?"]), headers=OWNER)
    assert r.status_code == 200 and not calls
    assert all(not d["answer"] for d in r.json["drafts"])


def test_provider_error_and_extra_context(setup, monkeypatch):
    client, calls = setup
    monkeypatch.setattr(job_apply, "resume_facts", lambda: "")
    assert client.post(ROOT+"/activate", json=BODY, headers=OWNER).status_code == 400
    response = client.post(ROOT+"/activate", json=dict(BODY,facts="Built Python APIs. me@example.test"), headers=OWNER)
    assert response.status_code == 200
    assert "me@example.test" not in calls[0][3]
    def fail(*args):
        raise RuntimeError("private provider diagnostic")
    monkeypatch.setattr(job_apply, "model_answers", fail)
    res = client.post(ROOT+"/activate", json=dict(BODY,facts="Built Python APIs."), headers=OWNER)
    assert res.status_code == 502 and "private provider diagnostic" not in res.get_data(as_text=True)
