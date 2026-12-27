"""Teacher tools for accounts and containers."""
import csv, glob, io, os, secrets, subprocess, time
from flask import abort, flash, g, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from security import recent

def docker(*args):
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=30)
        return r.stdout.split() if r.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired):
        return []

def boxes():
    return [n for n in docker("ps", "--format", "{{.Names}}") if n.startswith(("devhub-", "grade-"))]

def init(app, q, x, login_required, invite):
    def is_teacher(uid):
        return bool(q("SELECT 1 FROM teachers WHERE user_id=?", (uid,), one=True))

    @app.context_processor
    def announce():
        row = q("SELECT text FROM announcement WHERE id=1", one=True)
        return {"announcement": row["text"] if row else ""}

    @app.before_request
    def block_suspended():
        if g.get("user") and q("SELECT 1 FROM suspended WHERE user_id=?", (g.user["id"],), one=True):
            session.clear()
            abort(403, "This account is suspended. Ask your teacher.")

    @app.before_request
    def force_new_password():
        if (g.get("user") and request.endpoint not in ("password", "logout", "static")
                and q("SELECT 1 FROM must_change WHERE user_id=?", (g.user["id"],), one=True)):
            return redirect(url_for("password"))

    @app.route("/password", methods=["GET", "POST"])
    @login_required
    def password():
        if request.method == "POST":
            old, new = request.form.get("old", ""), request.form.get("new", "")
            tries = recent(("password", g.user["id"]), 300)
            if len(tries) >= 5:
                abort(429, "Too many wrong passwords. Wait 5 minutes.")
            if not check_password_hash(g.user["pw_hash"], old):
                tries.append(time.time())
                flash("The current password is wrong.", "error")
            elif len(new) < 6 or new == old:
                flash("Choose a different password with at least 6 characters.", "error")
            else:
                x("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(new), g.user["id"]))
                x("DELETE FROM must_change WHERE user_id=?", (g.user["id"],))
                flash("Password changed.", "ok")
                return redirect(url_for("dashboard"))
        return render_template("password.html")

    @app.route("/admin", methods=["GET", "POST"])
    @login_required
    def admin():
        if not is_teacher(g.user["id"]):
            abort(403)
        if request.method == "POST":
            action, uid = request.form.get("action"), request.form.get("user", type=int)
            if action == "stop-all":
                if names := boxes():
                    docker("rm", "-f", *names)
                flash(f"Stopped {len(names)} containers.", "ok")
            elif action == "announce":
                text = request.form.get("text", "").strip()[:300]
                x("DELETE FROM announcement")
                if text:
                    x("INSERT INTO announcement(id,text) VALUES(1,?)", (text,))
                flash("Announcement posted." if text else "Announcement cleared.", "ok")
            elif action == "unpublish":
                x("DELETE FROM showcase WHERE project_id=?", (request.form.get("project", type=int),))
                flash("Removed from the showcase. The project itself is unchanged.", "ok")
            elif action == "stop":
                if (name := request.form.get("box")) in boxes():
                    docker("rm", "-f", name)
                    flash(f"Stopped {name}.", "ok")
            elif action == "backup":
                tries = recent(("backup", g.user["id"]), 300)
                if len(tries) >= 5:
                    abort(429, "Too many wrong passwords. Wait 5 minutes.")
                if not check_password_hash(g.user["pw_hash"], request.form.get("password", "")):
                    tries.append(time.time())
                    flash("Enter your own password to download a backup.", "error")
                    return redirect(url_for("admin"))
                app.cli.commands["backup"].callback.__wrapped__()
                return send_file(max(glob.glob(os.path.join(app.root_path, "backups", "devhub-*.zip"))), as_attachment=True)
            elif action == "export":
                out = io.StringIO()
                w = csv.writer(out)
                w.writerow(["username", "joined", "projects"])
                w.writerows(tuple(r) for r in q("""SELECT u.username, u.created,
                    (SELECT COUNT(*) FROM members m WHERE m.user_id=u.id) FROM users u ORDER BY u.username"""))
                return send_file(io.BytesIO(out.getvalue().encode()), mimetype="text/csv",
                                 as_attachment=True, download_name="devhub-accounts.csv")
            else:
                u = q("SELECT * FROM users WHERE id=?", (uid,), one=True) or abort(404)
                if is_teacher(uid):  # teachers cannot take over each other
                    abort(403)
                if action == "reset":
                    pw = secrets.token_urlsafe(8)
                    x("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(pw), uid))
                    x("INSERT OR IGNORE INTO must_change(user_id) VALUES(?)", (uid,))
                    flash(f"Temporary password for {u['username']}: {pw} (shown only once)", "ok")
                elif action == "suspend":
                    x("INSERT OR IGNORE INTO suspended(user_id) VALUES(?)", (uid,))
                    if names := [n for n in boxes() if n.startswith("devhub-") and n.endswith(f"-{uid}")]:
                        docker("rm", "-f", *names)
                elif action == "restore":
                    x("DELETE FROM suspended WHERE user_id=?", (uid,))
            return redirect(url_for("teacher" if request.form.get("back") == "teacher" else "admin"))
        users = q("""SELECT u.id, u.username, s.user_id IS NOT NULL AS off, t.user_id IS NOT NULL AS teacher, u.created,
                     (SELECT COUNT(*) FROM members m WHERE m.user_id=u.id) AS n_projects
                     FROM users u LEFT JOIN suspended s ON s.user_id=u.id
                     LEFT JOIN teachers t ON t.user_id=u.id ORDER BY u.username""")
        stats = {label: q(f"SELECT COUNT(*) n FROM {table}", one=True)["n"] for label, table in
                 [("Accounts", "users"), ("Projects", "projects"), ("Posts", "posts"),
                  ("Submissions", "submissions"), ("Suspended", "suspended")]}
        shown = q("""SELECT p.id, p.name, u.username FROM showcase s JOIN projects p ON p.id=s.project_id
                     JOIN users u ON u.id=p.owner_id ORDER BY p.name""")
        return render_template("admin.html", users=users, running=boxes(), stats=stats, shown=shown, invite=invite)
