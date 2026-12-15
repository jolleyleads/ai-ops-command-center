"""Private project workspace; project content is never sent to an AI or outreach workflow."""
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

from flask import jsonify, request, send_file
from sqlalchemy import func
from sqlalchemy.orm import deferred
from werkzeug.utils import secure_filename

FILE_LIMIT = 5 * 1024 * 1024
PROJECT_LIMIT = 25 * 1024 * 1024


def register_projects(app, db, *, owner_session, csrf_token, csrf_ok):
    class Project(db.Model):
        __tablename__ = "owner_project"
        id = db.Column(db.String(32), primary_key=True)
        title = db.Column(db.String(120), nullable=False)
        notes = db.Column(db.Text, nullable=False, default="")
        created_at = db.Column(db.DateTime, nullable=False,
                               default=lambda: datetime.now(timezone.utc))

    class Item(db.Model):
        __tablename__ = "owner_project_item"
        id = db.Column(db.String(32), primary_key=True)
        project_id = db.Column(db.String(32), db.ForeignKey("owner_project.id"), nullable=False, index=True)
        folder_id = db.Column(db.String(32), nullable=True)
        name = db.Column(db.String(160), nullable=False)
        kind = db.Column(db.String(10), nullable=False)
        size = db.Column(db.Integer, nullable=False, default=0)
        contents = deferred(db.Column(db.LargeBinary))

    def error(message, status):
        return jsonify(error=message), status

    @app.before_request
    def projects_permissions():
        if not request.path.startswith("/api/operator/projects"):
            return None
        if not owner_session():
            return error("Sign in to your AutoMake owner workspace.", 401)
        if request.content_length and request.content_length > FILE_LIMIT + 65536:
            return error("Request exceeds the project size limit.", 413)
        if request.method in {"POST", "PUT"} and not csrf_ok():
            return error("Refresh Projects before saving.", 403)
        return None

    @app.after_request
    def projects_no_cache(response):
        if request.path.startswith("/api/operator/projects"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def fields():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @app.route("/api/operator/projects", methods=["GET", "POST"])
    def project_index():
        if request.method == "GET":
            rows = db.session.query(Project.id, Project.title).order_by(Project.created_at.desc()).all()
            return jsonify(projects=[dict(id=row.id, title=row.title) for row in rows],
                           csrf_token=csrf_token())
        if request.content_length and request.content_length > 4096:
            return error("Project details are too large.", 413)
        title = fields().get("title")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            return error("Enter a project name of up to 120 characters.", 400)
        if Project.query.count() >= 40:
            return error("This workspace has reached its 40-project limit.", 409)
        project = Project(id=uuid4().hex, title=title.strip())
        db.session.add(project)
        db.session.commit()
        return jsonify(id=project.id), 201

    @app.route("/api/operator/projects/<project_id>", methods=["GET", "PUT"])
    def project_detail(project_id):
        project = db.session.get(Project, project_id)
        if project is None:
            return error("Project not found.", 404)
        if request.method == "PUT":
            if request.content_length and request.content_length > 150000:
                return error("Project notes are too large.", 413)
            notes = fields().get("notes")
            if not isinstance(notes, str) or len(notes) > 12000:
                return error("Enter up to 12,000 characters of notes.", 400)
            project.notes = notes
            db.session.commit()
            return jsonify(ok=True)
        rows = Item.query.filter_by(project_id=project_id).order_by(Item.name, Item.id).all()
        return jsonify(id=project.id, title=project.title, notes=project.notes,
                       items=[dict(id=i.id, folder_id=i.folder_id, name=i.name, kind=i.kind, size=i.size)
                              for i in rows])

    @app.post("/api/operator/projects/<project_id>/items")
    def project_add_item(project_id):
        project = Project.query.filter_by(id=project_id).with_for_update().first()
        if project is None:
            return error("Project not found.", 404)
        items = Item.query.filter_by(project_id=project_id)
        if items.count() >= 100:
            return error("This project has reached its 100-item limit.", 409)
        if request.content_length and request.content_length > FILE_LIMIT + 65536:
            return error("Choose a file up to 5 MB.", 413)
        if request.is_json:
            name = fields().get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
                return error("Enter a folder name of up to 120 characters.", 400)
            if items.filter_by(kind="folder", name=name.strip()).first():
                return error("That folder already exists.", 409)
            item = Item(id=uuid4().hex, project_id=project_id, name=name.strip(), kind="folder")
        else:
            upload = request.files.get("file")
            name = secure_filename(upload.filename or "") if upload else ""
            if not name or len(name) > 160:
                return error("Choose a file with a valid name.", 400)
            folder_id = request.form.get("folder_id") or None
            if folder_id and not items.filter_by(id=folder_id, kind="folder").first():
                return error("Folder not found for this project.", 404)
            raw = upload.read(FILE_LIMIT + 1)
            if not raw or len(raw) > FILE_LIMIT:
                return error("Choose a non-empty file up to 5 MB.", 413)
            used = items.with_entities(func.coalesce(func.sum(Item.size), 0)).scalar()
            if used + len(raw) > PROJECT_LIMIT:
                return error("This project has reached its 25 MB storage limit.", 409)
            item = Item(id=uuid4().hex, project_id=project_id, folder_id=folder_id,
                        name=name, kind="file", size=len(raw), contents=raw)
        db.session.add(item)
        db.session.commit()
        return jsonify(id=item.id), 201

    @app.get("/api/operator/projects/<project_id>/files/<item_id>")
    def project_download(project_id, item_id):
        item = Item.query.filter_by(project_id=project_id, id=item_id, kind="file").first()
        if item is None:
            return error("File not found.", 404)
        return send_file(BytesIO(item.contents), mimetype="application/octet-stream",
                         as_attachment=True, download_name=item.name, max_age=0)
