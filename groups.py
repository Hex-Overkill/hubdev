"""Study groups: mixed-ability groups inside a class, balanced by XP."""
from flask import abort, flash, g, redirect, request, url_for
import notify

def init(app, q, x, login_required, now):
    @app.route("/study-groups", methods=["POST"])
    @login_required
    def make_groups():
        cid = request.form.get("class", type=int)
        if not q("SELECT 1 FROM classes WHERE id=? AND teacher_id=?", (cid, g.user["id"]), one=True):
            abort(403)
        size = min(max(request.form.get("size", 3, type=int), 3), 5)
        ids = [r["user_id"] for r in q("""SELECT e.user_id, COALESCE(SUM(p.points),0) pts FROM enrolled e
                   LEFT JOIN xp p ON p.user_id=e.user_id
                   WHERE e.class_id=? AND e.user_id NOT IN (SELECT user_id FROM suspended)
                   GROUP BY e.user_id ORDER BY pts DESC, e.user_id""", (cid,))]
        if len(ids) < 2:
            flash("A team needs at least 2 students to make groups.", "error")
            return redirect(url_for("teacher"))
        count = -(-len(ids) // size)  # round up
        x("DELETE FROM study_groups WHERE class_id=?", (cid,))
        x("DELETE FROM group_posts WHERE class_id=?", (cid,))  # new groups must not see old messages
        for i, uid in enumerate(ids):
            row, col = divmod(i, count)  # snake draft spreads high and low XP across groups
            num = (col if row % 2 == 0 else count - 1 - col) + 1
            x("INSERT INTO study_groups(class_id,user_id,num) VALUES(?,?,?)", (cid, uid, num))
            notify.add(x, now, uid, "You have a study group.", f"/classes/{cid}")
        flash(f"Made {count} study group{'' if count == 1 else 's'}.", "ok")
        return redirect(url_for("class_view", cid=cid))

    @app.route("/classes/<int:cid>/group/<int:num>", methods=["POST"])
    @login_required
    def group_post(cid, num):
        uid = g.user["id"]
        owner = bool(q("SELECT 1 FROM classes WHERE id=? AND teacher_id=?", (cid, uid), one=True))
        member = q("""SELECT 1 FROM study_groups s JOIN enrolled e ON e.class_id=s.class_id AND e.user_id=s.user_id
                      WHERE s.class_id=? AND s.num=? AND s.user_id=?""", (cid, num, uid), one=True)
        if not (owner or member):
            abort(403)
        delete = request.form.get("delete", type=int)
        if delete:
            x("DELETE FROM group_posts WHERE id=? AND class_id=? AND num=? AND (user_id=? OR ?)",
              (delete, cid, num, uid, owner))
        elif body := request.form.get("body", "").strip()[:500]:
            x("INSERT INTO group_posts(class_id,num,user_id,body,at) VALUES(?,?,?,?,?)", (cid, num, uid, body, now()))
        return redirect(url_for("class_view", cid=cid, _anchor=f"group-{num}"))

    def group_messages(cid, num):
        """The latest 30 messages, oldest first. Call only for groups the viewer may see."""
        return q("""SELECT p.*, u.username FROM group_posts p JOIN users u ON u.id=p.user_id
                    WHERE p.class_id=? AND p.num=? ORDER BY p.id DESC LIMIT 30""", (cid, num))[::-1]

    app.jinja_env.globals["group_messages"] = group_messages

    def study_groups(cid, owner):
        """All groups for the teacher; a student sees only their own."""
        rows = q("""SELECT s.num, s.user_id, u.username FROM study_groups s JOIN users u ON u.id=s.user_id
                    JOIN enrolled e ON e.class_id=s.class_id AND e.user_id=s.user_id
                    WHERE s.class_id=? ORDER BY s.num, u.username""", (cid,))
        mine = next((r["num"] for r in rows if r["user_id"] == g.user["id"]), None)
        groups = {}
        for r in rows:
            if owner or r["num"] == mine:
                groups.setdefault(r["num"], []).append(r["username"])
        return groups

    app.jinja_env.globals["study_groups"] = study_groups
