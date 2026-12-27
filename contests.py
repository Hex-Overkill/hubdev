"""Timed contests. Times use the server computer's clock."""
import random
from datetime import datetime
from flask import abort, g, redirect, render_template, request, url_for
import grader

def init(app, q, x, login_required, all_tasks):
    def now():
        return datetime.now().isoformat(timespec="seconds")

    def is_teacher():
        return bool(g.get("user") and q("SELECT 1 FROM teachers WHERE user_id=?", (g.user["id"],), one=True))

    def locked():
        """Challenges reserved for a contest that hasn't ended."""
        return {k for r in q("SELECT tasks FROM contests WHERE ends > ?", (now(),)) for k in r["tasks"].split(",")}

    app.context_processor(lambda: {"locked": set() if is_teacher() else locked()})

    @app.before_request
    def guard_reserved():
        if request.endpoint == "challenge" and request.view_args["key"] in locked() and not is_teacher():
            abort(403, "This challenge is reserved for a contest.")

    @app.route("/contests", methods=["GET", "POST"])
    @login_required
    def contests():
        teacher = is_teacher()
        if request.method == "POST":
            if not teacher:
                abort(403)
            try:
                start = datetime.fromisoformat(request.form["starts"]).isoformat(timespec="seconds")
                end = datetime.fromisoformat(request.form["ends"]).isoformat(timespec="seconds")
                keys = [k for k in request.form.getlist("tasks") if k in all_tasks()]
                title = request.form["title"].strip()[:80]
                if not (title and keys and start < end):
                    raise ValueError
            except (ValueError, KeyError):
                abort(400, "Give a title, at least one challenge, and an end after the start.")
            x("INSERT INTO contests(title,starts,ends,tasks) VALUES(?,?,?,?)", (title, start, end, ",".join(keys)))
            return redirect(url_for("contests"))
        rows = q("SELECT * FROM contests ORDER BY starts DESC")
        return render_template("contests.html", rows=rows, teacher=teacher, tasks=all_tasks(), now=now())

    def load(cid):
        return q("SELECT * FROM contests WHERE id=?", (cid,), one=True) or abort(404)

    @app.route("/contests/<int:cid>")
    @login_required
    def contest(cid):
        c, t = load(cid), now()
        board = q("""SELECT u.username, SUM(s.points) pts, COUNT(*) solved, MAX(s.at) last FROM solves s
                     JOIN users u ON u.id=s.user_id WHERE s.contest_id=? GROUP BY u.id
                     ORDER BY pts DESC, last""", (cid,))
        done = {r["task"] for r in q("SELECT task FROM solves WHERE contest_id=? AND user_id=?", (cid, g.user["id"]))}
        state = "upcoming" if t < c["starts"] else "ended" if t >= c["ends"] else "live"
        keys = [] if state == "upcoming" else c["tasks"].split(",")
        return render_template("contest.html", c=c, state=state, keys=keys, tasks=all_tasks(), done=done, board=board)

    @app.route("/contests/<int:cid>/<key>", methods=["GET", "POST"])
    @login_required
    def contest_task(cid, key):
        c, task = load(cid), all_tasks().get(key) or abort(404)
        started = now()
        if key not in c["tasks"].split(",") or not c["starts"] <= started < c["ends"]:
            abort(403, "This contest task isn't open.")
        code, result = task["starter"], None
        if request.method == "POST":
            code = request.form.get("code", "")[:20000]
            cases = task.get("cases") or [task["case"](random) for _ in range(5)]
            try:
                got = grader.grade(task["lang"], code, [case[0] for case in cases])
                passed = sum(a == b for a, (_, b) in zip(got, cases))
                result = f"Passed {passed} of {len(cases)} tests."
                if passed == len(cases):  # counted by the time it was submitted
                    x("INSERT OR IGNORE INTO solves VALUES(?,?,?,?,?)",
                      (cid, g.user["id"], key, task["points"], started))
                    result += " Solved."
            except grader.GradeError as e:
                result = str(e)
        t = dict(task, deadline="", brief=task["brief"] + f"\n\nContest ends {c['ends'].replace('T', ' ')}.")
        return render_template("challenge.html", t=t, code=code, result=result)
