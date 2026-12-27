"""Team battles inside a class: random teams, scored on XP earned since the battle began."""
import random
from flask import abort, g, redirect, request, url_for

NAMES = ["Red", "Blue", "Green", "Gold"]

def init(app, q, x, login_required):
    @app.route("/classes/<int:cid>/teams", methods=["POST"])
    @login_required
    def make_teams(cid):
        if not q("SELECT 1 FROM classes WHERE id=? AND teacher_id=?", (cid, g.user["id"]), one=True):
            abort(403)
        count = min(max(request.form.get("count", 2, type=int), 2), 4)
        ids = [r["user_id"] for r in q("SELECT user_id FROM enrolled WHERE class_id=?", (cid,))]
        random.shuffle(ids)
        x("DELETE FROM teams WHERE class_id=?", (cid,))
        for i, uid in enumerate(ids):
            x("INSERT INTO teams(class_id,user_id,team,since) VALUES(?,?,?,datetime('now'))",
              (cid, uid, NAMES[i % count]))
        return redirect(url_for("class_view", cid=cid))

    def standings(cid):
        rows = q("""SELECT t.team, u.username, COALESCE(SUM(p.points),0) pts FROM teams t
                    JOIN users u ON u.id=t.user_id
                    LEFT JOIN xp p ON p.user_id=t.user_id AND p.at >= t.since
                    WHERE t.class_id=? GROUP BY t.user_id""", (cid,))
        teams = {}
        for r in rows:
            teams.setdefault(r["team"], []).append((r["username"], r["pts"]))
        # average per member, so uneven team sizes stay fair
        return sorted(((name, round(sum(p for _, p in m) / len(m), 1), m) for name, m in teams.items()),
                      key=lambda t: -t[1])

    app.jinja_env.globals["standings"] = standings
