"""CSV progress report for teachers."""
import csv, io
from flask import Response, abort, g

def init(app, q, login_required):
    @app.route("/teacher/report.csv")
    @login_required
    def progress_report():
        if not q("SELECT 1 FROM teachers WHERE user_id=?", (g.user["id"],), one=True):
            abort(403)
        rows = q("""SELECT u.username,
              (SELECT COALESCE(SUM(points),0) FROM xp WHERE user_id=u.id) xp,
              (SELECT COUNT(*) FROM xp WHERE user_id=u.id AND reason LIKE 'task:%') solved,
              (SELECT COUNT(*) FROM xp WHERE user_id=u.id AND reason LIKE 'lesson:%') lessons,
              (SELECT COUNT(*) FROM submissions WHERE user_id=u.id) attempts,
              (SELECT MAX(at) FROM xp WHERE user_id=u.id) last_xp
            FROM users u WHERE u.id NOT IN (SELECT user_id FROM teachers) ORDER BY u.username""")
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["username", "xp", "challenges solved", "lessons done", "challenge attempts", "last XP (UTC)"])
        for r in rows:
            name = r["username"]
            # stop spreadsheets reading a name as a formula
            w.writerow(["'" + name if name[0] in "=+-@" else name, *list(r)[1:]])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=progress.csv"})
