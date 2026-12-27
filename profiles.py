"""Profile pages: picture, info, level, XP, badges and projects."""
import os
import re
import uuid
from flask import abort, flash, g, redirect, render_template, request, send_from_directory, url_for
from learn import LEVELS
from lessons import TRACKS
import weekly

MAX_AVATAR = 3 * 1024 * 1024

def save_picture(f, uploads, sniff_image):
    """Store an uploaded picture. Returns its file name, or None if it is not acceptable."""
    folder = os.path.join(uploads, "avatars")
    os.makedirs(folder, exist_ok=True)
    stored = uuid.uuid4().hex
    full = os.path.join(folder, stored)
    f.save(full)
    ext = sniff_image(full)
    if not ext or os.path.getsize(full) > MAX_AVATAR:
        os.remove(full)
        return None
    os.replace(full, f"{full}.{ext}")
    return f"{stored}.{ext}"

def init(app, q, x, login_required, sniff_image, uploads):
    folder = os.path.join(uploads, "avatars")
    os.makedirs(folder, exist_ok=True)

    @app.route("/me/edit", methods=["POST"])
    @login_required
    def edit_profile():
        uid = g.user["id"]
        row = q("SELECT avatar FROM bios WHERE user_id=?", (uid,), one=True)
        old = avatar = row["avatar"] if row else None
        f = request.files.get("avatar")
        if f and f.filename:
            new = save_picture(f, uploads, sniff_image)
            if new:
                avatar = new
            else:
                flash("Picture not changed. Use a PNG, JPG, GIF or WebP up to 3 MB.", "error")
        phone = re.sub(r"[\s()-]", "", request.form.get("phone", ""))
        if re.fullmatch(r"\+?[0-9]{7,15}", phone):
            x("UPDATE users SET phone=? WHERE id=?", (phone, uid))
        elif phone:
            flash("Mobile number not changed. Use 7 to 15 digits.", "error")
        limits = {"name": 60, "location": 60, "bio": 300, "skills": 150, "learning": 150, "link": 200}
        v = {k: request.form.get(k, "").strip()[:n] for k, n in limits.items()}
        if v["link"] and not v["link"].startswith(("https://", "http://")):
            v["link"] = "https://" + v["link"]
        cols = list(v) + ["avatar"]
        x(f"""INSERT INTO bios(user_id,{",".join(cols)}) VALUES(?{",?" * len(cols)})
              ON CONFLICT(user_id) DO UPDATE SET {",".join(f"{c}=excluded.{c}" for c in cols)}""",
          (uid, *v.values(), avatar))
        if old and old != avatar and os.path.exists(os.path.join(folder, old)):
            os.remove(os.path.join(folder, old))
        flash("Profile saved.", "ok")
        return redirect(url_for("my_profile"))

    @app.route("/avatar/<name>")
    @login_required
    def avatar(name):
        resp = send_from_directory(folder, name)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.route("/me")
    @login_required
    def my_profile():
        return redirect(url_for("profile", name=g.user["username"]))

    @app.route("/u/<name>")
    @login_required
    def profile(name):
        u = q("SELECT id, username, created FROM users WHERE username=?", (name,), one=True) or abort(404)
        earned = q("SELECT reason, points FROM xp WHERE user_id=?", (u["id"],))
        total = sum(r["points"] for r in earned)
        done = {r["reason"] for r in earned}
        badges = [t for t, items in TRACKS.items()
                  if all(f"lesson:{t}:{n}" in done for n in range(len(items)))]
        # Own profile shows everything; others only see published or shared projects.
        projects = q("""SELECT p.id, p.name, p.description, p.owner_id,
                          p.id IN (SELECT project_id FROM showcase) AS published,
                          EXISTS(SELECT 1 FROM members WHERE project_id=p.id AND user_id=?) AS shared
                        FROM projects p WHERE p.owner_id=? OR p.id IN
                          (SELECT project_id FROM members WHERE user_id=?)
                        ORDER BY p.id DESC""", (g.user["id"], u["id"], u["id"]))
        if u["id"] != g.user["id"]:
            projects = [p for p in projects if p["published"] or p["shared"]]
        about = q("SELECT * FROM bios WHERE user_id=?", (u["id"],), one=True)
        followed = bool(q("SELECT 1 FROM follows WHERE user_id=? AND target_id=?", (g.user["id"], u["id"]), one=True))
        def count(sql):
            return q(sql, (u["id"],), one=True)[0]
        solved = sum(r.startswith("task:") for r in done)
        won = weekly.wins(q, u["id"])
        awards = [(icon, title, how, got) for icon, title, how, got in [
            ("🚀", "Builder", "Start a project", count("SELECT COUNT(*) FROM projects WHERE owner_id=?")),
            ("🤝", "Team player", "Join someone else’s project", count(
                "SELECT COUNT(*) FROM members m JOIN projects p ON p.id=m.project_id WHERE m.user_id=? AND p.owner_id<>m.user_id")),
            ("🌟", "Published", "Publish a project to Showcase", count(
                "SELECT COUNT(*) FROM showcase s JOIN projects p ON p.id=s.project_id WHERE p.owner_id=?")),
            ("💬", "Voice", "Write a post", count("SELECT COUNT(*) FROM posts WHERE user_id=?")),
            ("🧩", "Solver", "Solve a challenge", solved >= 1),
            ("🔥", "Problem crusher", "Solve 10 challenges", solved >= 10),
            ("🏆", f"Weekly winner × {won}" if won else "Weekly winner", "Win a week", won),
        ]]
        awards += [("🏅", t, f"Finish the {t} lessons", t in badges) for t in TRACKS]
        return render_template("profile.html", awards=awards, followed=followed, about=about, u=u, total=total, projects=projects,
                               level=[n for need, n in LEVELS if total >= need][-1],
                               solved=solved)
