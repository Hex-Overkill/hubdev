"""Classes, join codes, assignments, grading and class leaderboards."""
import base64, io, os, secrets, zipfile
from datetime import date
from flask import abort, flash, g, redirect, render_template, request, send_file, url_for

def init(app, q, x, login_required, latest_files, project_dir):
    def one(sql, *args):
        return q(sql, args, one=True)

    def get_class(cid):
        """The class, plus whether the current user teaches it. Outsiders get 404."""
        c = one("SELECT * FROM classes WHERE id=?", cid) or abort(404)
        owner = c["teacher_id"] == g.user["id"]
        if not owner and not one("SELECT 1 FROM enrolled WHERE class_id=? AND user_id=?", cid, g.user["id"]):
            abort(404)
        return c, owner

    @app.route("/classes", methods=["GET", "POST"])
    @login_required
    def classes():
        uid = g.user["id"]
        teacher = bool(one("SELECT 1 FROM teachers WHERE user_id=?", uid))
        if request.method == "POST":
            name, code = request.form.get("name", "").strip()[:60], request.form.get("code", "").strip().upper()
            join = request.form.get("join", type=int)
            row = None
            if name:  # anyone can create a team; private unless "public" is chosen
                cid = x("INSERT INTO classes(name,code,teacher_id,public) VALUES(?,?,?,?)",
                        (name, secrets.token_hex(4).upper(), uid, int(request.form.get("kind") == "public")))
                return redirect(url_for("class_view", cid=cid))
            if join:  # joining by id only works for public teams
                row = one("SELECT id FROM classes WHERE id=? AND public=1", join)
            elif code:
                row = one("SELECT id FROM classes WHERE code=?", code)
            if not row:
                flash("No team has that invite code." if code else "That team isn't open to join.", "error")
                return redirect(url_for("classes"))
            x("""INSERT OR IGNORE INTO enrolled(class_id,user_id)
                 SELECT id, ? FROM classes WHERE id=? AND teacher_id<>?""", (uid, row["id"], uid))
            return redirect(url_for("class_view", cid=row["id"]))
        rows = q("""SELECT * FROM classes WHERE teacher_id=? OR id IN
                    (SELECT class_id FROM enrolled WHERE user_id=?) ORDER BY name""", (uid, uid))
        open_teams = q("""SELECT c.id, c.name, u.username FROM classes c JOIN users u ON u.id=c.teacher_id
                          WHERE c.public=1 AND c.teacher_id<>? AND u.id NOT IN (SELECT user_id FROM suspended)
                          AND c.id NOT IN (SELECT class_id FROM enrolled WHERE user_id=?)
                          ORDER BY c.name""", (uid, uid))
        return render_template("classes.html", rows=rows, open_teams=open_teams)

    @app.route("/classes/<int:cid>", methods=["GET", "POST"])
    @login_required
    def class_view(cid):
        c, owner = get_class(cid)
        if request.method == "POST":
            if not owner:
                abort(403)
            title, due = request.form.get("title", "").strip()[:80], request.form.get("due", "")
            try:
                due = date.fromisoformat(due).isoformat()
            except ValueError:
                due = ""
            if title and due:
                x("INSERT INTO assignments(class_id,title,brief,due) VALUES(?,?,?,?)",
                  (cid, title, request.form.get("brief", "")[:2000], due))
            return redirect(url_for("class_view", cid=cid))
        tasks = q("SELECT * FROM assignments WHERE class_id=? ORDER BY due", (cid,))
        board = q("""SELECT u.username, COALESCE(SUM(x.points),0) pts FROM enrolled e
                     JOIN users u ON u.id=e.user_id LEFT JOIN xp x ON x.user_id=u.id
                     WHERE e.class_id=? GROUP BY u.id ORDER BY pts DESC""", (cid,))
        return render_template("class.html", c=c, owner=owner, tasks=tasks, board=board)

    @app.route("/assignments/<int:aid>", methods=["GET", "POST"])
    @login_required
    def assignment(aid):
        a = one("SELECT * FROM assignments WHERE id=?", aid) or abort(404)
        c, owner = get_class(a["class_id"])
        uid = g.user["id"]
        if request.method == "POST" and not owner:
            pid = request.form.get("project", type=int)
            if not one("SELECT 1 FROM members WHERE project_id=? AND user_id=?", pid, uid):
                abort(403)
            buf, size = io.BytesIO(), 0
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:  # snapshot: later edits don't count
                for f in latest_files(pid):
                    path = os.path.join(project_dir(pid), f["stored_name"])
                    size += os.path.getsize(path)
                    if size > 5 * 1024 * 1024:
                        flash("A submission must be under 5 MB.", "error")
                        return redirect(url_for("assignment", aid=aid))
                    z.write(path, f["path"])
            x("""INSERT OR REPLACE INTO handins(assignment_id,user_id,snapshot,late,grade,feedback)
                 VALUES(?,?,?,?,'','')""", (aid, uid, buf.getvalue(), date.today().isoformat() > a["due"]))
            flash("Submitted.", "ok")
            return redirect(url_for("assignment", aid=aid))
        sql = """SELECT h.id, h.late, h.grade, h.feedback, u.username FROM handins h
                 JOIN users u ON u.id=h.user_id WHERE h.assignment_id=?"""
        subs = q(sql + ("" if owner else " AND h.user_id=?"), (aid,) if owner else (aid, uid))
        mine = q("""SELECT p.id, p.name FROM projects p JOIN members m ON m.project_id=p.id
                    WHERE m.user_id=?""", (uid,))
        return render_template("assignment.html", a=a, c=c, owner=owner, subs=subs, mine=mine)

    def handin(hid):
        h = one("SELECT * FROM handins WHERE id=?", hid) or abort(404)
        a = one("SELECT * FROM assignments WHERE id=?", h["assignment_id"])
        _, owner = get_class(a["class_id"])
        if not owner and h["user_id"] != g.user["id"]:
            abort(404)
        return h, owner

    @app.route("/handins/<int:hid>/grade", methods=["POST"])
    @login_required
    def grade_handin(hid):
        h, owner = handin(hid)
        if not owner:
            abort(403)
        x("UPDATE handins SET grade=?, feedback=? WHERE id=?",
          (request.form.get("grade", "")[:20], request.form.get("feedback", "")[:1000], hid))
        flash("Grade saved.", "ok")
        if request.form.get("back") == "teacher":
            return redirect(url_for("teacher", _anchor="grade", **{"class": request.args.get("class", type=int)}))
        return redirect(url_for("assignment", aid=h["assignment_id"]))

    @app.route("/handins/<int:hid>/<any(run,zip):what>")
    @login_required
    def open_handin(hid, what):
        h, _ = handin(hid)
        if what == "zip":
            return send_file(io.BytesIO(h["snapshot"]), as_attachment=True, download_name=f"submission-{hid}.zip")
        with zipfile.ZipFile(io.BytesIO(h["snapshot"])) as z:
            files = {n: base64.b64encode(z.read(n)).decode() for n in z.namelist()}
        return render_template("runner.html", files=files), {
            "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-modals"}
