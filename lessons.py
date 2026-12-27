"""Lesson paths: lessons unlock in order; finishing a track earns a badge."""
import re
from html.parser import HTMLParser
from flask import abort, g, render_template, request
import grader

def tags(*needed):
    def check(code):
        found = []
        p = HTMLParser()
        p.handle_starttag = lambda tag, attrs: found.append(tag)
        p.feed(code)
        return all(found.count(t) >= needed.count(t) for t in needed)
    return check

def css(*patterns):
    def check(code):
        clean = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
        return all(re.search(p, clean, re.I) for p in patterns)
    return check

def run(lang, inputs, expected):
    return lambda code: grader.grade(lang, code, inputs) == expected

FLASK = "from flask import Flask\napp = Flask(__name__)\n\n"
# Each lesson: (title, explanation and task, starter code, check)
TRACKS = {
    "HTML": [
        ("Headings and text", "<h1> is the main heading and <p> a paragraph. Write one of each.", "", tags("h1", "p")),
        ("Lists", "<ul> holds <li> items. Make a list with three items.", "", tags("ul", "li", "li", "li"))],
    "CSS": [
        ("Colour", "Make every h1 blue with the color property.", "h1 {\n}", css(r"h1\s*\{[^}]*(?<![-\w])color\s*:\s*blue")),
        ("Flexbox", "Give .row display: flex and a gap.", ".row {\n}", css(r"\.row\s*\{[^}]*display\s*:\s*flex", r"\.row\s*\{[^}]*gap\s*:"))],
    "JavaScript": [
        ("Functions", "Write solve(n) that returns n doubled.", "function solve(n) {\n}", run("js", [[2], [7], [-4]], [4, 14, -8])),
        ("Arrays", "Write solve(list) that returns the largest number.", "function solve(list) {\n}", run("js", [[[3, 9, 1]], [[-5, -2]]], [9, -2]))],
    "Flask": [
        ("First route", "Make / return the text Hello.", FLASK, run("flask", ["/"], ["Hello"])),
        ("URL values", "Make /hi/<name> return Hi followed by a space and the name.", FLASK, run("flask", ["/hi/Sam", "/hi/Lee"], ["Hi Sam", "Hi Lee"]))],
}

def init(app, q, x, login_required):
    def done():
        return {r["reason"] for r in q("SELECT reason FROM xp WHERE user_id=?", (g.user["id"],))}

    @app.route("/lessons")
    @login_required
    def lessons():
        return render_template("lessons.html", tracks=TRACKS, done=done())

    @app.route("/lessons/<track>/<int:n>", methods=["GET", "POST"])
    @login_required
    def lesson(track, n):
        if track not in TRACKS or n >= len(TRACKS[track]):
            abort(404)
        if n and f"lesson:{track}:{n - 1}" not in done():
            abort(403, "Finish the previous lesson first.")
        title, brief, code, check = TRACKS[track][n]
        result = passed = None
        if request.method == "POST":
            code = request.form.get("code", "")[:20000]
            try:
                passed = check(code)
                result = "Correct." if passed else "Not yet. Read the task again and retry."
            except grader.GradeError as e:
                result = str(e)
            if passed:
                x("INSERT OR IGNORE INTO xp(user_id,reason,points) VALUES(?,?,?)",
                  (g.user["id"], f"lesson:{track}:{n}", 20))
        return render_template("lesson.html", track=track, n=n, title=title, brief=brief, code=code,
                               result=result, more=passed and n + 1 < len(TRACKS[track]))
