"""Code editor and Linux console. Each user gets a locked-down container per project.
Files move in and out through `docker exec`, so no host folder is ever mounted."""
import base64, json, os, subprocess, threading
from urllib.parse import urlparse
from flask import abort, g, jsonify, render_template, request
from flask_sock import Sock
import serve
from werkzeug.exceptions import HTTPException

LOCK = threading.Lock()
MAX_BOXES, MAX_BYTES = 10, 5 * 1024 * 1024
TERMS = {}

PUT = """
import sys, json, base64, pathlib
for path, data in json.load(sys.stdin).items():
    p = pathlib.Path('/work', path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(base64.b64decode(data))
"""
DUMP = """
import os, json, base64
out, total = {}, 0
for root, dirs, files in os.walk('/work'):
    dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
    for n in files:
        p = os.path.join(root, n)
        if n.startswith('.') or os.path.islink(p) or not os.path.isfile(p): continue
        total += os.path.getsize(p)
        if total > %d or len(out) >= 200: raise SystemExit(2)
        out[os.path.relpath(p, '/work')] = base64.b64encode(open(p, 'rb').read()).decode()
print(json.dumps(out))
""" % MAX_BYTES

def docker(*args, data=None):
    try:
        return subprocess.run(["docker", *args], input=data, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        abort(503, "Docker is not responding. Start Docker and try again.")

def init(app, q, project_view, save_version, latest_files, project_dir, clean_path, remove_file):
    sock = Sock(app)

    def content(pid, row):
        with open(os.path.join(project_dir(pid), row["stored_name"]), "rb") as fh:
            return fh.read()

    def box(pid):
        """Return this user's container, creating and filling it if needed."""
        name = f"devhub-{pid}-{g.user['id']}"
        with LOCK:
            running = docker("ps", "--format", "{{.Names}}", "--filter", "name=devhub-").stdout.decode().split()
            if name in running:
                return name
            if len(running) >= MAX_BOXES:
                abort(503, "All workspaces are busy. Try again later.")
            r = docker("run", "-d", "--rm", "--init", "--name", name, "--pull=never", "--network=none",
                       "--memory=256m", "--memory-swap=256m", "--cpus=0.5", "--pids-limit=100",
                       "--read-only", "--tmpfs=/work:size=64m,mode=1777", "--tmpfs=/tmp:size=64m,mode=1777",
                       "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                       "devhub-workspace", "sleep", "7200")
            if r.returncode:
                abort(503, "Could not start the workspace. Run: docker build -t devhub-workspace .")
            files = {f["path"]: base64.b64encode(content(pid, f)).decode() for f in latest_files(pid)}
            docker("exec", "-i", name, "python", "-c", PUT, data=json.dumps(files).encode())
        return name

    def prepare(pid):
        name = box(pid)
        files = {f["path"]: base64.b64encode(content(pid, f)).decode() for f in latest_files(pid)}
        docker("exec", "-i", name, "python", "-c", PUT, data=json.dumps(files).encode())
        return name

    serve.init(app, q, project_view, prepare)

    @app.route("/p/<int:pid>/studio")
    @project_view
    def studio(pid):
        problem = ""
        try:
            if docker("image", "inspect", "devhub-workspace").returncode:
                problem = "Terminal is off. Start Docker, then run: docker build -t devhub-workspace ."
        except HTTPException:
            problem = "Terminal is off: Docker is not installed or not running."
        return render_template("studio.html", problem=problem, files=[f["path"] for f in latest_files(pid)])

    @app.route("/p/<int:pid>/studio/file", methods=["GET", "POST"])
    @project_view
    def studio_file(pid):
        data = request.get_json(silent=True) or {}
        path = clean_path(data.get("path") or request.args.get("path", ""))
        if not path or path.startswith("."):
            abort(400, "Invalid file name.")
        if request.method == "GET":
            row = next((f for f in latest_files(pid) if f["path"] == path), None) or abort(404)
            raw = content(pid, row)
            if len(raw) > 512 * 1024 or b"\0" in raw:
                abort(400, "Only small text files open in the editor.")
            return jsonify(text=raw.decode(errors="replace"))
        raw = str(data.get("text", "")).encode()
        save_version(pid, path, raw, "Saved in editor")
        mirror(pid, "python", "-c", PUT, data=json.dumps({path: base64.b64encode(raw).decode()}).encode())
        return jsonify(ok=True)

    def mirror(pid, *cmd, data=None):
        """Copy an editor change into the container, if Docker is available."""
        try:
            docker("exec", "-i", box(pid), *cmd, data=data)
        except HTTPException:
            pass

    @app.route("/p/<int:pid>/studio/delete", methods=["POST"])
    @project_view
    def studio_delete(pid):
        path = clean_path((request.get_json(silent=True) or {}).get("path", ""))
        row = next((f for f in latest_files(pid) if f["path"] == path), None) or abort(404)
        remove_file(pid, row["id"])
        mirror(pid, "rm", "-f", "--", "/work/" + path)
        return jsonify(ok=True)

    @app.route("/p/<int:pid>/studio/pull", methods=["POST"])
    @project_view
    def studio_pull(pid):
        r = docker("exec", box(pid), "python", "-c", DUMP)
        if r.returncode or len(r.stdout) > 2 * MAX_BYTES:
            abort(400, "Could not save: keep the workspace under 200 files and 5 MB.")
        old = {f["path"]: content(pid, f) for f in latest_files(pid)}
        count = 0
        for path, b64 in json.loads(r.stdout).items():
            raw = base64.b64decode(b64)
            if clean_path(path) == path and old.get(path) != raw:
                save_version(pid, path, raw, "Saved from console")
                count += 1
        return jsonify(count=count, files=[f["path"] for f in latest_files(pid)])

    @sock.route("/p/<int:pid>/studio/term")
    def term(ws, pid):
        # Browsers send cookies with cross-site WebSockets, so check the origin too
        if not g.user or urlparse(request.headers.get("Origin", "")).netloc != request.host \
                or not q("SELECT 1 FROM members WHERE project_id=? AND user_id=?", (pid, g.user["id"]), one=True):
            return
        uid = g.user["id"]
        with LOCK:
            if TERMS.get(uid, 0) >= 2:
                ws.send("You already have two consoles open.")
                return
            TERMS[uid] = TERMS.get(uid, 0) + 1
        p = None
        cols = min(max(request.args.get("cols", 100, type=int), 20), 300)
        try:
            p = subprocess.Popen(
                ["docker", "exec", "-i", box(pid), "python", "-c",
                 f"import os,pty; os.system('stty cols {cols} rows 14'); pty.spawn(['bash','-i'])"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)

            def pump():
                try:
                    while chunk := p.stdout.read(4096):
                        ws.send(chunk)
                    ws.close()
                except Exception:  # browser went away
                    p.kill()

            threading.Thread(target=pump, daemon=True).start()
            while True:
                p.stdin.write(ws.receive().encode())
        except HTTPException as e:
            ws.send(e.description)
        finally:
            if p:
                p.kill()
            with LOCK:
                TERMS[uid] -= 1
