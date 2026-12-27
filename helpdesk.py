"""Help requests: ask, answer, and reward the answer that helped."""
from datetime import date
import notify
from flask import abort, flash, g, redirect, render_template, request, url_for

def init(app, q, x, login_required, now):
    @app.route("/help", methods=["GET", "POST"])
    @login_required
    def help_list():
        if request.method == "POST":
            title, body = request.form.get("title", "").strip()[:150], request.form.get("body", "").strip()[:2000]
            if title:
                qid = x("INSERT INTO questions(user_id,title,body,at) VALUES(?,?,?,?)", (g.user["id"], title, body, now()))
                return redirect(url_for("help_view", qid=qid))
        rows = q("""SELECT h.*, u.username, (SELECT COUNT(*) FROM answers a WHERE a.question_id=h.id) AS n
                    FROM questions h JOIN users u ON u.id=h.user_id
                    ORDER BY h.solved IS NOT NULL, h.id DESC LIMIT 200""")
        return render_template("help.html", rows=rows)

    @app.route("/help/<int:qid>", methods=["GET", "POST"])
    @login_required
    def help_view(qid):
        item = q("SELECT h.*, u.username FROM questions h JOIN users u ON u.id=h.user_id WHERE h.id=?",
                 (qid,), one=True) or abort(404)
        uid = g.user["id"]
        teacher = bool(q("SELECT 1 FROM teachers WHERE user_id=?", (uid,), one=True))
        mates = q("""SELECT DISTINCT o.user_id FROM study_groups me
                     JOIN study_groups o ON o.class_id=me.class_id AND o.num=me.num AND o.user_id!=me.user_id
                     JOIN enrolled e ON e.class_id=o.class_id AND e.user_id=o.user_id
                     JOIN enrolled mine ON mine.class_id=me.class_id AND mine.user_id=me.user_id
                     WHERE me.user_id=? AND o.user_id NOT IN (SELECT user_id FROM suspended)""", (item["user_id"],))
        can_ask = item["user_id"] == uid and not item["solved"] and bool(mates)
        if request.method == "POST":
            action = request.form.get("action")
            if action == "answer":
                if body := request.form.get("body", "").strip()[:2000]:
                    x("INSERT INTO answers(question_id,user_id,body,at) VALUES(?,?,?,?)", (qid, uid, body, now()))
                    notify.add(x, now, item["user_id"], f"{g.user['username']} answered: {item['title']}", f"/help/{qid}")
            elif action == "ask_group":
                if not can_ask:
                    abort(403)
                for m in mates:
                    notify.add(x, now, m["user_id"], f"{g.user['username']} needs help: {item['title']}", f"/help/{qid}")
                flash("Your study group has been asked.", "ok")
            else:
                a = q("SELECT * FROM answers WHERE id=? AND question_id=?",
                      (request.form.get("answer", type=int), qid), one=True) or abort(404)
                if action == "solved" and item["user_id"] == uid and a["user_id"] != uid and not item["solved"]:
                    x("UPDATE questions SET solved=? WHERE id=?", (a["id"], qid))
                    # one award per helper, per asker, per day, so two friends can't farm points
                    x("INSERT OR IGNORE INTO xp(user_id,reason,points) VALUES(?,?,10)",
                      (a["user_id"], f"help:{uid}:{date.today()}"))
                    notify.add(x, now, a["user_id"], f"Your answer solved: {item['title']}", f"/help/{qid}")
                    flash("Marked as solved.", "ok")
                elif action == "delete" and (teacher or a["user_id"] == uid):
                    x("DELETE FROM answers WHERE id=?", (a["id"],))
                else:
                    abort(403)
            return redirect(url_for("help_view", qid=qid))
        answers = q("""SELECT a.*, u.username FROM answers a JOIN users u ON u.id=a.user_id
                       WHERE a.question_id=? ORDER BY a.id""", (qid,))
        return render_template("question.html", item=item, answers=answers, teacher=teacher, can_ask=can_ask)
