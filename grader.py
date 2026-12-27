"""Grade student code in a throwaway container. Expected answers never go inside."""
import json, secrets, subprocess, threading
from flask import g, has_app_context
from hints import hint

SLOTS = threading.Semaphore(4)
PY = """
import sys, json, types
job, out = json.load(sys.stdin), sys.stdout
sys.stdout = sys.stderr
mod = sys.modules['student'] = types.ModuleType('student')
exec(compile(job['code'], 'student.py', 'exec'), mod.__dict__)
client = mod.app.test_client()
json.dump([client.get(p).get_data(as_text=True).strip() for p in job['inputs']], out)
"""
JS = """
const job = JSON.parse(require('fs').readFileSync(0, 'utf8'));
console.log = console.info = () => {};
const solve = new Function(job.code + '; return solve')();
process.stdout.write(JSON.stringify(job.inputs.map(a => solve(...a))));
"""

class GradeError(Exception):
    pass

def command(lang, name):
    run = ["python", "-c", PY] if lang == "flask" else ["node", "-e", JS]
    return ["docker", "run", "--rm", "-i", "--pull=never", "--name", name, "--network=none",
            "--memory=128m", "--memory-swap=128m", "--cpus=0.5", "--pids-limit=64", "--read-only",
            "--tmpfs=/tmp:size=16m", "--user=65534:65534", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "devhub-workspace", *run]

def kill(name, proc):
    try:
        subprocess.run(["docker", "kill", name], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    proc.kill()

def grade(lang, code, inputs):
    if not SLOTS.acquire(timeout=10):
        raise GradeError("The grader is busy. Try again.")
    name = "grade-" + secrets.token_hex(8)
    try:
        p = subprocess.Popen(command(lang, name), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        tail = bytearray()

        def drain():  # keep only the end, so noisy code can't fill memory
            while chunk := p.stderr.read(4096):
                tail.extend(chunk)
                del tail[:-8000]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        timer = threading.Timer(10, kill, (name, p))
        timer.start()
        try:
            p.stdin.write(json.dumps({"code": code, "inputs": inputs}).encode())
            p.stdin.close()
            out = p.stdout.read(100_001)
            if len(out) > 100_000:
                raise GradeError("Your code returned too much output.")
            p.wait(timeout=10)
        finally:
            timer.cancel()
            if p.poll() is None:
                kill(name, p)
            reader.join(timeout=2)
            if has_app_context():
                g.hint = hint(tail.decode(errors="replace"))
        got = json.loads(out)
        if p.returncode or not isinstance(got, list) or len(got) != len(inputs):
            raise ValueError
        return got
    except FileNotFoundError:
        raise GradeError("Grading needs Docker, which is not installed on the server.")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise GradeError("No score: the code has an error or timed out. Also check that Docker "
                         "is running and the devhub-workspace image is built.")
    finally:
        SLOTS.release()
