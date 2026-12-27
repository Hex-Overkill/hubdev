"""Assignment starter files: the teacher attaches a project, students get their own copy."""
import io, os, zipfile
from flask import abort, flash, g, redirect, request, url_for

def init(app, q, x, login_required, latest_files, project_dir, save_version):
    def assignment(aid):
        a = q("""SELECT a.*, c.teacher_id FROM assignments a JOIN classes c ON c.id=a.class_id
                 WHERE a.id=?""", (aid,), one=True) or abort(404)
        owner = a["teacher_id"] == g.user["id"]
        if not owner and not q("SELECT 1 FROM enrolled WHERE class_id=? AND user_id=?",
                               (a["class_id"], g.user["id"]), one=True):
            abort(404)
        return a, owner

    app.jinja_env.globals["has_starter"] = lambda aid: bool(
        q("SELECT 1 FROM handouts WHERE assignment_id=?", (aid,), one=True))

    @app.route("/assignments/<int:aid>/starter", methods=["POST"])
    @login_required
    def set_starter(aid):
        _, owner = assignment(aid)
        pid = request.form.get("project", type=int)
        if not owner or not q("SELECT 1 FROM members WHERE project_id=? AND user_id=?", (pid, g.user["id"]), one=True):
            abort(403)
        buf, size = io.BytesIO(), 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in latest_files(pid):
                path = os.path.join(project_dir(pid), f["stored_name"])
                size += os.path.getsize(path)
                if size > 5 * 1024 * 1024:
                    abort(413)
                z.write(path, f["path"])
        x("INSERT OR REPLACE INTO handouts(assignment_id,snapshot) VALUES(?,?)", (aid, buf.getvalue()))
        flash("Starter files saved.", "ok")
        return redirect(url_for("assignment", aid=aid))

    @app.route("/assignments/<int:aid>/start", methods=["POST"])
    @login_required
    def start_assignment(aid):
        a, _ = assignment(aid)
        h = q("SELECT snapshot FROM handouts WHERE assignment_id=?", (aid,), one=True) or abort(404)
        uid, name = g.user["id"], f"{a['title']} (assignment {aid})"
        old = q("SELECT id FROM projects WHERE owner_id=? AND name=?", (uid, name), one=True)
        if old:  # never overwrite work already started
            return redirect(url_for("studio", pid=old["id"]))
        pid = x("INSERT INTO projects(name,description,owner_id,created) VALUES(?,'',?,datetime('now'))", (name, uid))
        x("INSERT INTO members(project_id,user_id,role) VALUES(?,?,'owner')", (pid, uid))
        with zipfile.ZipFile(io.BytesIO(h["snapshot"])) as z:
            for path in z.namelist():
                save_version(pid, path, z.read(path), "Starter file")
        return redirect(url_for("studio", pid=pid))
