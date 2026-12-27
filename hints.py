"""Plain-language hints. Only the error type and line are shown, never the message,
because a message could be used to print hidden test inputs."""
import re

HINTS = {
    "IndentationError": "Check the spaces at the start of your lines. Use 4 per level.",
    "SyntaxError": "Look for a missing bracket, quote or colon.",
    "NameError": "A name is used before it exists. Check the spelling and imports.",
    "ReferenceError": "A name is used before it exists. Is your function called solve?",
    "TypeError": "A value has the wrong type, or a function got the wrong arguments.",
    "ModuleNotFoundError": "That module isn't installed in the grader.",
    "KeyError": "You asked a dictionary for a key it doesn't have.",
    "IndexError": "You went past the end of a list.",
    "ValueError": "A value couldn't be converted or used.",
    "ZeroDivisionError": "Your code divides by zero.",
    "AttributeError": "That object has no such property or method. Check the spelling.",
    "RangeError": "Check for recursion that never stops.",
}

def hint(stderr):
    found = re.findall(r"\b(" + "|".join(HINTS) + r")\b", stderr)
    if not found:
        return ""
    lines = re.findall(r'student\.py", line (\d+)', stderr)
    where = f" on line {lines[-1]}" if lines else ""
    return f"{found[-1]}{where}: {HINTS[found[-1]]}"
