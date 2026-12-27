# DevHub

A small private GitHub-style hub for you and your friends.

**Features:** accounts, solo or joint projects, versioned file uploads + folders,
in-browser editor with syntax-highlighted viewer, tasks, a posts feed (text and photos with comments),
an ideas wall (sticky notes + voting), member management, activity feed.

## Run it
```bash
pip install -r requirements.txt
python app.py                     # http://localhost:5000
```
Keep it private with an invite code (friends need it to register):
```bash
INVITE_CODE=letmein python app.py        # Windows (PowerShell): $env:INVITE_CODE="letmein"; python app.py
```
Data lives in `instance/` (SQLite DB + uploaded files + secret key). Back that folder up.

## Share with friends
Same Wi-Fi: they open `http://<your-LAN-IP>:5000`. Over the internet, host it
(e.g. PythonAnywhere, Render, a VPS behind gunicorn + HTTPS) - for production run
`gunicorn app:app` instead of `python app.py`, and keep INVITE_CODE set.


## Backups
- Per project: Members tab, **Download full backup** (files, every version, tasks, ideas, posts as JSON).
- Whole server: `python backup.py` writes `backups/devhub-<date>.zip` (database + uploads) and keeps the
  newest 14. Schedule it with cron, e.g. `0 3 * * * cd /path/to/devhub && python backup.py`.
  To restore, stop the app, unzip into `instance/`, start it again.

## Keyboard shortcuts (inside a project)
`/` search, then `g` followed by `f` files, `b` board, `t` tasks, `p` posts, `i` ideas, `m` members.
The **Theme** button in the header switches between dark and light themes.

## Student features (no Docker needed)
Open a project to import a zip and **Run this app**. Flask runs in the viewer's browser (Pyodide),
so your server never executes student code. It needs internet for the first load.
Flask data resets when the page is closed. Only Flask and the standard library are set up.
Challenges are graded on the server inside Docker (build the devhub-workspace image first).
Add challenges in `tasks.py`.

## Editor and Linux console (needs Docker)
    pip install -r requirements.txt
    docker build -t devhub-workspace .
    python app.py
Each member gets their own container per project: no internet, limited memory and CPU, stopped after 2 hours.
Editor saves go to the project. Files made or changed in the console are lost when the container stops
unless you press "Save console changes to project" (deletions are not copied). The container keeps its
own copy, so uploads or teammates' saves appear only in the next container.
Set INVITE_CODE, and use HTTPS and gVisor before opening this to the internet.

## Teacher dashboard
Register an account, then run: `flask --app app make-teacher USERNAME`. A Teacher link appears.

## Lessons
Edit `lessons.py` to add lessons. JavaScript and Flask checks need Docker.

## Before class use
- Sign-up needs the invite code `devhub` (set INVITE_CODE to use another). Share it only with your students.
- Back up with `flask --app app backup`. To restore, stop the server and unzip into `instance/`.
- Use HTTPS if students connect over a network.

- A backup is also made on the first visit each day; the newest 14 are kept in `backups/`. Copy them to another drive.
