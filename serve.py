"""Run a student's Flask app inside their container and relay requests to it.
The app stays in memory between requests, and the container still has no network."""
import base64, json, secrets, subprocess, threading
from flask import Response, abort, g, jsonify, request

SERVER = """
import sys, os, json, base64, signal
out, sys.stdout = sys.stdout, sys.stderr
os.chdir('/work'); sys.path.insert(0, '/work')
from app import app
client = app.test_client()
print('ready', file=out, flush=True)
for line in sys.stdin:
    r = json.loads(line)
    signal.alarm(8)  # an endless loop ends the process
    res = client.open(r['path'], method=r['method'], query_string=r['query'],
        data=base64.b64decode(r['body']), content_type=r['type'],
        environ_overrides={'SCRIPT_NAME': r['prefix']})
    head = {k: v for k, v in res.headers.items() if k.lower() in ('content-type', 'location')}
    out.write(json.dumps([res.status_code, head, base64.b64encode(res.data).decode()]) + '\\n')
    out.flush()
    signal.alarm(0)
"""
APPS = {}  # secret token -> running app
LOGS = {}  # (project, user) -> end of the app's output, kept after a crash

def drain(stream, tail):
    while chunk := stream.read1(4096):
        tail.extend(chunk)
        del tail[:-20000]

def stop(token):
    a = APPS.pop(token, None)
    if a:
        a["proc"].stdin.close()
        a["proc"].kill()

def read_line(p, seconds):
    timer = threading.Timer(seconds, p.kill)
    timer.start()
    try:
        return p.stdout.readline(5 * 1024 * 1024)
    finally:
        timer.cancel()

def init(app, q, project_view, prepare):
    @app.route("/p/<int:pid>/studio/serve", methods=["POST"])
    @project_view
    def serve_start(pid):
        for token, a in list(APPS.items()):
            if (a["pid"], a["uid"]) == (pid, g.user["id"]) or a["proc"].poll() is not None:
                stop(token)
        name = prepare(pid)  # start the container and copy in the latest files
        log = LOGS[(pid, g.user["id"])] = bytearray()
        p = subprocess.Popen(["docker", "exec", "-i", name, "python", "-u", "-c", SERVER],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        reader = threading.Thread(target=drain, args=(p.stderr, log), daemon=True)
        reader.start()
        if read_line(p, 15).strip() != b"ready":
            p.kill()
            p.wait()
            reader.join(timeout=2)
            return jsonify(error=log[-600:].decode(errors="replace") or "The app did not start.")
        token = secrets.token_urlsafe(24)
        APPS[token] = dict(proc=p, lock=threading.Lock(), pid=pid, uid=g.user["id"])
        return jsonify(url=f"/served/{token}/")

    @app.route("/p/<int:pid>/studio/serve/log")
    @project_view
    def serve_log(pid):
        return jsonify(log=LOGS.get((pid, g.user["id"]), b"").decode(errors="replace"))

    # The token is the permission: sandboxed pages don't send the hub's cookies
    @app.route("/served/<token>/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @app.route("/served/<token>/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def served(token, path):
        a = APPS.get(token) or abort(404, "This app has stopped. Press Serve again.")
        allowed = q("""SELECT 1 FROM members WHERE project_id=? AND user_id=?
                       AND user_id NOT IN (SELECT user_id FROM suspended)""", (a["pid"], a["uid"]), one=True)
        if not allowed or (request.content_length or 0) > 1024 * 1024:
            abort(403)
        message = dict(path="/" + path, method=request.method, query=request.query_string.decode(),
                       body=base64.b64encode(request.get_data()).decode(), type=request.content_type,
                       prefix=f"/served/{token}")
        with a["lock"]:
            try:
                a["proc"].stdin.write(json.dumps(message).encode() + b"\n")
                a["proc"].stdin.flush()
                status, headers, body = json.loads(read_line(a["proc"], 10))
            except (OSError, ValueError):
                stop(token)
                abort(502, "The app crashed or timed out. Press Serve to restart it.")
        res = Response(base64.b64decode(body), status, headers)
        res.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-modals"
        res.headers["Referrer-Policy"] = "no-referrer"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Access-Control-Allow-Origin"] = "*"
        res.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return res
