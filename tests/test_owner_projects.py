from io import BytesIO
from pathlib import Path

from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy

from src.projects import register_projects


def test_private_project_lifecycle():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True)
    db = SQLAlchemy(app)
    register_projects(app, db, owner_session=lambda: request.headers.get("X-Owner") == "test",
                      csrf_token=lambda: "token", csrf_ok=lambda: request.headers.get("X-CSRF-Token") == "token")
    with app.app_context():
        db.create_all()
    c = app.test_client()
    root = "/api/operator/projects"
    owner = {"X-Owner": "test"}
    write = {**owner, "X-CSRF-Token": "token"}
    assert c.get(root).status_code == 401
    assert c.post(root, json={"title": "Strategy"}, headers=owner).status_code == 403
    pid = c.post(root, json={"title": "Strategy"}, headers=write).json["id"]
    project = root + "/" + pid
    assert c.put(project, json={"notes": "Synthetic call notes"}, headers=write).status_code == 200
    folder = c.post(project + "/items", json={"name": "Scripts"}, headers=write).json["id"]
    uploaded = c.post(project + "/items", data={"folder_id": folder,
                      "file": (BytesIO(b"Sample outreach"), "script.txt")}, headers=write)
    assert uploaded.status_code == 201
    file_id = uploaded.json["id"]
    download = project + "/files/" + file_id
    assert c.get(download).status_code == 401
    details = c.get(project, headers=owner)
    assert details.json["notes"] == "Synthetic call notes"
    assert any(item["id"] == file_id and item["folder_id"] == folder for item in details.json["items"])
    assert "no-store" in details.headers["Cache-Control"]
    received = c.get(download, headers=owner)
    assert received.data == b"Sample outreach"
    assert received.headers["Content-Disposition"].startswith("attachment;")
    other = c.post(root, json={"title": "Another"}, headers=write).json["id"]
    assert c.get(root + "/" + other + "/files/" + file_id, headers=owner).status_code == 404
    assert c.post(root + "/" + other + "/items", data={"folder_id": folder,
                  "file": (BytesIO(b"sample"), "bad.txt")}, headers=write).status_code == 404


def test_projects_link_is_top_level():
    page = (Path(__file__).parents[1] / "demo/index.html").read_text()
    assert 'href="/static/projects.html"' in page.split('>Workflows</summary>', 1)[0]
