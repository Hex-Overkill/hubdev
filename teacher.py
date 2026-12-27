"""Teacher dashboard: create challenges with deadlines and review submissions."""
import json
from datetime import date, timedelta
from functools import wraps
import click
from flask import abort, flash, g, redirect, render_template, request, url_for
from tasks import TASKS
import notify

STARTERS = {"js": "function solve(x) {\n  \n}",
            "flask": "from flask import Flask\napp = Flask(__name__)\n\n"}

def init(app, q, x, login_required, now):
    def is_teacher():
        return bool(g.get("user") and q("SELECT 1 FROM teachers WHERE user_id=?", (g.user["id"],), one=True))

    @app.before_request
    def note_visit():
        if g.get("user") and request.endpoint != "static":
            day = date.today().isoformat()
            if not q("SELECT 1 FROM last_seen WHERE user_id=? AND day=?", (g.user["id"], day), one=True):
                x("INSERT OR REPLACE INTO last_seen(user_id,day) VALUES(?,?)", (g.user["id"], day))

    def all_tasks():
        tasks = dict(TASKS)
        for r in q("SELECT * FROM challenges ORDER BY id"):
            tasks[f"c{r['id']}"] = dict(title=r["title"], brief=r["brief"], lang=r["lang"], points=r["points"],
                                        starter=STARTERS[r["lang"]], cases=json.loads(r["cases"]),
                                        deadline=r["deadline"],
                                        closed=bool(r["deadline"]) and r["deadline"] < date.today().isoformat())
        return tasks

    app.context_processor(lambda: {"is_teacher": is_teacher()})

    def teacher_only(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not is_teacher():
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    @app.cli.command("make-teacher")
    @click.argument("username")
    def make_teacher(username):
        row = q("SELECT id FROM users WHERE username=?", (username,), one=True)
        if not row:
            raise click.ClickException("No such user. Register the account first.")
        x("INSERT OR IGNORE INTO teachers(user_id) VALUES(?)", (row["id"],))
        click.echo(f"{username} is now a teacher.")

    def overdue_work(picked):
        """Missing hand-ins from the last 30 days in this teacher's classes."""
        extra, args = (" AND c.id=?", (picked,)) if picked else ("", ())
        today = date.today()
        return q("""SELECT a.id AS aid, a.title, a.due, c.name, u.id AS uid, u.username
                    FROM assignments a JOIN classes c ON c.id=a.class_id
                    JOIN enrolled e ON e.class_id=c.id JOIN users u ON u.id=e.user_id
                    WHERE c.teacher_id=? AND a.due BETWEEN ? AND ?
                      AND u.id NOT IN (SELECT user_id FROM teachers)
                      AND u.id NOT IN (SELECT user_id FROM suspended)
                      AND NOT EXISTS (SELECT 1 FROM handins h WHERE h.assignment_id=a.id AND h.user_id=u.id)""" + extra +
                 " ORDER BY a.due DESC, u.username",
                 (g.user["id"], (today - timedelta(days=30)).isoformat(),
                  (today - timedelta(days=1)).isoformat()) + args)

    @app.route("/teacher/nudge-all", methods=["POST"])
    @teacher_only
    def nudge_all():
        picked = request.args.get("class", type=int)
        sent = 0
        for o in overdue_work(picked):
            text, url = f"Reminder: {o['title']} is overdue.", f"/assignments/{o['aid']}"
            if not q("SELECT 1 FROM notes WHERE user_id=? AND text=? AND url=? AND seen=0", (o["uid"], text, url), one=True):
                notify.add(x, now, o["uid"], text, url)
                sent += 1
        flash(f"Sent {sent} reminder{'' if sent == 1 else 's'}." if sent else "No new reminders to send.", "ok")
        return redirect(url_for("teacher", **{"class": picked}))

    @app.route("/teacher", methods=["GET", "POST"])
    @teacher_only
    def teacher():
        if request.method == "POST":
            f = request.form
            try:
                lang, points = f["lang"], int(f["points"])
                cases = json.loads(f["cases"])
                deadline = date.fromisoformat(f["deadline"]).isoformat() if f.get("deadline") else ""
                good = isinstance(cases, list) and cases and all(
                    isinstance(c, list) and len(c) == 2 and (
                        isinstance(c[0], list) if lang == "js" else
                        isinstance(c[0], str) and c[0].startswith("/") and isinstance(c[1], str))
                    for c in cases)
                if lang not in STARTERS or not 1 <= points <= 500 or not good or not f["title"].strip():
                    raise ValueError
                x("INSERT INTO challenges(title,brief,lang,points,cases,deadline) VALUES(?,?,?,?,?,?)",
                  (f["title"].strip(), f["brief"], lang, points, json.dumps(cases), deadline))
                flash("Challenge created.", "ok")
                return redirect(url_for("teacher"))
            except (ValueError, KeyError):
                flash("Check the title, points (1 to 500) and test cases.", "error")
        classes = q("SELECT id, name FROM classes WHERE teacher_id=? ORDER BY name", (g.user["id"],))
        picked = request.args.get("class", type=int)
        if picked not in [c["id"] for c in classes]:
            picked = None
        # picked is an int checked against this teacher's classes, so it is safe to put in SQL
        only = lambda col: f" AND {col} IN (SELECT user_id FROM enrolled WHERE class_id={picked})" if picked else ""
        in_class = f" AND c.id={picked}" if picked else ""
        subs = q("""SELECT s.*, u.username FROM submissions s JOIN users u ON u.id=s.user_id
                    WHERE 1=1""" + only("s.user_id") + """
                    ORDER BY s.id DESC LIMIT 200""")
        grading = q("""SELECT h.id, h.assignment_id, u.username, a.title, h.late FROM handins h
                       JOIN assignments a ON a.id=h.assignment_id JOIN classes c ON c.id=a.class_id
                       JOIN users u ON u.id=h.user_id
                       WHERE c.teacher_id=? AND COALESCE(h.grade,'')=''""" + in_class + " ORDER BY h.id", (g.user["id"],))
        waiting = q("""SELECT h.id, h.title, u.username FROM questions h JOIN users u ON u.id=h.user_id
                       WHERE NOT EXISTS (SELECT 1 FROM answers a WHERE a.question_id=h.id)""" + only("h.user_id") + " ORDER BY h.id")
        count = lambda sql: q(sql, one=True)["n"]
        stats = [("Students", count("SELECT COUNT(*) n FROM users WHERE id NOT IN (SELECT user_id FROM teachers)" + only("id")), "/people"),
                 ("Work to grade", len(grading), "#grade"),
                 ("Unanswered questions", len(waiting), "#questions"),
                 ("Open reports", count("SELECT COUNT(*) n FROM reports"), "/reports")]
        since = (date.today() - timedelta(days=7)).isoformat()
        stats[1:1] = [
            ("Active in the last 7 days", q("""SELECT COUNT(DISTINCT user_id) n FROM last_seen WHERE day>=?
                AND user_id NOT IN (SELECT user_id FROM teachers)""" + only("user_id"), (since,), one=True)["n"], "/people"),
            ("Submissions in the last 7 days",
             q("SELECT COUNT(*) n FROM submissions WHERE at>=?" + only("user_id"), (since,), one=True)["n"], "#subs")]
        week, fortnight = ((date.today() - timedelta(days=n)).isoformat() for n in (7, 14))
        behind = []
        for s in q("""SELECT u.id, u.username, l.day,
                        EXISTS(SELECT 1 FROM members m WHERE m.user_id=u.id) AS has_project,
                        EXISTS(SELECT 1 FROM submissions s WHERE s.user_id=u.id AND s.at>=?)
                          OR EXISTS(SELECT 1 FROM handins h WHERE h.user_id=u.id) AS has_work
                      FROM users u LEFT JOIN last_seen l ON l.user_id=u.id
                      WHERE u.id NOT IN (SELECT user_id FROM teachers)
                        AND u.id NOT IN (SELECT user_id FROM suspended)""" + only("u.id") + " ORDER BY u.username", (fortnight,)):
            why = []
            if not s["day"]:
                why.append("no visit recorded")
            elif s["day"] < week:
                why.append(f"last visit {s['day']}")
            if not s["has_project"]:
                why.append("no project yet")
            if not s["has_work"]:
                why.append("nothing handed in or submitted lately")
            if why:
                behind.append((s["username"], ", ".join(why), s["id"]))
        today, soon = date.today().isoformat(), (date.today() + timedelta(days=14)).isoformat()
        due = [(r["due"], f"{r['title']} ({r['name']}): {r['done']} of {r['total']} handed in", f"/assignments/{r['id']}")
               for r in q("""SELECT a.id, a.title, a.due, c.name,
                     (SELECT COUNT(*) FROM handins h WHERE h.assignment_id=a.id) AS done,
                     (SELECT COUNT(*) FROM enrolled e WHERE e.class_id=c.id) AS total
                   FROM assignments a JOIN classes c ON c.id=a.class_id
                   WHERE c.teacher_id=? AND a.due BETWEEN ? AND ?""" + in_class, (g.user["id"], today, soon))]
        for key, t in all_tasks().items():
            if today <= (t.get("deadline") or "") <= soon:
                n = q("SELECT COUNT(DISTINCT user_id) n FROM submissions WHERE task=?" + only("user_id"), (key,), one=True)["n"]
                due.append((t["deadline"], f"Challenge {t['title']}: {n} submitted", f"/challenges/{key}"))
        overdue = overdue_work(picked)
        return render_template("teacher.html", overdue=overdue, behind=behind, due=sorted(due), tasks=all_tasks(), subs=subs, form=request.form,
                               stats=stats, classes=classes, picked=picked, grading=grading, waiting=waiting)

    @app.route("/teacher/nudge/<int:uid>", methods=["POST"])
    @teacher_only
    def nudge(uid):
        student = q("""SELECT username FROM users WHERE id=? AND id NOT IN (SELECT user_id FROM teachers)
                       AND id NOT IN (SELECT user_id FROM suspended)""", (uid,), one=True)
        if not student:
            abort(404)
        text, url = "Your teacher sent you a reminder to check your team work.", "/classes"
        aid = request.form.get("assignment", type=int)
        if aid:
            a = q("""SELECT a.title FROM assignments a JOIN classes c ON c.id=a.class_id
                     JOIN enrolled e ON e.class_id=c.id
                     WHERE a.id=? AND c.teacher_id=? AND e.user_id=?""", (aid, g.user["id"], uid), one=True)
            if not a:
                abort(404)
            text, url = f"Reminder: {a['title']} is overdue.", f"/assignments/{aid}"
        if q("SELECT 1 FROM notes WHERE user_id=? AND text=? AND url=? AND seen=0", (uid, text, url), one=True):
            flash(f"{student['username']} has not read your last reminder yet.", "ok")
        else:
            notify.add(x, now, uid, text, url)
            flash(f"Reminder sent to {student['username']}.", "ok")
        return redirect(url_for("teacher", **{"class": request.args.get("class", type=int)}))

    @app.route("/teacher/delete/<int:cid>", methods=["POST"])
    @teacher_only
    def delete_challenge(cid):
        x("DELETE FROM challenges WHERE id=?", (cid,))
        flash("Challenge deleted. XP already earned stays.", "ok")
        return redirect(url_for("teacher"))

    return all_tasks
