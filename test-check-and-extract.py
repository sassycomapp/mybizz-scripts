"""Tests the corrections of the two programs. Argument: the folder that holds check-task.py, extract.py and catalogue.py."""
import importlib.util, json, os, sys, tempfile


folder = sys.argv[1]
sys.dont_write_bytecode = True
results = []


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(folder, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def say(name, passed):
    results.append(passed)
    print(("PASS  " if passed else "FAIL  ") + name)


extract, check = load("extract"), load("check-task")

# 1. Lines that stop inside a code block are refused; lines that hold the whole block are taken.
home = "/mnt/c/dev/project-library-global/example.md"                    # a name only; nothing is read
lines = ["## Rules", "text", "```", "## Links", "```", "after"]
extract.source = lambda address: (home, lines)
try:
    extract.passage({"from": home, "heading": "Rules", "lines": "1-4", "why": "a test"})
    say("lines cut inside a code block are refused", False)
except extract.Refused as fault:
    say("lines cut inside a code block are refused", "code block" in str(fault))
try:
    say("lines that hold the whole block are taken", extract.passage({"from": home, "heading": "Rules", "lines": "1-6", "why": "a test"})["last"] == 6)
except extract.Refused as fault:
    print(fault)
    say("lines that hold the whole block are taken", False)


# 2. The form of a verdict.
def one(**more):
    return dict({"test": "DC-01", "place": "form > Logo", "answer": "The logo has its text.", "result": "met"}, **more)


tests = [("23", "DC-01"), ("23", "DC-02")]
say("a verdict that answers every test is complete", check.check_verdict({"checks": [one(), one(test="DC-02")]}, tests) == [])
say("a test without an answer is refused", any("DC-02" in w for w in check.check_verdict({"checks": [one()]}, tests)))
say("a fault without a correction is refused", check.check_verdict({"checks": [one(result="fault"), one(test="DC-02")]}, tests) != [])
say("the second look answers each fault of the first", check.check_verdict({"checks": [one(fault=1)]}, tests, [{}]) == []
    and check.check_verdict({"checks": [one(fault=1)]}, tests, [{}, {}]) != [])

# 5. Small files by subject, and what was saved earlier. Copies in a temporary folder stand in for the documents and the library.
import argparse, contextlib, io
extract = load("extract")


def quietly(function, *given):
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        code = function(*given)
    return code, said.getvalue()


with tempfile.TemporaryDirectory() as place:
    home = place + "/dev-x-app/x-app-project-library/pdlf-outputs"
    librarian = home + "/c23/librarian"
    os.makedirs(librarian)
    extract.PLACES, extract.windows = (place + "/",), lambda path: path
    for name, text in (("roles.md", "## Roles\n\nOnly the Owner may delete a booking, and the screen says so to everyone else.\n"),
                       ("screens.md", "## Screens\n\n" + "A long line of a screen that fills the file beyond its limit, again and again.\n" * 500)):
        with open(f"{place}/{name}", "w", encoding="utf-8") as f:
            f.write(text)

    def made(name, document, heading, **more):
        with open(place + "/list.yaml", "w", encoding="utf-8") as f:
            json.dump({"request": "Who may delete a booking", "passages": [{"from": f"{place}/{document}", "heading": heading, "why": "roles"}], **more}, f)
        return quietly(extract.make, argparse.Namespace(command="make", list=place + "/list.yaml", extract=f"{librarian}/{name}"))

    code, said = made("x-question-big-extract.md", "screens.md", "Screens")
    say("a file of more than 30,000 characters is refused", code == 1 and "30,000" in said and not os.path.exists(librarian + "/x-question-big-extract.md"))
    code, said = made("x-question-roles-extract.md", "roles.md", "Roles")
    say("a small file of one subject is made", code == 0)

    # "saved" looks under /mnt/c/dev: the copy of the library stands in for it
    real = extract.glob.glob, extract.os.path.isdir
    extract.glob.glob = lambda pattern: real[0](pattern.replace("/mnt/c/dev/dev-x-app/x-app-project-library/pdlf-outputs", home))
    extract.os.path.isdir = lambda path: real[1](path.replace("/mnt/c/dev/dev-x-app/x-app-project-library/pdlf-outputs", home))
    ask = argparse.Namespace(project="x-app", words=["delete", "a", "booking"])
    say("a question already answered is served from the saved file", "STANDS " in quietly(extract.saved, ask)[1] and "x-question-roles-extract.md" in quietly(extract.saved, ask)[1])
    said = quietly(extract.copy, argparse.Namespace(saved=librarian + "/x-question-roles-extract.md", extract=home + "/c24/librarian/x-c24-roles-extract.md"))
    say("a saved file that still stands is copied into the next step", said[0] == 0 and os.path.exists(home + "/c24/librarian/x-c24-roles-extract.md"))
    with open(f"{place}/roles.md", "w", encoding="utf-8") as f:
        f.write("## Roles\n\nThe Owner and a Manager may delete a booking.\n")
    after = quietly(extract.saved, ask)[1]
    say("a changed source makes the saved passage invalid", "CHANGED  " in after and "STANDS " not in after)
    said = quietly(extract.copy, argparse.Namespace(saved=librarian + "/x-question-roles-extract.md", extract=home + "/c25/librarian/x-c25-roles-extract.md"))
    say("a saved file whose source changed is not copied", said[0] == 1 and "FETCH AGAIN" in said[1] and not os.path.exists(home + "/c25"))
    extract.glob.glob, extract.os.path.isdir = real
sys.exit(0 if all(results) else 1)
