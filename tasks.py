# Add tasks here. case() returns (input, expected) with fresh random values.
def total(r):
    nums = [r.randint(-50, 50) for _ in range(6)]
    return [nums], sum(x for x in nums if x > 0 and x % 2 == 0)

def reverse(r):
    words = r.sample(["code", "flask", "html", "css", "loop", "array"], 4)
    return [" ".join(words)], " ".join(words[::-1])

def add(r):
    a, b = r.randint(1, 999), r.randint(1, 999)
    return f"/add/{a}/{b}", str(a + b)

TASKS = {
    "even-sum": dict(title="Sum the positive even numbers", lang="js", points=50, case=total,
        brief="Write solve(nums) that returns the sum of the positive even numbers.",
        starter="function solve(nums) {\n  \n}"),
    "reverse-words": dict(title="Reverse the words", lang="js", points=75, case=reverse,
        brief="Write solve(text) that returns the words in reverse order.",
        starter="function solve(text) {\n  \n}"),
    "add-route": dict(title="Your first Flask route", lang="flask", points=100, case=add,
        brief="Make /add/<a>/<b> return the sum of two whole numbers as plain text.",
        starter="from flask import Flask\napp = Flask(__name__)\n\n# add your route here\n"),
}
