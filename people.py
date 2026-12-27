"""Skill profiles, student directory, teammate board and reports."""
import notify
from flask import abort, flash, g, redirect, render_template, request, url_for

def init(app, q, x, login_required, log, now):
    def teacher():
        return bool(q("SELECT 1 FROM teachers WHERE user_id=?", (g.user["id"],), one=True))

    def text(name, limit):
        return request.form.get(name, "").strip()[:limit]

    @app.route("/people", methods=["GET", "POST"])
    @login_required
    def people():
        if request.method == "POST":
            link = text("link", 200)
            if link and not link.startswith(("https://", "http://")):
                link = "https://" + link
            x("""INSERT INTO bios(user_id,bio,skills,learning,link) VALUES(?,?,?,?,?)
              ON CONFLICT(user_id) DO UPDATE SET bio=excluded.bio, skills=excluded.skills,
              learning=excluded.learning, link=excluded.link""",
              (g.user["id"], text("bio", 300), text("skills", 150), text("learning", 150), link))
            flash("Profile saved.", "ok")
            return redirect(url_for("people"))
        term = request.args.get("q", "").strip()[:50]
        rows = q("""SELECT u.username, b.bio, b.skills, b.learning FROM bios b JOIN users u ON u.id=b.user_id
                    WHERE u.id NOT IN (SELECT user_id FROM suspended)
                    AND instr(lower(u.username||' '||b.skills||' '||b.learning), lower(?))
                    ORDER BY u.username""", (term,))
        mine = q("SELECT * FROM bios WHERE user_id=?", (g.user["id"],), one=True)
        following = q("""SELECT u.username, p.id AS pid, p.name FROM follows f JOIN users u ON u.id=f.target_id
                         LEFT JOIN projects p ON p.owner_id=u.id AND p.id IN (SELECT project_id FROM showcase)
                         WHERE f.user_id=? AND u.id NOT IN (SELECT user_id FROM suspended)
                         ORDER BY u.username, p.id DESC""", (g.user["id"],))
        shared = {}
        for r in following:
            projects = shared.setdefault(r["username"], [])
            if r["pid"]:
                projects.append((r["pid"], r["name"]))
        return render_template("people.html", following=shared, rows=rows, mine=mine, term=term)

    @app.route("/follow/<name>", methods=["POST"])
    @login_required
    def follow(name):
        uid = g.user["id"]
        u = q("SELECT id, username FROM users WHERE username=? AND id NOT IN (SELECT user_id FROM suspended)",
              (name,), one=True) or abort(404)
        if u["id"] == uid:
            abort(400)
        if q("SELECT 1 FROM follows WHERE user_id=? AND target_id=?", (uid, u["id"]), one=True):
            x("DELETE FROM follows WHERE user_id=? AND target_id=?", (uid, u["id"]))
        else:
            x("INSERT INTO follows(user_id,target_id) VALUES(?,?)", (uid, u["id"]))
            notify.add(x, now, u["id"], f"{g.user['username']} followed you", f"/u/{g.user['username']}")
        return redirect(url_for("profile", name=u["username"]))

    @app.route("/teams", methods=["GET", "POST"])
    @login_required
    def teams():
        uid = g.user["id"]
        if request.method == "POST":
            f, action = request.form, request.form.get("action")
            if action == "post":
                pid, need = f.get("project", type=int), text("need", 300)
                if not q("SELECT 1 FROM members WHERE project_id=? AND user_id=? AND role='owner'", (pid, uid), one=True):
                    abort(403)
                if need:
                    x("INSERT OR IGNORE INTO teamups(project_id,need,created) VALUES(?,?,?)", (pid, need, now()))
                    x("UPDATE teamups SET need=? WHERE project_id=?", (need, pid))
            else:
                t = q("SELECT * FROM teamups WHERE id=?", (f.get("post", type=int),), one=True) or abort(404)
                owner = q("SELECT 1 FROM members WHERE project_id=? AND user_id=? AND role='owner'",
                          (t["project_id"], uid), one=True)
                if action == "ask":
                    x("INSERT OR IGNORE INTO joinreqs(post_id,user_id,note) VALUES(?,?,?)", (t["id"], uid, text("note", 200)))
                    for m in q("SELECT user_id FROM members WHERE project_id=? AND role='owner'", (t["project_id"],)):
                        notify.add(x, now, m["user_id"], f"{g.user['username']} asked to join your team", "/teams")
                    flash("Request sent. The project owner will see it here.", "ok")
                elif action == "close" and (owner or teacher()):
                    x("DELETE FROM teamups WHERE id=?", (t["id"],))
                elif action in ("accept", "decline") and owner:
                    who = f.get("user", type=int)
                    r = q("""SELECT u.username FROM joinreqs j JOIN users u ON u.id=j.user_id
                             WHERE j.post_id=? AND j.user_id=?""", (t["id"], who), one=True) or abort(404)
                    if action == "accept":
                        x("INSERT OR IGNORE INTO members(project_id,user_id,role) VALUES(?,?,'member')", (t["project_id"], who))
                        log(t["project_id"], f"added {r['username']} to the project")
                        notify.add(x, now, who, "Your request to join a team was accepted", f"/p/{t['project_id']}/")
                    x("DELETE FROM joinreqs WHERE post_id=? AND user_id=?", (t["id"], who))
                else:
                    abort(403)
            return redirect(url_for("teams"))
        posts = q("""SELECT t.*, p.name, u.username,
                       EXISTS(SELECT 1 FROM members WHERE project_id=p.id AND user_id=? AND role='owner') AS owner,
                       EXISTS(SELECT 1 FROM members WHERE project_id=p.id AND user_id=?) AS member,
                       EXISTS(SELECT 1 FROM joinreqs WHERE post_id=t.id AND user_id=?) AS asked
                     FROM teamups t JOIN projects p ON p.id=t.project_id JOIN users u ON u.id=p.owner_id
                     WHERE u.id NOT IN (SELECT user_id FROM suspended) ORDER BY t.id DESC""", (uid, uid, uid))
        asks = q("""SELECT j.*, u.username FROM joinreqs j JOIN users u ON u.id=j.user_id
                    WHERE u.id NOT IN (SELECT user_id FROM suspended)""")
        owned = q("""SELECT p.id, p.name FROM members m JOIN projects p ON p.id=m.project_id
                     WHERE m.user_id=? AND m.role='owner'""", (uid,))
        return render_template("teams.html", posts=posts, asks=asks, owned=owned, teacher=teacher())

    @app.route("/report", methods=["POST"])
    @login_required
    def report():
        kind, target = request.form.get("kind"), text("target", 40)
        if kind not in ("profile", "team", "help") or not target:
            abort(400)
        x("INSERT OR IGNORE INTO reports(reporter,kind,target,at) VALUES(?,?,?,?)", (g.user["id"], kind, target, now()))
        flash("Reported. A teacher will look at it.", "ok")
        return redirect(url_for({"team": "teams", "help": "help_list", "profile": "people"}[kind]))

    @app.route("/reports", methods=["GET", "POST"])
    @login_required
    def reports():
        if not teacher():
            abort(403)
        if request.method == "POST":
            r = q("SELECT * FROM reports WHERE id=?", (request.form.get("id", type=int),), one=True) or abort(404)
            if request.form.get("action") == "remove":
                if r["kind"] == "team":
                    x("DELETE FROM teamups WHERE id=?", (r["target"],))
                elif r["kind"] == "help":
                    x("DELETE FROM answers WHERE question_id=?", (r["target"],))
                    x("DELETE FROM questions WHERE id=?", (r["target"],))
                else:
                    x("DELETE FROM bios WHERE user_id=(SELECT id FROM users WHERE username=?)", (r["target"],))
            x("DELETE FROM reports WHERE kind=? AND target=?", (r["kind"], r["target"]))
            return redirect(url_for("reports"))
        rows = q("""SELECT r.*, u.username, t.need FROM reports r JOIN users u ON u.id=r.reporter
                    LEFT JOIN teamups t ON r.kind='team' AND t.id=r.target ORDER BY r.id""")
        return render_template("reports.html", rows=rows)
