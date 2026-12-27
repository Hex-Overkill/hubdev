"""
DevHub - a small private GitHub-style hub for you and your friends.

Projects (solo or joint), versioned file sharing, in-browser editing,
issues/tasks, a posts feed with photos and comments, and an ideas wall.

Run:   pip install -r requirements.txt && python app.py
Env:   INVITE_CODE=somesecret   (optional: required to register)
       PORT=5000
"""
import difflib
import io
import json
import os
import re
import shutil
import secrets
import sqlite3
import uuid
import zipfile
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from markupsafe import Markup, escape
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(BASE, "instance")
UPLOADS = os.path.join(INSTANCE, "uploads")
DB_PATH = os.path.join(INSTANCE, "devhub.db")
os.makedirs(UPLOADS, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100 MB per request
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

_key_file = os.path.join(INSTANCE, "secret_key")
if not os.path.exists(_key_file):
    with open(_key_file, "w") as fh:
        fh.write(secrets.token_hex(32))
with open(_key_file) as fh:
    app.secret_key = fh.read().strip()

INVITE_CODE = os.environ.get("INVITE_CODE", "").strip() or "devhub"
NOTE_COLORS = ["yellow", "pink", "blue", "green", "orange", "purple"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS handouts(assignment_id INTEGER PRIMARY KEY, snapshot BLOB);
CREATE TABLE IF NOT EXISTS study_groups(class_id INTEGER, user_id INTEGER, num INTEGER);
CREATE TABLE IF NOT EXISTS group_posts(id INTEGER PRIMARY KEY, class_id INTEGER, num INTEGER, user_id INTEGER, body TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS follows(user_id INTEGER, target_id INTEGER, UNIQUE(user_id, target_id));
CREATE TABLE IF NOT EXISTS teams(class_id INTEGER, user_id INTEGER, team TEXT, since TEXT);
CREATE TABLE IF NOT EXISTS suspended(user_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS contests(id INTEGER PRIMARY KEY, title TEXT, starts TEXT, ends TEXT, tasks TEXT);
CREATE TABLE IF NOT EXISTS solves(contest_id INTEGER, user_id INTEGER, task TEXT, points INTEGER, at TEXT,
  UNIQUE(contest_id, user_id, task));
CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY, name TEXT, code TEXT UNIQUE, teacher_id INTEGER, public INTEGER);
CREATE TABLE IF NOT EXISTS enrolled(class_id INTEGER, user_id INTEGER, UNIQUE(class_id, user_id));
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, class_id INTEGER, title TEXT, brief TEXT, due TEXT);
CREATE TABLE IF NOT EXISTS handins(id INTEGER PRIMARY KEY, assignment_id INTEGER, user_id INTEGER, snapshot BLOB,
  late INTEGER, grade TEXT, feedback TEXT, UNIQUE(assignment_id, user_id));
CREATE TABLE IF NOT EXISTS showcase(project_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS likes(project_id INTEGER, user_id INTEGER, UNIQUE(project_id, user_id));
CREATE TABLE IF NOT EXISTS showcase_comments(id INTEGER PRIMARY KEY, project_id INTEGER, user_id INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS teachers(user_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS last_seen(user_id INTEGER PRIMARY KEY, day TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, user_id INTEGER, text TEXT, url TEXT, at TEXT, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT, body TEXT, solved INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY AUTOINCREMENT, question_id INTEGER, user_id INTEGER, body TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS bios(user_id INTEGER PRIMARY KEY, bio TEXT, skills TEXT, learning TEXT, link TEXT,
  name TEXT, location TEXT, avatar TEXT);
CREATE TABLE IF NOT EXISTS teamups(id INTEGER PRIMARY KEY, project_id INTEGER UNIQUE REFERENCES projects(id) ON DELETE CASCADE, need TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS joinreqs(post_id INTEGER REFERENCES teamups(id) ON DELETE CASCADE, user_id INTEGER, note TEXT, UNIQUE(post_id, user_id));
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, reporter INTEGER, kind TEXT, target TEXT, at TEXT, UNIQUE(reporter, kind, target));
CREATE TABLE IF NOT EXISTS must_change(user_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS announcement(id INTEGER PRIMARY KEY CHECK(id=1), text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS challenges(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, brief TEXT,
  lang TEXT, points INTEGER, cases TEXT, deadline TEXT);
CREATE TABLE IF NOT EXISTS submissions(id INTEGER PRIMARY KEY, user_id INTEGER, task TEXT, code TEXT,
  passed INTEGER, total INTEGER, late INTEGER, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS xp(user_id INTEGER, reason TEXT, points INTEGER,
  at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, reason));
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
  pw_hash TEXT NOT NULL, created TEXT NOT NULL, phone TEXT);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '',
  owner_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'member', PRIMARY KEY(project_id, user_id));
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  path TEXT NOT NULL, UNIQUE(project_id, path));
CREATE TABLE IF NOT EXISTS versions(
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  version INTEGER NOT NULL, stored_name TEXT NOT NULL, size INTEGER NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id), message TEXT DEFAULT '',
  created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS post_media(
  id INTEGER PRIMARY KEY,
  post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  stored_name TEXT NOT NULL, name TEXT NOT NULL, ext TEXT NOT NULL, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ideas(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
  body TEXT DEFAULT '', color TEXT DEFAULT 'yellow', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS votes(
  idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY(idea_id, user_id));
CREATE TABLE IF NOT EXISTS issues(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
  body TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'open',
  assignee_id INTEGER REFERENCES users(id), created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comments(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, target_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
  created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen(
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  area TEXT NOT NULL, last_id INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(project_id, user_id, area));
CREATE TABLE IF NOT EXISTS activity(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL,
  created TEXT NOT NULL);

CREATE TRIGGER IF NOT EXISTS unpublish AFTER DELETE ON projects BEGIN
  DELETE FROM showcase WHERE project_id=OLD.id;
  DELETE FROM likes WHERE project_id=OLD.id;
  DELETE FROM showcase_comments WHERE project_id=OLD.id;
END;
"""


# ----------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def add_missing_columns(db):
    """CREATE TABLE IF NOT EXISTS leaves older tables as they are, so add any new columns."""
    fresh = sqlite3.connect(":memory:")
    fresh.executescript(SCHEMA)
    for (table,) in fresh.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        have = {r[1].lower() for r in db.execute(f'PRAGMA table_info("{table}")')}
        for _, name, kind, _, _, pk in fresh.execute(f'PRAGMA table_info("{table}")'):
            if have and name.lower() not in have and not pk:
                db.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {kind}')
    fresh.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    cols = [r[1] for r in db.execute("PRAGMA table_info(comments)")]
    if cols and "kind" not in cols:  # older databases: showcase owned the "comments" name
        db.execute("DROP TRIGGER IF EXISTS unpublish")
        db.execute("ALTER TABLE comments RENAME TO showcase_comments")
    add_missing_columns(db)
    db.executescript(SCHEMA)
    db.commit()
    db.close()


def q(sql, args=(), one=False):
    rows = get_db().execute(sql, args).fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def x(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def now():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M")


def log(pid, text):
    x("INSERT INTO activity(project_id,user_id,text,created) VALUES(?,?,?,?)",
      (pid, g.user["id"], text, now()))


# --------------------------------------------------------------- security
@app.before_request
def load_user_and_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    g.user = None
    if session.get("uid"):
        g.user = q("SELECT * FROM users WHERE id=?", (session["uid"],), one=True)
        if g.user is None:
            session.pop("uid", None)
    if request.method == "POST" and request.endpoint != "served":
        token = request.form.get("_csrf") or request.headers.get("X-CSRF", "")
        if not secrets.compare_digest(token, session["csrf"]):
            abort(400, "Bad CSRF token - reload the page and try again.")


@app.context_processor
def inject():
    return {
        "csrf": lambda: Markup(
            '<input type="hidden" name="_csrf" value="%s">' % session.get("csrf", "")),
        "me": g.get("user"),
        "unread": lambda area: unread(g.project["id"], area) if g.get("project") and g.get("user") else 0,
        "NOTE_COLORS": NOTE_COLORS,
    }


@app.template_filter("filesize")
def filesize(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- markdown
def render_md(text):
    """Small, safe Markdown renderer. All input is HTML-escaped first."""
    text = str(escape(text or "")).replace("\r\n", "\n")
    blocks = []

    def stash(html):
        blocks.append(html)
        return f"\x00{len(blocks) - 1}\x00"

    text = re.sub(r"```[^\n]*\n(.*?)```",
                  lambda m: stash(f'<pre class="code"><code>{m.group(1)}</code></pre>'), text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", lambda m: stash(f"<code>{m.group(1)}</code>"), text)

    def inline(t):
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
        t = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", t)
        t = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
                   r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>', t)
        return t

    out, para, lst = [], [], None

    def flush():
        if para:
            out.append("<p>" + inline("<br>".join(para)) + "</p>")
            para.clear()

    def close_list():
        nonlocal lst
        if lst:
            out.append(f"</{lst}>")
            lst = None

    for line in text.split("\n"):
        if not line.strip():
            flush(); close_list(); continue
        if re.fullmatch(r"\x00\d+\x00", line.strip()) and blocks[int(line.strip("\x00"))].startswith("<pre"):
            flush(); close_list(); out.append(line.strip()); continue
        m = re.match(r"(#{1,4})\s+(.*)", line)
        if m:
            flush(); close_list()
            n = len(m.group(1)) + 1
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>"); continue
        if re.fullmatch(r"\s*-{3,}\s*", line):
            flush(); close_list(); out.append("<hr>"); continue
        m = re.match(r"\s*([-*]|\d+\.)\s+(.*)", line)
        if m:
            flush()
            kind = "ol" if m.group(1)[0].isdigit() else "ul"
            if lst != kind:
                close_list(); out.append(f"<{kind}>"); lst = kind
            out.append("<li>" + inline(m.group(2)) + "</li>"); continue
        if line.startswith("&gt;"):
            flush(); close_list()
            out.append("<blockquote>" + inline(line[4:].strip()) + "</blockquote>"); continue
        close_list()
        para.append(line)
    flush(); close_list()
    html = "\n".join(out)
    html = re.sub(r"\x00(\d+)\x00", lambda m: blocks[int(m.group(1))], html)
    return Markup(html)


app.add_template_filter(render_md, "md")

# ------------------------------------------------------- unread tracking
AREAS = {"posts": "posts", "issues": "issues", "ideas": "ideas"}


def mark_seen(pid, area):
    mx = q(f"SELECT COALESCE(MAX(id),0) m FROM {AREAS[area]} WHERE project_id=?", (pid,), one=True)["m"]
    x("""INSERT INTO seen(project_id,user_id,area,last_id) VALUES(?,?,?,?)
         ON CONFLICT(project_id,user_id,area) DO UPDATE SET last_id=excluded.last_id""",
      (pid, g.user["id"], area, mx))


def unread(pid, area):
    row = q("SELECT last_id FROM seen WHERE project_id=? AND user_id=? AND area=?",
            (pid, g.user["id"], area), one=True)
    last = row["last_id"] if row else 0
    return q(f"SELECT COUNT(*) n FROM {AREAS[area]} WHERE project_id=? AND id>? AND user_id!=?",
             (pid, last, g.user["id"]), one=True)["n"]


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not g.user:
            return redirect(url_for("login", next=request.path))
        return f(*a, **kw)
    return wrapper


def project_view(f):
    """Loads the project and requires the user to be a member of it."""
    @wraps(f)
    def wrapper(pid, *a, **kw):
        if not g.user:
            return redirect(url_for("login", next=request.path))
        proj = q("SELECT * FROM projects WHERE id=?", (pid,), one=True)
        if not proj:
            abort(404)
        m = q("SELECT role FROM members WHERE project_id=? AND user_id=?",
              (pid, g.user["id"]), one=True)
        if not m:
            abort(403)
        g.project, g.role = proj, m["role"]
        return f(pid, *a, **kw)
    return wrapper


def owner_only():
    if g.role != "owner":
        abort(403)


# ------------------------------------------------------------------- paths
def clean_segment(seg):
    seg = re.sub(r"[^\w.\- ]", "_", seg.strip())
    if seg in ("", ".", ".."):
        return None
    return seg[:100]


def clean_path(raw):
    """Normalise a user-supplied relative path ('' allowed). None if invalid."""
    raw = (raw or "").replace("\\", "/").strip("/ ")
    if not raw:
        return ""
    parts = [clean_segment(p) for p in raw.split("/")]
    if any(p is None for p in parts):
        return None
    return "/".join(parts)


def project_dir(pid):
    d = os.path.join(UPLOADS, str(pid))
    os.makedirs(d, exist_ok=True)
    return d


def read_text(stored_name, pid, limit=512 * 1024):
    """Return file contents as str if it looks like text, else None."""
    full = os.path.join(project_dir(pid), stored_name)
    try:
        with open(full, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def save_version(pid, path, data, message=""):
    stored = uuid.uuid4().hex
    full = os.path.join(project_dir(pid), stored)
    if isinstance(data, (bytes, bytearray)):
        with open(full, "wb") as fh:
            fh.write(data)
    else:
        data.save(full)
    size = os.path.getsize(full)
    f = q("SELECT id FROM files WHERE project_id=? AND path=?", (pid, path), one=True)
    if f:
        fid = f["id"]
        ver = q("SELECT MAX(version) m FROM versions WHERE file_id=?", (fid,), one=True)["m"] + 1
        verb = "updated"
    else:
        fid = x("INSERT INTO files(project_id,path) VALUES(?,?)", (pid, path))
        ver, verb = 1, "added"
    x("INSERT INTO versions(file_id,version,stored_name,size,user_id,message,created) "
      "VALUES(?,?,?,?,?,?,?)", (fid, ver, stored, size, g.user["id"], message, now()))
    log(pid, f"{verb} {path}" + (f" - {message}" if message else ""))
    return fid


def get_file(pid, fid):
    f = q("SELECT * FROM files WHERE id=? AND project_id=?", (fid, pid), one=True)
    if not f:
        abort(404)
    return f


# -------------------------------------------------------------------- auth
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("username", "").strip()
        pw = request.form.get("password", "")
        phone = re.sub(r"[\s()-]", "", request.form.get("phone", ""))
        pic = request.files.get("avatar")
        if INVITE_CODE and request.form.get("invite", "").strip() != INVITE_CODE:
            flash("Wrong invite code.", "error")
        elif not re.fullmatch(r"[A-Za-z0-9_.-]{2,30}", name):
            flash("Username: 2-30 letters, numbers, _ . -", "error")
        elif len(pw) < 6:
            flash("Password needs at least 6 characters.", "error")
        elif q("SELECT 1 FROM users WHERE username=?", (name,), one=True):
            flash("That username is taken.", "error")
        elif not re.fullmatch(r"\+?[0-9]{7,15}", phone):
            flash("Enter a mobile number with 7 to 15 digits, such as +971 50 123 4567.", "error")
        elif not pic or not pic.filename:
            flash("Choose a profile picture.", "error")
        elif not (avatar := profiles.save_picture(pic, UPLOADS, sniff_image)):
            flash("The picture must be a PNG, JPG, GIF or WebP up to 3 MB.", "error")
        else:
            uid = x("INSERT INTO users(username,pw_hash,created,phone) VALUES(?,?,?,?)",
                    (name, generate_password_hash(pw), now(), phone))
            x("INSERT OR REPLACE INTO bios(user_id,bio,skills,learning,link,avatar) VALUES(?,'','','','',?)", (uid, avatar))
            session.clear()
            session["uid"] = uid
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="register", invite=bool(INVITE_CODE))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("SELECT * FROM users WHERE username=?",
              (request.form.get("username", "").strip(),), one=True)
        if u and check_password_hash(u["pw_hash"], request.form.get("password", "")):
            session.clear()
            session["uid"] = u["id"]
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//")
                            else url_for("dashboard"))
        flash("Wrong username or password.", "error")
    return render_template("auth.html", mode="login", invite=False)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# --------------------------------------------------------------- dashboard
@app.route("/")
@login_required
def dashboard():
    projects = q("""
        SELECT p.*, (SELECT COUNT(*) FROM members WHERE project_id=p.id) AS n_members,
               (SELECT COUNT(*) FROM issues WHERE project_id=p.id AND status='open') AS n_open,
               (SELECT created FROM activity WHERE project_id=p.id ORDER BY id DESC LIMIT 1) AS last_active,
               m.role
        FROM projects p JOIN members m ON m.project_id=p.id AND m.user_id=?
        ORDER BY COALESCE(last_active, p.created) DESC""", (g.user["id"],))
    feed = q("""
        SELECT a.*, u.username, p.name AS pname FROM activity a
        JOIN users u ON u.id=a.user_id JOIN projects p ON p.id=a.project_id
        WHERE a.project_id IN (SELECT project_id FROM members WHERE user_id=?)
        ORDER BY a.id DESC LIMIT 15""", (g.user["id"],))
    unread_by = {p["id"]: sum(unread(p["id"], a) for a in AREAS) for p in projects}
    hidden = "NOT IN (SELECT user_id FROM suspended)"
    shared = q(f"""SELECT p.id, p.name, p.description, u.username FROM showcase s
                   JOIN projects p ON p.id=s.project_id JOIN users u ON u.id=p.owner_id
                   WHERE u.id {hidden} ORDER BY p.id DESC LIMIT 4""")
    my_classes = q("""SELECT id, name FROM classes WHERE teacher_id=? OR id IN
                      (SELECT class_id FROM enrolled WHERE user_id=?) LIMIT 5""", (g.user["id"], g.user["id"]))
    newcomers = q(f"SELECT username FROM users WHERE id!=? AND id {hidden} ORDER BY id DESC LIMIT 6", (g.user["id"],))
    return render_template("dashboard.html", shared=shared, my_classes=my_classes, newcomers=newcomers, projects=projects, feed=feed, unread_by=unread_by)


@app.route("/projects")
@login_required
def projects():
    term = request.args.get("q", "").strip()[:50]
    show = request.args.get("show", "all")
    rows = q("""SELECT p.*, m.role, u.username AS owner,
                  (SELECT COUNT(*) FROM members WHERE project_id=p.id) AS n_members,
                  (SELECT COUNT(*) FROM files WHERE project_id=p.id) AS n_files,
                  (SELECT COUNT(*) FROM issues WHERE project_id=p.id AND status='open') AS n_open
                FROM projects p JOIN members m ON m.project_id=p.id AND m.user_id=?
                JOIN users u ON u.id=p.owner_id
                WHERE instr(lower(p.name||' '||COALESCE(p.description,'')), lower(?))
                ORDER BY p.id DESC""", (g.user["id"], term))
    if show == "solo":
        rows = [p for p in rows if p["n_members"] == 1]
    elif show == "joint":
        rows = [p for p in rows if p["n_members"] > 1]
    return render_template("projects.html", rows=rows, term=term, show=show, starters=STARTERS)


@app.route("/projects/new", methods=["POST"])
@login_required
def project_new():
    name = request.form.get("name", "").strip()[:80]
    if not name:
        flash("Give the project a name.", "error")
        return redirect(url_for("dashboard"))
    pid = x("INSERT INTO projects(name,description,owner_id,created) VALUES(?,?,?,?)",
            (name, request.form.get("description", "").strip()[:500], g.user["id"], now()))
    x("INSERT INTO members(project_id,user_id,role) VALUES(?,?,'owner')", (pid, g.user["id"]))
    log(pid, "created the project")
    for path, text in STARTERS.get(request.form.get("template"), ("", {}))[1].items():
        save_version(pid, path, text.encode(), "Starter file")
    return redirect(url_for("studio" if request.form.get("studio") else "project", pid=pid))


# ------------------------------------------------------------- project: files
@app.route("/p/<int:pid>/")
@project_view
def project(pid):
    path = clean_path(request.args.get("path", ""))
    if path is None:
        abort(400)
    rows = q("""
        SELECT f.id, f.path, v.size, v.version, v.created AS updated, v.message, u.username
        FROM files f
        JOIN versions v ON v.file_id=f.id
             AND v.version=(SELECT MAX(version) FROM versions WHERE file_id=f.id)
        JOIN users u ON u.id=v.user_id WHERE f.project_id=? ORDER BY f.path""", (pid,))
    prefix = path + "/" if path else ""
    folders, files = set(), []
    for r in rows:
        if not r["path"].startswith(prefix):
            continue
        rest = r["path"][len(prefix):]
        if "/" in rest:
            folders.add(rest.split("/")[0])
        else:
            files.append(r)
    readme, readme_md = None, False
    for r in files:
        if r["path"].lower().endswith("readme.md") or r["path"].lower().endswith("readme.txt"):
            ver = q("SELECT stored_name FROM versions WHERE file_id=? ORDER BY version DESC LIMIT 1",
                    (r["id"],), one=True)
            readme = read_text(ver["stored_name"], pid)
            readme_md = r["path"].lower().endswith(".md")
            break
    crumbs, acc = [], []
    for part in (path.split("/") if path else []):
        acc.append(part)
        crumbs.append((part, "/".join(acc)))
    recent = q("""SELECT a.*, u.username FROM activity a JOIN users u ON u.id=a.user_id
                  WHERE a.project_id=? ORDER BY a.id DESC LIMIT 8""", (pid,))
    return render_template("project.html", tab="files", path=path, folders=sorted(folders),
                           files=files, readme=readme, readme_md=readme_md, crumbs=crumbs, recent=recent)


@app.route("/p/<int:pid>/upload", methods=["POST"])
@project_view
def upload(pid):
    folder = clean_path(request.form.get("folder", ""))
    if folder is None:
        flash("Invalid folder name.", "error")
        return redirect(url_for("project", pid=pid))
    msg = request.form.get("message", "").strip()[:200]
    count = 0
    for f in request.files.getlist("files"):
        if not f or not f.filename:
            continue
        name = clean_path(f.filename.replace("\\", "/").split("/")[-1])
        if not name:
            continue
        save_version(pid, f"{folder}/{name}" if folder else name, f, msg)
        count += 1
    flash(f"Uploaded {count} file(s)." if count else "No files selected.",
          "ok" if count else "error")
    return redirect(url_for("project", pid=pid, path=folder))


@app.route("/p/<int:pid>/new-file", methods=["GET", "POST"])
@project_view
def new_file(pid):
    if request.method == "POST":
        path = clean_path(request.form.get("path", ""))
        if not path:
            flash("Enter a valid file name, e.g. src/main.py", "error")
        elif q("SELECT 1 FROM files WHERE project_id=? AND path=?", (pid, path), one=True):
            flash("A file with that name already exists - open it and edit it.", "error")
        else:
            fid = save_version(pid, path, request.form.get("content", "").encode(),
                               request.form.get("message", "").strip()[:200] or "Create file")
            return redirect(url_for("file_view", pid=pid, fid=fid))
    return render_template("edit.html", tab="files", file=None,
                           default_path=request.args.get("path", ""))


@app.route("/p/<int:pid>/file/<int:fid>")
@project_view
def file_view(pid, fid):
    f = get_file(pid, fid)
    versions = q("""SELECT v.*, u.username FROM versions v JOIN users u ON u.id=v.user_id
                    WHERE file_id=? ORDER BY version DESC""", (fid,))
    ver = versions[0]
    if request.args.get("v", type=int):
        ver = next((v for v in versions if v["version"] == request.args.get("v", type=int)), None)
        if not ver:
            abort(404)
    content = read_text(ver["stored_name"], pid)
    ext = f["path"].rsplit(".", 1)[-1].lower() if "." in f["path"] else ""
    is_image = ext in ("png", "jpg", "jpeg", "gif", "webp")
    comments = q("""SELECT c.*, u.username FROM comments c JOIN users u ON u.id=c.user_id
                    WHERE c.project_id=? AND c.kind='file' AND c.target_id=? ORDER BY c.id""", (pid, fid))
    rendered = render_md(content) if (ext in ("md", "markdown") and content is not None
                                      and request.args.get("source") != "1") else None
    return render_template("file.html", tab="files", file=f, versions=versions, ver=ver,
                           comments=comments, rendered=rendered,
                           content=content, ext=ext, is_image=is_image,
                           latest=versions[0]["version"], folder=f["path"].rsplit("/", 1)[0] if "/" in f["path"] else "")


@app.route("/p/<int:pid>/file/<int:fid>/raw")
@project_view
def file_raw(pid, fid):
    f = get_file(pid, fid)
    v = q("SELECT * FROM versions WHERE file_id=? AND version=?",
          (fid, request.args.get("v", type=int) or
           q("SELECT MAX(version) m FROM versions WHERE file_id=?", (fid,), one=True)["m"]),
          one=True)
    if not v:
        abort(404)
    full = os.path.join(project_dir(pid), v["stored_name"])
    name = f["path"].rsplit("/", 1)[-1]
    as_download = request.args.get("download") == "1" or name.lower().endswith((".html", ".htm", ".svg"))
    return send_file(full, as_attachment=as_download, download_name=name,
                     mimetype=None if as_download else None)


@app.route("/p/<int:pid>/file/<int:fid>/edit", methods=["GET", "POST"])
@project_view
def file_edit(pid, fid):
    f = get_file(pid, fid)
    latest = q("SELECT * FROM versions WHERE file_id=? ORDER BY version DESC LIMIT 1", (fid,), one=True)
    if request.method == "POST":
        save_version(pid, f["path"], request.form.get("content", "").replace("\r\n", "\n").encode(),
                     request.form.get("message", "").strip()[:200] or "Update file")
        return redirect(url_for("file_view", pid=pid, fid=fid))
    content = read_text(latest["stored_name"], pid)
    if content is None:
        flash("Only text files can be edited here. Upload a new version instead.", "error")
        return redirect(url_for("file_view", pid=pid, fid=fid))
    return render_template("edit.html", tab="files", file=f, content=content, default_path=f["path"])


@app.route("/p/<int:pid>/file/<int:fid>/delete", methods=["POST"])
@project_view
def file_delete(pid, fid):
    f = get_file(pid, fid)
    for v in q("SELECT stored_name FROM versions WHERE file_id=?", (fid,)):
        try:
            os.remove(os.path.join(project_dir(pid), v["stored_name"]))
        except OSError:
            pass
    x("DELETE FROM files WHERE id=?", (fid,))
    log(pid, f"deleted {f['path']}")
    flash(f"Deleted {f['path']}.", "ok")
    return redirect(url_for("project", pid=pid))




# --------------------------------------------------------------------- diffs
def mark_pair(o, n):
    """Highlight the exact characters that differ between two similar lines."""
    if len(o) > 400 or len(n) > 400:
        return o, n
    sm = difflib.SequenceMatcher(None, o, n, autojunk=False)
    if sm.ratio() < 0.4:
        return o, n
    po, pn = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        so, sn = escape(o[i1:i2]), escape(n[j1:j2])
        if tag == "equal":
            po.append(so); pn.append(sn)
        else:
            if so:
                po.append(Markup("<mark>") + so + Markup("</mark>"))
            if sn:
                pn.append(Markup("<mark>") + sn + Markup("</mark>"))
    return Markup("").join(po), Markup("").join(pn)


def build_diff(a_text, b_text, ignore_ws=False, context=3):
    """Returns dict(adds, dels, hunks[{head, split, uni}]) or None if too large."""
    a, b = a_text.splitlines(), b_text.splitlines()
    if len(a) > 5000 or len(b) > 5000:
        return None
    norm = (lambda l: " ".join(l.split())) if ignore_ws else (lambda l: l)
    sm = difflib.SequenceMatcher(None, [norm(l) for l in a], [norm(l) for l in b], autojunk=False)
    adds = dels = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            dels += i2 - i1
        if tag in ("replace", "insert"):
            adds += j2 - j1
    hunks = []
    if adds or dels:
        for group in sm.get_grouped_opcodes(context):
            split, uni = [], []
            for tag, i1, i2, j1, j2 in group:
                if tag == "equal":
                    for k in range(i2 - i1):
                        split.append(dict(k="ctx", o=i1 + k + 1, n=j1 + k + 1, old=a[i1 + k], new=b[j1 + k]))
                        uni.append(dict(k="ctx", o=i1 + k + 1, n=j1 + k + 1, text=b[j1 + k]))
                    continue
                dl, ad = a[i1:i2], b[j1:j2]
                paired = [mark_pair(dl[k], ad[k]) for k in range(min(len(dl), len(ad)))]
                for k in range(max(len(dl), len(ad))):
                    has_o, has_n = k < len(dl), k < len(ad)
                    old = paired[k][0] if k < len(paired) else (dl[k] if has_o else None)
                    new = paired[k][1] if k < len(paired) else (ad[k] if has_n else None)
                    split.append(dict(k="chg" if has_o and has_n else ("del" if has_o else "add"),
                                      o=i1 + k + 1 if has_o else None, n=j1 + k + 1 if has_n else None,
                                      old=old, new=new))
                for k in range(len(dl)):
                    uni.append(dict(k="del", o=i1 + k + 1, n=None,
                                    text=paired[k][0] if k < len(paired) else dl[k]))
                for k in range(len(ad)):
                    uni.append(dict(k="add", o=None, n=j1 + k + 1,
                                    text=paired[k][1] if k < len(paired) else ad[k]))
            o0, n0 = group[0][1], group[0][3]
            head = f"@@ -{o0 + 1},{group[-1][2] - o0} +{n0 + 1},{group[-1][4] - n0} @@"
            hunks.append(dict(head=head, split=split, uni=uni))
    return dict(adds=adds, dels=dels, hunks=hunks)


@app.route("/p/<int:pid>/file/<int:fid>/diff")
@project_view
def file_diff(pid, fid):
    f = get_file(pid, fid)
    versions = q("""SELECT v.*, u.username FROM versions v JOIN users u ON u.id=v.user_id
                    WHERE file_id=? ORDER BY version DESC""", (fid,))
    by_num = {v["version"]: v for v in versions}
    b = request.args.get("b", type=int) or versions[0]["version"]
    a = request.args.get("a", type=int) or (b - 1 if (b - 1) in by_num else b)
    if a not in by_num or b not in by_num:
        abort(404)
    ignore_ws = request.args.get("ws") == "1"
    view = request.args.get("view", "split")
    view = view if view in ("split", "unified") else "split"
    ta, tb = read_text(by_num[a]["stored_name"], pid), read_text(by_num[b]["stored_name"], pid)
    result, problem = None, None
    if ta is None or tb is None:
        problem = "These versions are binary or too large to compare. Download them to inspect locally."
    else:
        result = build_diff(ta, tb, ignore_ws)
        if result is None:
            problem = "These versions are too long to compare in the browser (over 5,000 lines)."
    return render_template("diff.html", tab="files", file=f, versions=versions, a=a, b=b,
                           va=by_num[a], vb=by_num[b], result=result, problem=problem,
                           ignore_ws=ignore_ws, view=view,
                           folder=f["path"].rsplit("/", 1)[0] if "/" in f["path"] else "")


# ------------------------------------------------------------------ downloads
def latest_files(pid):
    return q("""SELECT f.id, f.path, v.stored_name FROM files f
                JOIN versions v ON v.file_id=f.id
                 AND v.version=(SELECT MAX(version) FROM versions WHERE file_id=f.id)
                WHERE f.project_id=? ORDER BY f.path""", (pid,))


def zip_response(pid, entries, name):
    """entries: [(name_inside_zip, stored_name)] -> zip download."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, stored in entries:
            full = os.path.join(project_dir(pid), stored)
            if os.path.exists(full):
                z.write(full, arc)
    buf.seek(0)
    safe = re.sub(r"[^\w.-]+", "_", name).strip("_") or "download"
    return send_file(buf, as_attachment=True, download_name=safe + ".zip", mimetype="application/zip")


@app.route("/p/<int:pid>/download.zip")
@project_view
def download_zip(pid):
    """Whole project, or one folder with ?path=folder."""
    path = clean_path(request.args.get("path", ""))
    if path is None:
        abort(400)
    prefix = path + "/" if path else ""
    root = g.project["name"] + ("-" + path.replace("/", "-") if path else "")
    entries = [(f"{root}/{r['path'][len(prefix):]}", r["stored_name"])
               for r in latest_files(pid) if r["path"].startswith(prefix)]
    if not entries:
        flash("There are no files to download there yet.", "error")
        return redirect(url_for("project", pid=pid, path=path))
    return zip_response(pid, entries, root)


@app.route("/p/<int:pid>/download-selected", methods=["POST"])
@project_view
def download_selected(pid):
    ids = set(request.form.getlist("ids", type=int))
    entries = [(r["path"], r["stored_name"]) for r in latest_files(pid) if r["id"] in ids]
    if not entries:
        flash("Tick at least one file first.", "error")
        return redirect(request.referrer or url_for("project", pid=pid))
    return zip_response(pid, entries, g.project["name"] + "-selected")


@app.route("/p/<int:pid>/file/<int:fid>/versions.zip")
@project_view
def file_versions_zip(pid, fid):
    f = get_file(pid, fid)
    base, ext = os.path.splitext(f["path"].rsplit("/", 1)[-1])
    entries = [(f"{base}.v{v['version']}{ext}", v["stored_name"])
               for v in q("SELECT version, stored_name FROM versions WHERE file_id=? ORDER BY version", (fid,))]
    return zip_response(pid, entries, f"{base}-all-versions")


# ------------------------------------------------------------ project: issues
@app.route("/p/<int:pid>/issues", methods=["GET", "POST"])
@project_view
def issues(pid):
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:150]
        if title:
            assignee = request.form.get("assignee", type=int)
            if assignee and not q("SELECT 1 FROM members WHERE project_id=? AND user_id=?",
                                  (pid, assignee), one=True):
                assignee = None
            status = request.form.get("status")
            status = status if status in ("open", "doing", "closed") else "open"
            x("INSERT INTO issues(project_id,user_id,title,body,status,assignee_id,created) VALUES(?,?,?,?,?,?,?)",
              (pid, g.user["id"], title, request.form.get("body", "").strip()[:3000], status, assignee, now()))
            log(pid, f"opened task: {title}")
        if request.form.get("from") == "board":
            return redirect(url_for("board", pid=pid))
        return redirect(url_for("issues", pid=pid))
    status = "closed" if request.args.get("status") == "closed" else "open"
    rows = q("""SELECT i.*, a.username AS author, s.username AS assignee FROM issues i
                JOIN users a ON a.id=i.user_id LEFT JOIN users s ON s.id=i.assignee_id
                WHERE i.project_id=? AND (i.status=? OR (?='open' AND i.status='doing'))
                ORDER BY i.id DESC""", (pid, status, status))
    raw = {r["status"]: r["n"] for r in q(
        "SELECT status, COUNT(*) n FROM issues WHERE project_id=? GROUP BY status", (pid,))}
    counts = {"open": raw.get("open", 0) + raw.get("doing", 0), "closed": raw.get("closed", 0)}
    members = q("SELECT u.id, u.username FROM members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?", (pid,))
    mark_seen(pid, "issues")
    return render_template("issues.html", tab="issues", issues=rows, status=status,
                           counts=counts, members=members)


@app.route("/p/<int:pid>/issues/<int:iid>/toggle", methods=["POST"])
@project_view
def issue_toggle(pid, iid):
    i = q("SELECT * FROM issues WHERE id=? AND project_id=?", (iid, pid), one=True)
    if not i:
        abort(404)
    new = "closed" if i["status"] != "closed" else "open"
    x("UPDATE issues SET status=? WHERE id=?", (new, iid))
    log(pid, f"{'closed' if new == 'closed' else 'reopened'} task: {i['title']}")
    return redirect(url_for("issues", pid=pid, status=i["status"]))


@app.route("/p/<int:pid>/issues/<int:iid>/delete", methods=["POST"])
@project_view
def issue_delete(pid, iid):
    i = q("SELECT * FROM issues WHERE id=? AND project_id=?", (iid, pid), one=True)
    if not i:
        abort(404)
    if i["user_id"] != g.user["id"] and g.role != "owner":
        abort(403)
    x("DELETE FROM issues WHERE id=?", (iid,))
    return redirect(url_for("issues", pid=pid, status=i["status"]))




# ----------------------------------------------------------------- kanban board
BOARD_COLS = [("open", "To do"), ("doing", "Doing"), ("closed", "Done")]


@app.route("/p/<int:pid>/board")
@project_view
def board(pid):
    rows = q("""SELECT i.*, s.username AS assignee,
                (SELECT COUNT(*) FROM comments c WHERE c.project_id=i.project_id
                   AND c.kind='issue' AND c.target_id=i.id) AS n_comments
                FROM issues i LEFT JOIN users s ON s.id=i.assignee_id
                WHERE i.project_id=? ORDER BY i.id DESC""", (pid,))
    cols = {k: [r for r in rows if r["status"] == k] for k, _ in BOARD_COLS}
    totals = {k: len(v) for k, v in cols.items()}
    cols["closed"] = cols["closed"][:40]
    members = q("SELECT u.id, u.username FROM members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?", (pid,))
    mark_seen(pid, "issues")
    return render_template("board.html", tab="board", cols=cols, totals=totals,
                           col_defs=BOARD_COLS, members=members)


@app.route("/p/<int:pid>/issues/<int:iid>/move", methods=["POST"])
@project_view
def issue_move(pid, iid):
    status = request.form.get("status")
    if status not in ("open", "doing", "closed"):
        abort(400)
    i = q("SELECT * FROM issues WHERE id=? AND project_id=?", (iid, pid), one=True)
    if not i:
        abort(404)
    if i["status"] != status:
        x("UPDATE issues SET status=? WHERE id=?", (status, iid))
        label = dict(BOARD_COLS)[status]
        log(pid, f"moved task to {label}: {i['title']}")
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    if request.form.get("next") == "issue":
        return redirect(url_for("issue_view", pid=pid, iid=iid))
    return redirect(url_for("board", pid=pid))

# ----------------------------------------------------- tasks: detail, comments
@app.route("/p/<int:pid>/issues/<int:iid>")
@project_view
def issue_view(pid, iid):
    i = q("""SELECT i.*, a.username AS author, s.username AS assignee FROM issues i
             JOIN users a ON a.id=i.user_id LEFT JOIN users s ON s.id=i.assignee_id
             WHERE i.id=? AND i.project_id=?""", (iid, pid), one=True)
    if not i:
        abort(404)
    comments = q("""SELECT c.*, u.username FROM comments c JOIN users u ON u.id=c.user_id
                    WHERE c.project_id=? AND c.kind='issue' AND c.target_id=? ORDER BY c.id""", (pid, iid))
    return render_template("issue.html", tab="issues", i=i, comments=comments)


@app.route("/p/<int:pid>/comment", methods=["POST"])
@project_view
def comment_add(pid):
    kind = request.form.get("kind", "")
    target = request.form.get("target", type=int)
    body = request.form.get("body", "").strip()[:3000]
    if kind == "issue":
        row = q("SELECT title FROM issues WHERE id=? AND project_id=?", (target, pid), one=True)
        back, label = url_for("issue_view", pid=pid, iid=target), (row["title"] if row else "")
    elif kind == "file":
        row = q("SELECT path FROM files WHERE id=? AND project_id=?", (target, pid), one=True)
        back, label = url_for("file_view", pid=pid, fid=target), (row["path"] if row else "")
    elif kind == "post":
        row = q("SELECT body FROM posts WHERE id=? AND project_id=?", (target, pid), one=True)
        back, label = url_for("posts", pid=pid) + f"#post-{target}", " ".join((row["body"] if row else "").split())[:40] or "a photo post"
    else:
        abort(400)
    if not row:
        abort(404)
    if body:
        x("INSERT INTO comments(project_id,kind,target_id,user_id,body,created) VALUES(?,?,?,?,?,?)",
          (pid, kind, target, g.user["id"], body, now()))
        log(pid, f"commented on {label}")
    return redirect(back if kind == "post" else back + "#comments")


@app.route("/p/<int:pid>/comment/<int:cid>/delete", methods=["POST"])
@project_view
def comment_delete(pid, cid):
    c = q("SELECT * FROM comments WHERE id=? AND project_id=?", (cid, pid), one=True)
    if not c:
        abort(404)
    if c["user_id"] != g.user["id"] and g.role != "owner":
        abort(403)
    x("DELETE FROM comments WHERE id=?", (cid,))
    if c["kind"] == "post":
        return redirect(url_for("posts", pid=pid) + f"#post-{c['target_id']}")
    back = (url_for("issue_view", pid=pid, iid=c["target_id"]) if c["kind"] == "issue"
            else url_for("file_view", pid=pid, fid=c["target_id"]))
    return redirect(back + "#comments")


@app.route("/p/<int:pid>/ideas/<int:iid>/to-task", methods=["POST"])
@project_view
def idea_to_task(pid, iid):
    i = q("SELECT * FROM ideas WHERE id=? AND project_id=?", (iid, pid), one=True)
    if not i:
        abort(404)
    tid = x("INSERT INTO issues(project_id,user_id,title,body,created) VALUES(?,?,?,?,?)",
            (pid, g.user["id"], i["title"], (i["body"] or "") + "\n\n_Turned into a task from the ideas wall._", now()))
    log(pid, f"turned an idea into a task: {i['title']}")
    flash("Idea added to Tasks.", "ok")
    return redirect(url_for("issue_view", pid=pid, iid=tid))

# --------------------------------------------------------- project: ideas wall
@app.route("/p/<int:pid>/ideas", methods=["GET", "POST"])
@project_view
def ideas(pid):
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:120]
        color = request.form.get("color", "yellow")
        if title:
            x("INSERT INTO ideas(project_id,user_id,title,body,color,created) VALUES(?,?,?,?,?,?)",
              (pid, g.user["id"], title, request.form.get("body", "").strip()[:2000],
               color if color in NOTE_COLORS else "yellow", now()))
            log(pid, f"pinned an idea: {title}")
        return redirect(url_for("ideas", pid=pid))
    sort = request.args.get("sort", "new")
    order = "votes DESC, i.id DESC" if sort == "top" else "i.id DESC"
    rows = q(f"""SELECT i.*, u.username,
                 (SELECT COUNT(*) FROM votes WHERE idea_id=i.id) AS votes,
                 EXISTS(SELECT 1 FROM votes WHERE idea_id=i.id AND user_id=?) AS voted
                 FROM ideas i JOIN users u ON u.id=i.user_id
                 WHERE i.project_id=? ORDER BY {order}""", (g.user["id"], pid))
    mark_seen(pid, "ideas")
    return render_template("ideas.html", tab="ideas", ideas=rows, sort=sort)


@app.route("/p/<int:pid>/ideas/<int:iid>/vote", methods=["POST"])
@project_view
def idea_vote(pid, iid):
    if not q("SELECT 1 FROM ideas WHERE id=? AND project_id=?", (iid, pid), one=True):
        abort(404)
    if q("SELECT 1 FROM votes WHERE idea_id=? AND user_id=?", (iid, g.user["id"]), one=True):
        x("DELETE FROM votes WHERE idea_id=? AND user_id=?", (iid, g.user["id"]))
    else:
        x("INSERT INTO votes(idea_id,user_id) VALUES(?,?)", (iid, g.user["id"]))
    return redirect(url_for("ideas", pid=pid, sort=request.args.get("sort", "new")) + f"#idea-{iid}")


@app.route("/p/<int:pid>/ideas/<int:iid>/delete", methods=["POST"])
@project_view
def idea_delete(pid, iid):
    i = q("SELECT * FROM ideas WHERE id=? AND project_id=?", (iid, pid), one=True)
    if not i:
        abort(404)
    if i["user_id"] != g.user["id"] and g.role != "owner":
        abort(403)
    x("DELETE FROM ideas WHERE id=?", (iid,))
    return redirect(url_for("ideas", pid=pid))


# --------------------------------------------------------------- project: posts
IMAGE_EXT = ("png", "jpg", "jpeg", "gif", "webp")
IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
MAX_PHOTOS, MAX_PHOTO_BYTES, PAGE_SIZE = 6, 15 * 1024 * 1024, 20


def sniff_image(path):
    """Identify an image by its first bytes (never trust the file name). SVG is deliberately not allowed."""
    with open(path, "rb") as fh:
        h = fh.read(12)
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h[:3] == b"\xff\xd8\xff":
        return "jpg"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp"
    return None


app.add_template_filter(lambda name: sum(map(ord, name)) * 37 % 360, "hue")


@app.route("/p/<int:pid>/posts")
@project_view
def posts(pid):
    before = request.args.get("before", type=int)
    rows = q("""SELECT p.*, u.username FROM posts p JOIN users u ON u.id=p.user_id
                WHERE p.project_id=? AND (? IS NULL OR p.id<?) ORDER BY p.id DESC LIMIT ?""",
             (pid, before, before, PAGE_SIZE + 1))
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    ids = [r["id"] for r in rows]
    media, comments = {}, {}
    if ids:
        ph = ",".join("?" * len(ids))
        for m in q(f"SELECT * FROM post_media WHERE post_id IN ({ph}) ORDER BY id", ids):
            media.setdefault(m["post_id"], []).append(m)
        for c in q(f"""SELECT c.*, u.username FROM comments c JOIN users u ON u.id=c.user_id
                       WHERE c.project_id=? AND c.kind='post' AND c.target_id IN ({ph}) ORDER BY c.id""",
                   [pid] + ids):
            comments.setdefault(c["target_id"], []).append(c)
    if before is None:
        mark_seen(pid, "posts")
    return render_template("posts.html", tab="posts", posts=rows, media=media, comments=comments,
                           more=more, next_before=rows[-1]["id"] if rows else None)


@app.route("/p/<int:pid>/posts/new", methods=["POST"])
@project_view
def post_new(pid):
    body = request.form.get("body", "").strip()[:5000]
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if len(files) > MAX_PHOTOS:
        flash(f"You can add up to {MAX_PHOTOS} photos per post.", "error")
        return redirect(url_for("posts", pid=pid))
    saved = []
    for f in files:
        stored = uuid.uuid4().hex
        full = os.path.join(project_dir(pid), stored)
        f.save(full)
        ext = sniff_image(full)
        size = os.path.getsize(full)
        label = clean_segment(f.filename.replace("\\", "/").split("/")[-1]) or "photo"
        if not ext or size > MAX_PHOTO_BYTES:
            os.remove(full)
            flash(f"“{label}” was skipped: photos must be PNG, JPG, GIF or WebP, up to 15 MB.", "error")
            continue
        saved.append((stored, label, ext, size))
    if not body and not saved:
        flash("Write something or add a photo first.", "error")
        return redirect(url_for("posts", pid=pid))
    post_id = x("INSERT INTO posts(project_id,user_id,body,created) VALUES(?,?,?,?)", (pid, g.user["id"], body, now()))
    for stored, label, ext, size in saved:
        x("INSERT INTO post_media(post_id,stored_name,name,ext,size) VALUES(?,?,?,?,?)", (post_id, stored, label, ext, size))
    preview = " ".join(body.split())[:60] or f"{len(saved)} photo{'s' if len(saved) != 1 else ''}"
    log(pid, f"posted: {preview}")
    return redirect(url_for("posts", pid=pid) + f"#post-{post_id}")


@app.route("/p/<int:pid>/post-media/<int:mid>")
@project_view
def post_media(pid, mid):
    m = q("""SELECT pm.*, p.project_id FROM post_media pm JOIN posts p ON p.id=pm.post_id
             WHERE pm.id=?""", (mid,), one=True)
    if not m or m["project_id"] != pid:
        abort(404)
    resp = send_file(os.path.join(project_dir(pid), m["stored_name"]), mimetype=IMAGE_MIME[m["ext"]],
                     as_attachment=request.args.get("download") == "1", download_name=m["name"])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@app.route("/p/<int:pid>/posts/<int:post_id>/delete", methods=["POST"])
@project_view
def post_delete(pid, post_id):
    p = q("SELECT * FROM posts WHERE id=? AND project_id=?", (post_id, pid), one=True)
    if not p:
        abort(404)
    if p["user_id"] != g.user["id"] and g.role != "owner":
        abort(403)
    for m in q("SELECT stored_name FROM post_media WHERE post_id=?", (post_id,)):
        try:
            os.remove(os.path.join(project_dir(pid), m["stored_name"]))
        except OSError:
            pass
    x("DELETE FROM comments WHERE project_id=? AND kind='post' AND target_id=?", (pid, post_id))
    x("DELETE FROM posts WHERE id=?", (post_id,))
    flash("Post deleted.", "ok")
    return redirect(url_for("posts", pid=pid))


# ------------------------------------------------------------ restore a version
@app.route("/p/<int:pid>/file/<int:fid>/restore/<int:ver>", methods=["POST"])
@project_view
def file_restore(pid, fid, ver):
    f = get_file(pid, fid)
    old = q("SELECT * FROM versions WHERE file_id=? AND version=?", (fid, ver), one=True)
    if not old:
        abort(404)
    latest = q("SELECT MAX(version) m FROM versions WHERE file_id=?", (fid,), one=True)["m"]
    if ver == latest:
        flash("That is already the latest version.", "error")
        return redirect(url_for("file_view", pid=pid, fid=fid))
    stored = uuid.uuid4().hex
    shutil.copyfile(os.path.join(project_dir(pid), old["stored_name"]), os.path.join(project_dir(pid), stored))
    x("INSERT INTO versions(file_id,version,stored_name,size,user_id,message,created) VALUES(?,?,?,?,?,?,?)",
      (fid, latest + 1, stored, old["size"], g.user["id"], f"Restore v{ver}", now()))
    log(pid, f"restored {f['path']} to v{ver}")
    flash(f"Restored v{ver} as the new v{latest + 1}. Nothing was lost - older versions are still in History.", "ok")
    return redirect(url_for("file_view", pid=pid, fid=fid))


# ------------------------------------------------------------------- search
def snippet(text, term, width=90):
    t = " ".join((text or "").split())
    i = t.lower().find(term.lower())
    if i < 0:
        return escape(t[:width * 2])
    a, b = max(0, i - width // 2), min(len(t), i + len(term) + width)
    return (Markup("\u2026" if a else "") + escape(t[a:i]) + Markup("<mark>") + escape(t[i:i + len(term)])
            + Markup("</mark>") + escape(t[i + len(term):b]) + Markup("\u2026" if b < len(t) else ""))


@app.route("/p/<int:pid>/search")
@project_view
def search(pid):
    term = request.args.get("q", "").strip()[:100]
    res = {k: [] for k in ("files", "content", "tasks", "ideas", "posts", "comments")}
    if len(term) >= 2:
        low = term.lower()
        for r in latest_files(pid)[:500]:
            if low in r["path"].lower():
                res["files"].append(r)
            if len(res["content"]) < 40:
                text = read_text(r["stored_name"], pid, limit=256 * 1024)
                if text and low in text.lower():
                    hits = [(n + 1, snippet(l, term)) for n, l in enumerate(text.splitlines()) if low in l.lower()]
                    res["content"].append(dict(id=r["id"], path=r["path"], hits=hits[:3], total=len(hits)))
        find = lambda col: f"instr(lower({col}), ?) > 0"
        for r in q(f"SELECT id,title,body,status FROM issues WHERE project_id=? AND ({find('title')} OR {find('body')}) ORDER BY id DESC LIMIT 30",
                   (pid, low, low)):
            res["tasks"].append(dict(id=r["id"], title=snippet(r["title"], term), status=r["status"],
                                     text=snippet(r["body"], term) if low in (r["body"] or "").lower() else ""))
        for r in q(f"SELECT id,title,body FROM ideas WHERE project_id=? AND ({find('title')} OR {find('body')}) ORDER BY id DESC LIMIT 30",
                   (pid, low, low)):
            res["ideas"].append(dict(id=r["id"], title=snippet(r["title"], term), text=snippet(r["body"], term) if low in (r["body"] or "").lower() else ""))
        for r in q(f"""SELECT p.id, p.body, p.created, u.username FROM posts p JOIN users u ON u.id=p.user_id
                       WHERE p.project_id=? AND {find('p.body')} ORDER BY p.id DESC LIMIT 30""", (pid, low)):
            res["posts"].append(dict(id=r["id"], user=r["username"], created=r["created"], text=snippet(r["body"], term)))
        for r in q(f"""SELECT c.kind, c.target_id, c.body, c.created, u.username FROM comments c JOIN users u ON u.id=c.user_id
                       WHERE c.project_id=? AND {find('c.body')} ORDER BY c.id DESC LIMIT 30""", (pid, low)):
            res["comments"].append(dict(kind=r["kind"], target=r["target_id"], user=r["username"], text=snippet(r["body"], term)))
    total = len(res["files"]) + sum(len(res[k]) for k in ("content", "tasks", "ideas", "posts", "comments"))
    return render_template("search.html", tab="search", term=term, res=res, total=total)


# ------------------------------------------------------------------- backup
def _rows(sql, args=()):
    return [dict(r) for r in q(sql, args)]


@app.route("/p/<int:pid>/export.zip")
@project_view
def export_project(pid):
    """Everything in the project: files (latest + every version) and a JSON dump of the rest."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in q("SELECT id, path FROM files WHERE project_id=? ORDER BY path", (pid,)):
            vs = q("SELECT version, stored_name FROM versions WHERE file_id=? ORDER BY version", (f["id"],))
            for v in vs:
                full = os.path.join(project_dir(pid), v["stored_name"])
                if os.path.exists(full):
                    z.write(full, f"history/{f['path']}/v{v['version']}")
                    if v is vs[-1]:
                        z.write(full, f"files/{f['path']}")
        for pm in q("""SELECT pm.post_id, pm.name, pm.stored_name FROM post_media pm JOIN posts p ON p.id=pm.post_id
                       WHERE p.project_id=?""", (pid,)):
            full = os.path.join(project_dir(pid), pm["stored_name"])
            if os.path.exists(full):
                z.write(full, f"posts/{pm['post_id']}/{pm['name']}")
        data = {
            "exported": now() + " UTC", "exported_by": g.user["username"], "project": dict(g.project),
            "members": _rows("SELECT u.username, m.role FROM members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?", (pid,)),
            "tasks": _rows("""SELECT i.id, i.title, i.body, i.status, i.created, a.username AS author, s.username AS assignee
                              FROM issues i JOIN users a ON a.id=i.user_id LEFT JOIN users s ON s.id=i.assignee_id
                              WHERE i.project_id=? ORDER BY i.id""", (pid,)),
            "comments": _rows("""SELECT c.kind, c.target_id, c.body, c.created, u.username AS author FROM comments c
                                 JOIN users u ON u.id=c.user_id WHERE c.project_id=? ORDER BY c.id""", (pid,)),
            "ideas": _rows("""SELECT i.id, i.title, i.body, i.color, i.created, u.username AS author,
                              (SELECT COUNT(*) FROM votes WHERE idea_id=i.id) AS votes FROM ideas i
                              JOIN users u ON u.id=i.user_id WHERE i.project_id=? ORDER BY i.id""", (pid,)),
            "posts": _rows("""SELECT p.id, p.created, u.username AS author, p.body,
                              (SELECT GROUP_CONCAT(name, ', ') FROM post_media WHERE post_id=p.id) AS photos
                              FROM posts p JOIN users u ON u.id=p.user_id WHERE p.project_id=? ORDER BY p.id""", (pid,)),
            "file_versions": _rows("""SELECT f.path, v.version, v.size, v.message, v.created, u.username AS author
                                      FROM versions v JOIN files f ON f.id=v.file_id JOIN users u ON u.id=v.user_id
                                      WHERE f.project_id=? ORDER BY f.path, v.version""", (pid,)),
            "activity": _rows("""SELECT a.created, u.username AS author, a.text FROM activity a
                                 JOIN users u ON u.id=a.user_id WHERE a.project_id=? ORDER BY a.id""", (pid,)),
        }
        z.writestr("project.json", json.dumps(data, indent=2, ensure_ascii=False))
    buf.seek(0)
    safe = re.sub(r"[^\w.-]+", "_", g.project["name"]).strip("_") or "project"
    return send_file(buf, as_attachment=True, mimetype="application/zip",
                     download_name=f"{safe}-backup-{datetime.utcnow():%Y%m%d}.zip")


# ------------------------------------------------------------ project: members
@app.route("/p/<int:pid>/members", methods=["GET", "POST"])
@project_view
def members(pid):
    if request.method == "POST":
        owner_only()
        u = q("SELECT * FROM users WHERE username=?", (request.form.get("username", "").strip(),), one=True)
        if not u:
            flash("No user with that name - ask your friend to register first.", "error")
        elif q("SELECT 1 FROM members WHERE project_id=? AND user_id=?", (pid, u["id"]), one=True):
            flash(f"{u['username']} is already in this project.", "error")
        else:
            x("INSERT INTO members(project_id,user_id,role) VALUES(?,?,'member')", (pid, u["id"]))
            log(pid, f"added {u['username']} to the project")
            flash(f"Added {u['username']}.", "ok")
        return redirect(url_for("members", pid=pid))
    rows = q("""SELECT u.id, u.username, m.role FROM members m JOIN users u ON u.id=m.user_id
                WHERE m.project_id=? ORDER BY m.role DESC, u.username""", (pid,))
    return render_template("members.html", tab="members", members=rows)


@app.route("/p/<int:pid>/members/<int:uid>/remove", methods=["POST"])
@project_view
def member_remove(pid, uid):
    if uid != g.user["id"]:
        owner_only()
    target = q("SELECT role FROM members WHERE project_id=? AND user_id=?", (pid, uid), one=True)
    if not target:
        abort(404)
    if target["role"] == "owner":
        flash("The owner can't be removed. Delete the project instead.", "error")
        return redirect(url_for("members", pid=pid))
    x("DELETE FROM members WHERE project_id=? AND user_id=?", (pid, uid))
    if uid == g.user["id"]:
        flash("You left the project.", "ok")
        return redirect(url_for("dashboard"))
    return redirect(url_for("members", pid=pid))


@app.route("/p/<int:pid>/settings", methods=["POST"])
@project_view
def project_settings(pid):
    owner_only()
    name = request.form.get("name", "").strip()[:80]
    if name:
        x("UPDATE projects SET name=?, description=? WHERE id=?",
          (name, request.form.get("description", "").strip()[:500], pid))
        flash("Project updated.", "ok")
    return redirect(url_for("members", pid=pid))


@app.route("/p/<int:pid>/delete", methods=["POST"])
@project_view
def project_delete(pid):
    owner_only()
    if request.form.get("confirm", "").strip() != g.project["name"]:
        flash("Type the project name exactly to delete it.", "error")
        return redirect(url_for("members", pid=pid))
    x("DELETE FROM projects WHERE id=?", (pid,))
    shutil.rmtree(os.path.join(UPLOADS, str(pid)), ignore_errors=True)
    flash("Project deleted.", "ok")
    return redirect(url_for("dashboard"))


@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(400)
@app.errorhandler(413)
def error_page(e):
    msg = {403: "You're not a member of this project.", 404: "Nothing here.",
           413: "That upload is too large (limit 100 MB)."}.get(e.code, getattr(e, "description", "Bad request"))
    return render_template("error.html", code=e.code, msg=msg), e.code


import learn
import lessons
lessons.init(app, q, x, login_required)
import showcase
showcase.init(app, q, x, login_required, latest_files, project_dir)
import classes
classes.init(app, q, x, login_required, latest_files, project_dir)
import teacher
all_tasks = teacher.init(app, q, x, login_required, now)
learn.init(app, q, x, login_required, project_view, save_version, latest_files, project_dir, clean_path, all_tasks)
import studio
def remove_file(pid, fid):
    for v in q("SELECT stored_name FROM versions WHERE file_id=?", (fid,)):
        try:
            os.remove(os.path.join(project_dir(pid), v["stored_name"]))
        except OSError:
            pass
    x("DELETE FROM files WHERE id=?", (fid,))


studio.init(app, q, project_view, save_version, latest_files, project_dir, clean_path, remove_file)
import contests
contests.init(app, q, x, login_required, all_tasks)
import admin
admin.init(app, q, x, login_required, INVITE_CODE)
import people
people.init(app, q, x, login_required, log, now)
import notify
notify.init(app, q, x, login_required)
import helpdesk
helpdesk.init(app, q, x, login_required, now)
import profiles
profiles.init(app, q, x, login_required, sniff_image, UPLOADS)
from starters import STARTERS
import report
report.init(app, q, login_required)
app.jinja_env.globals["starters"] = STARTERS
import weekly
weekly.init(app, q, x, all_tasks)
import teams
teams.init(app, q, x, login_required)
import groups
groups.init(app, q, x, login_required, now)
import handout
handout.init(app, q, x, login_required, latest_files, project_dir, save_version)
import security
INVITE_CODE = security.init(app, INSTANCE, DB_PATH, UPLOADS, INVITE_CODE)
init_db()
import speed
speed.init(app, DB_PATH)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
