"""Invite code, login limits and backups."""
import glob, os, secrets, sqlite3, tempfile, time, zipfile
from flask import abort, request

HITS = {}  # key -> recent attempt times (reset when the server restarts)

def recent(key, window):
    HITS[key] = [t for t in HITS.get(key, []) if t > time.time() - window]
    return HITS[key]

def init(app, instance, db_path, uploads, invite):
    path = os.path.join(instance, "invite.txt")
    folder = os.path.join(os.path.dirname(instance), "backups")
    if not invite:  # registration is never left open
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write(secrets.token_hex(4))
        with open(path) as f:
            invite = f.read().strip()

    def login_keys():
        ip = request.remote_addr
        # per account: 5 failures; per address: 50, so one classroom isn't locked out
        return [((ip, request.form.get("username", "").strip().lower()), 5), ((ip,), 50)]

    @app.before_request
    def limit():
        if request.method != "POST":
            return
        if request.endpoint == "login" and any(len(recent(k, 300)) >= n for k, n in login_keys()):
            abort(429, "Too many failed logins. Wait 5 minutes.")
        if request.endpoint == "register":
            tries = recent(("register", request.remote_addr), 3600)
            if len(tries) >= 60:
                abort(429, "Too many sign-up attempts. Try again in an hour.")
            tries.append(time.time())

    @app.after_request
    def count_failures(res):
        if request.method == "POST" and request.endpoint == "login" and res.status_code == 200:
            for key, _ in login_keys():
                recent(key, 300).append(time.time())
        return res

    def backup():
        """Save the database and uploaded files to backups/."""
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, time.strftime("devhub-%Y%m%d-%H%M%S.zip"))
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            copy = os.path.join(tmp, "devhub.db")
            src, dst = sqlite3.connect(db_path), sqlite3.connect(copy)
            src.backup(dst)  # safe while the server is running
            src.close()
            dst.close()
            z.write(copy, "devhub.db")
            for root, _, files in os.walk(uploads):
                for name in files:
                    full = os.path.join(root, name)
                    z.write(full, os.path.relpath(full, instance))
        print("Saved", out)

    app.cli.command("backup")(backup)
    state = {"day": ""}

    @app.before_request
    def daily_backup():
        today = time.strftime("%Y%m%d")
        if state["day"] == today:
            return
        state["day"] = today
        try:
            if not glob.glob(os.path.join(folder, f"devhub-{today}-*.zip")):
                backup()
            for old in sorted(glob.glob(os.path.join(folder, "devhub-*.zip")))[:-14]:
                os.remove(old)
        except (OSError, sqlite3.Error) as e:
            app.logger.error("Daily backup failed: %s", e)

    return invite
