"""Showcase: owners publish a project; signed-in users can run, like and comment."""
import base64, os
from flask import abort, g, redirect, render_template, request, url_for

def init(app, q, x, login_required, latest_files, project_dir):
    def published(pid):
        return q("""SELECT p.id, p.name, p.owner_id FROM showcase s JOIN projects p ON p.id=s.project_id
                    WHERE p.id=?""", (pid,), one=True) or abort(404)

    def is_teacher():
        return bool(q("SELECT 1 FROM teachers WHERE user_id=?", (g.user["id"],), one=True))

    @app.route("/showcase")
    @login_required
    def showcase():
        rows = q("""SELECT p.id, p.name, u.username,
              (SELECT COUNT(*) FROM likes l WHERE l.project_id=p.id) likes
            FROM showcase s JOIN projects p ON p.id=s.project_id JOIN users u ON u.id=p.owner_id
            ORDER BY likes DESC, p.id DESC""")
        mine = q("""SELECT p.id, p.name, s.project_id IS NOT NULL AS live FROM projects p
                    LEFT JOIN showcase s ON s.project_id=p.id WHERE p.owner_id=?""", (g.user["id"],))
        return render_template("showcase.html", rows=rows, mine=mine)

    @app.route("/showcase/toggle/<int:pid>", methods=["POST"])
    @login_required
    def showcase_toggle(pid):
        p = q("SELECT owner_id FROM projects WHERE id=?", (pid,), one=True) or abort(404)
        live = q("SELECT 1 FROM showcase WHERE project_id=?", (pid,), one=True)
        # Only the owner can publish; the owner or a teacher can take it down
        if p["owner_id"] != g.user["id"] and not (live and is_teacher()):
            abort(403)
        x("DELETE FROM showcase WHERE project_id=?" if live else
          "INSERT INTO showcase(project_id) VALUES(?)", (pid,))
        return redirect(url_for("showcase"))

    @app.route("/showcase/<int:pid>", methods=["GET", "POST"])
    @login_required
    def showcase_view(pid):
        p = published(pid)
        if request.method == "POST":
            if "like" in request.form:
                x("INSERT OR IGNORE INTO likes(project_id,user_id) VALUES(?,?)", (pid, g.user["id"]))
            elif body := " ".join(f"{label}: {v}" for label, key in (("What works", "works"), ("One thing to try", "try"))
                                 if (v := request.form.get(key, "").strip()))[:500]:
                x("INSERT INTO showcase_comments(project_id,user_id,body) VALUES(?,?,?)", (pid, g.user["id"], body))
            return redirect(url_for("showcase_view", pid=pid))
        likes = q("SELECT COUNT(*) n FROM likes WHERE project_id=?", (pid,), one=True)["n"]
        notes = q("""SELECT c.id, c.body, c.user_id, u.username FROM showcase_comments c
                     JOIN users u ON u.id=c.user_id WHERE c.project_id=? ORDER BY c.id""", (pid,))
        return render_template("showcase_view.html", p=p, likes=likes, notes=notes, teacher=is_teacher())

    @app.route("/showcase/comment/<int:cid>/delete", methods=["POST"])
    @login_required
    def delete_comment(cid):
        c = q("SELECT * FROM showcase_comments WHERE id=?", (cid,), one=True) or abort(404)
        if c["user_id"] != g.user["id"] and not is_teacher():
            abort(403)
        x("DELETE FROM showcase_comments WHERE id=?", (cid,))
        return redirect(url_for("showcase_view", pid=c["project_id"]))

    @app.route("/showcase/<int:pid>/run")
    @login_required
    def showcase_run(pid):
        published(pid)
        files, size = {}, 0
        for r in latest_files(pid):
            with open(os.path.join(project_dir(pid), r["stored_name"]), "rb") as fh:
                data = fh.read()
            size += len(data)
            if size > 10 * 1024 * 1024:
                abort(413)
            files[r["path"]] = base64.b64encode(data).decode()
        return render_template("runner.html", files=files), {
            "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-modals"}
