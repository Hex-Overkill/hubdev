"""Student features: zip import, in-browser running, challenges, XP. No Docker."""
import base64, io, random, zipfile
from flask import abort, flash, g, redirect, render_template, request, url_for
import grader
from tasks import TASKS

LEVELS = [(0, "Beginner"), (100, "Builder"), (300, "Developer"), (600, "Architect")]
STARTER = {
    "index.html": '<!doctype html>\n<link rel="stylesheet" href="style.css">\n<h1>Hello</h1>\n<button>Click me</button>\n<script src="script.js"></script>\n',
    "style.css": "body { font-family: sans-serif; }\n",
    "script.js": 'document.querySelector("button").onclick = () => alert("It works");\n',
}

def init(app, q, x, login_required, project_view, save_version, latest_files, project_dir, clean_path, all_tasks):
    def award(reason, points):
        x("INSERT OR IGNORE INTO xp(user_id,reason,points) VALUES(?,?,?)", (g.user["id"], reason, points))

    @app.route("/p/<int:pid>/import-zip", methods=["POST"])
    @project_view
    def import_zip(pid):
        try:
            with zipfile.ZipFile(io.BytesIO(request.files["zip"].read())) as z:
                items = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
                if not items or len(items) > 200 or sum(i.file_size for i in items) > 10 * 1024 * 1024:
                    raise ValueError("A zip needs 1 to 200 files, under 10 MB unpacked.")
                parts = [i.filename.split("/") for i in items]
                skip = 1 if all(len(p) > 1 and p[0] == parts[0][0] for p in parts) else 0
                found = []
                for i, p in zip(items, parts):
                    if any(s.startswith(".") and s != ".." for s in p) or "__pycache__" in p:
                        continue
                    path = clean_path("/".join(p[skip:]))
                    if not path:
                        raise ValueError(f"Unsafe file name: {i.filename}")
                    found.append((path, z.read(i)))
            for path, data in found:
                save_version(pid, path, data, "Zip upload")
            n = q("SELECT COUNT(*) n FROM xp WHERE user_id=? AND reason LIKE 'project:%'", (g.user["id"],), one=True)["n"]
            if n < 5 and {"app.py", "index.html"} & {p for p, _ in found}:
                award(f"project:{pid}", 50)
            flash(f"Imported {len(found)} files.", "ok")
        except (ValueError, KeyError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
            flash(str(e), "error")
        return redirect(url_for("project", pid=pid))

    @app.route("/p/<int:pid>/run")
    @project_view
    def run_project(pid):
        files, size = {}, 0
        for r in latest_files(pid):
            with open(f"{project_dir(pid)}/{r['stored_name']}", "rb") as fh:
                data = fh.read()
            size += len(data)
            if size > 10 * 1024 * 1024:
                abort(413)
            files[r["path"]] = base64.b64encode(data).decode()
        doc = render_template("runner.html", files=files)
        if request.args.get("bare"):  # preview pane in the IDE
            return doc, {"Content-Security-Policy": "sandbox allow-scripts allow-forms allow-modals"}
        return render_template("run.html", doc=doc)

    @app.route("/sandbox")
    @login_required
    def sandbox():
        """Each user's own practice project, opened straight in the IDE."""
        uid = g.user["id"]
        row = q("SELECT id FROM projects WHERE owner_id=? AND name='My Sandbox'", (uid,), one=True)
        if row:
            pid = row["id"]
        else:
            pid = x("INSERT INTO projects(name,description,owner_id,created) VALUES('My Sandbox','',?,datetime('now'))", (uid,))
            x("INSERT INTO members(project_id,user_id,role) VALUES(?,?,'owner')", (pid, uid))
            for path, text in STARTER.items():
                save_version(pid, path, text.encode(), "Starter file")
        return redirect(url_for("studio", pid=pid))

    @app.route("/challenges")
    @login_required
    def challenges():
        done = {r["reason"] for r in q("SELECT reason FROM xp WHERE user_id=?", (g.user["id"],))}
        rows = q("""SELECT u.username, SUM(x.points) pts FROM xp x JOIN users u ON u.id=x.user_id
                    WHERE x.at >= datetime('now', ?) GROUP BY u.id ORDER BY pts DESC LIMIT 20""",
                 ("-7 days" if request.args.get("range") == "week" else "-100 years",))
        total = q("SELECT COALESCE(SUM(points),0) n FROM xp WHERE user_id=?", (g.user["id"],), one=True)["n"]
        level = [name for need, name in LEVELS if total >= need][-1]
        return render_template("challenges.html", tasks=all_tasks(), done=done, rows=rows, total=total, level=level)

    @app.route("/challenges/<key>", methods=["GET", "POST"])
    @login_required
    def challenge(key):
        t = all_tasks().get(key) or abort(404)
        code, result = t["starter"], None
        if request.method == "POST":
            code = request.form.get("code", "")[:20000]
            cases = t.get("cases") or [t["case"](random) for _ in range(5)]
            try:
                got = grader.grade(t["lang"], code, [c[0] for c in cases])
                passed = sum(a == b for a, (_, b) in zip(got, cases))
                result = f"Passed {passed} of {len(cases)} tests."
                x("INSERT INTO submissions(user_id,task,code,passed,total,late) VALUES(?,?,?,?,?,?)",
                  (g.user["id"], key, code, passed, len(cases), t.get("closed", False)))
                if passed == len(cases):
                    if t.get("closed"):
                        result += " Deadline passed, so no XP."
                    else:
                        award(f"task:{key}", t["points"])
                        result += " Solved."
            except grader.GradeError as e:
                result = str(e)
        return render_template("challenge.html", t=t, code=code, result=result)
