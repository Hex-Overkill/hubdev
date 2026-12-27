"""Faster pages on a school network: compression, browser caching and database indexes."""
import gzip
import os
import sqlite3
from flask import request

INDEXES = {"notes": "user_id, seen", "answers": "question_id", "submissions": "user_id, at",
           "handins": "assignment_id, user_id", "study_groups": "class_id, user_id", "group_posts": "class_id, num"}
TEXT_TYPES = ("text/", "application/json", "application/javascript", "image/svg+xml")

def init(app, db_path):
    db = sqlite3.connect(db_path)
    db.execute("PRAGMA journal_mode=WAL")  # readers no longer wait while someone else saves
    for table, cols in INDEXES.items():
        try:
            db.execute(f"CREATE INDEX IF NOT EXISTS idx_{table} ON {table}({cols})")
        except sqlite3.OperationalError as e:
            app.logger.warning("Index on %s skipped: %s", table, e)
    db.commit()
    db.close()

    @app.url_defaults
    def version_static(endpoint, values):
        # the address changes when the file does, so browsers can safely keep it for a long time
        if endpoint == "static" and "filename" in values:
            try:
                values["v"] = int(os.path.getmtime(os.path.join(app.static_folder, values["filename"])))
            except OSError:
                pass

    @app.after_request
    def shrink(res):
        if request.endpoint == "static" and "v" in request.args and res.status_code in (200, 304):
            res.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        if (res.status_code != 200 or "gzip" not in request.accept_encodings
                or "Content-Encoding" in res.headers or "Content-Disposition" in res.headers and request.endpoint != "static"
                or not (res.mimetype or "").startswith(TEXT_TYPES)
                or (res.is_streamed and request.endpoint != "static")):
            return res
        res.direct_passthrough = False
        data = res.get_data()
        if len(data) < 500:
            return res
        res.set_data(gzip.compress(data, 6))
        res.headers["Content-Encoding"] = "gzip"
        res.vary.add("Accept-Encoding")
        tag = res.get_etag()[0]
        if tag:
            res.set_etag(tag, weak=True)
        return res
