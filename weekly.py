"""A contest created automatically each week (Monday to Monday, server clock)."""
from datetime import date, datetime, time, timedelta
from flask import request

PREFIX = "Weekly challenge "

def init(app, q, x, all_tasks):
    @app.before_request
    def ensure_this_week():
        if request.endpoint not in ("contests", "challenges", "challenge", "profile"):
            return
        monday = date.today() - timedelta(days=date.today().weekday())
        title = PREFIX + monday.isoformat()
        keys = sorted(all_tasks())
        key = keys[monday.toordinal() // 7 % len(keys)]  # a different one each week
        start = datetime.combine(monday, time()).isoformat(timespec="seconds")
        end = datetime.combine(monday + timedelta(days=7), time()).isoformat(timespec="seconds")
        x("""INSERT INTO contests(title,starts,ends,tasks) SELECT ?,?,?,?
             WHERE NOT EXISTS (SELECT 1 FROM contests WHERE title=?)""", (title, start, end, key, title))

def wins(q, uid):
    """Number of finished weekly challenges this user solved first."""
    ended = q("SELECT id FROM contests WHERE title LIKE ? AND ends <= ?",
              (PREFIX + "%", datetime.now().isoformat(timespec="seconds")))
    total = 0
    for c in ended:
        top = q("SELECT user_id FROM solves WHERE contest_id=? ORDER BY at LIMIT 1", (c["id"],), one=True)
        total += bool(top and top["user_id"] == uid)
    return total
