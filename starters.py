"""Starter files offered when creating a project from the IDE."""
def page(title, body, js=""):
    return (f'<!doctype html>\n<title>{title}</title>\n<link rel="stylesheet" href="style.css">\n{body}\n'
            + (f'<script src="script.js"></script>\n' if js else ""))

CSS = "body { font-family: sans-serif; max-width: 40rem; margin: 2rem auto; padding: 0 1rem; }\n"
TODO_JS = """document.querySelector("form").onsubmit = e => {
  e.preventDefault();
  const input = document.querySelector("input");
  const item = document.createElement("li");
  item.textContent = input.value;
  item.onclick = () => item.remove();
  document.querySelector("ul").append(item);
  input.value = "";
};
"""
FLASK_APP = """from flask import Flask, render_template, request

app = Flask(__name__)
messages = []

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        messages.append(request.form["text"])
    return render_template("index.html", messages=messages)

if __name__ == "__main__":
    app.run()
"""
FLASK_PAGE = """<!doctype html>
<h1>Guestbook</h1>
<form method="post"><input name="text" required> <button>Post</button></form>
<ul>{% for m in messages %}<li>{{ m }}</li>{% endfor %}</ul>
"""

STARTERS = {
    "portfolio": ("Portfolio page", {
        "index.html": page("Portfolio", "<h1>Your name</h1>\n<p>About you.</p>\n<h2>Projects</h2>\n<ul><li>First project</li></ul>"),
        "style.css": CSS}),
    "todo": ("To-do app", {
        "index.html": page("To-do", "<h1>To-do</h1>\n<form><input required> <button>Add</button></form>\n<ul></ul>", js="yes"),
        "style.css": CSS, "script.js": TODO_JS}),
    "flask": ("Flask guestbook", {"app.py": FLASK_APP, "templates/index.html": FLASK_PAGE}),
}
