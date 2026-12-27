"""In-app notifications."""
from flask import g, render_template

def add(x, now, uid, text, url):
    if uid != g.user["id"]:
        # an unread notice with the same text and link is not repeated
        x("""INSERT INTO notes(user_id,text,url,at) SELECT ?,?,?,? WHERE NOT EXISTS
             (SELECT 1 FROM notes WHERE user_id=? AND text=? AND url=? AND seen=0)""",
          (uid, text, url, now(), uid, text, url))

def init(app, q, x, login_required):
    @app.context_processor
    def unread_notes():
        if not g.get("user"):
            return {}
        row = q("SELECT COUNT(*) n FROM notes WHERE user_id=? AND seen=0", (g.user["id"],), one=True)
        return {"note_count": row["n"]}

    @app.route("/notifications")
    @login_required
    def notifications():
        rows = q("SELECT * FROM notes WHERE user_id=? ORDER BY id DESC LIMIT 50", (g.user["id"],))
        x("UPDATE notes SET seen=1 WHERE user_id=?", (g.user["id"],))
        return render_template("notifications.html", rows=rows)
