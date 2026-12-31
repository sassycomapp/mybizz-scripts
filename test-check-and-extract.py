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


# 2. A document of the group 'built' is named by the extract.
def fake_run(command, **_rest):
    with open(command[command.index("--json") + 1], "w", encoding="utf-8") as f:
        json.dump({"documents": [{"path": home, "group": "built", "why": ["built from: a test"]}]}, f)
    return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()


extract.subprocess.run = fake_run
say("a 'built' document is named as not quoted", len(extract.unquoted("23 mb-1-fda app1", [], {"left_out": [], "outdated": []})) == 1)

# 3. A write before its rule was open says that the session cannot put it right.
rule = "A rule line that is long enough to be told apart from every other line."
check.passages_of = lambda sheet: [{"name": "/mnt/c/dev/no-such-document.md", "text": rule}]
record = check.Record.__new__(check.Record)
record.parts = [{"seen": [(5, rule)], "writes": {"/out.md": 1}}]
reasons = check.check_reading({"items": [{"outputs": ["/out.md"]}], "full": []}, record)
say("the refusal says a new subagent is needed", any("new subagent" in r for r in reasons))
record.parts = [{"seen": [(1, rule)], "writes": {"/out.md": 5}}]
reasons = check.check_reading({"items": [{"outputs": ["/out.md"]}], "full": []}, record)
say("no such line when the rule was open first", not any("new subagent" in r for r in reasons))

with tempfile.TemporaryDirectory() as place:
    full, links = place + "/config.md", "\n## Links\n\n- **Uses:** a document that was linked before the work began.\n"
    text = "---\nupdated: \"2026-01-01\"\n---\n# Config\n\n" + rule + "\n" + links
    record.parts = [{"seen": [(1, text)], "writes": {"/out.md": 5}}]
    sheet = {"items": [{"outputs": ["/out.md"]}], "full": [full]}
    for name, now, passes in (("a link added to a document that was read does not send the work back", text + "- **Uses:** a document that was linked while the work was under way.\n", True),
                              ("a rule added to a document that was read sends the work back", text.replace(rule, rule + "\nA new rule that was written while the work was under way."), False)):
        with open(full, "w", encoding="utf-8") as f:
            f.write(now)
        say(name, any("not opened in full" in r for r in check.check_reading(sheet, record)) != passes)


# 4. What a clearing keeps, the agent still holds; what it drops, the agent does not.
def read(uuid, said):
    return {"uuid": uuid, "message": {"content": [{"type": "tool_result", "content": said}]}}


dropped = "A second line, also long enough to be told apart from every other line."
with tempfile.TemporaryDirectory() as records:
    os.mkdir(os.path.join(records, "project"))
    with open(os.path.join(records, "project", "session.jsonl"), "w", encoding="utf-8") as f:
        for entry in (read("gone", dropped), read("held", rule), {"type": "system", "subtype": "compact_boundary",
                      "compactMetadata": {"preservedMessages": {"uuids": ["held"]}}},
                      {"message": {"content": [{"type": "tool_use", "name": "Write", "input": {"file_path": "/out.md"}}]}}):
            f.write(json.dumps(entry) + "\n")
    check.RECORDS = records
    after = check.Record("session").parts[1]
    held = check.Record("session").seen(after, after["writes"]["/out.md"])
say("a message kept by a clearing counts as open", rule in held)
say("a message dropped by a clearing does not count", dropped not in held)

# The watch counts a result once, also where the record holds it twice.
watch = load("agency-watch")
with tempfile.TemporaryDirectory() as place:
    twice = {"timestamp": "2026-01-01T10:00:00Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "one", "content": "x" * 100}]}}
    other = {"timestamp": "2026-01-01T10:00:01Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "two", "content": "x" * 10}]}}
    with open(place + "/agent.jsonl", "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(e) for e in (twice, twice, other)))
    say("the watch counts each result once", watch.read(place + "/agent.jsonl")[3] == 110)

# A verdict may copy a question with the word LOOK in front, as the check prints it.
for name, look in (("with", "LOOK     The logo has a text. Read: the form"), ("without", "The logo has a text. Read: the form")):
    given = {"findings": [], "answers": [{"look": look, "answer": "Met on both forms.", "source": "/x.md > Logo"}]}
    say(f"a question copied {name} the word LOOK is answered", check.check_verdict(given, ["The logo has a text. Read: the form"]) == [])
say("a question without an answer is still refused", len(check.check_verdict({"findings": [], "answers": []}, ["The logo has a text. Read: the form"])) == 1)

# Each task under way has its 8 agents, for at most three tasks side by side.
gate = load("cupcake-gate")
for running, most in ((0, 8), (1, 8), (2, 16), (3, 24), (5, 24)):
    gate.under_way = lambda slug, n=running: (0, [{"status": "in_progress"}] * n or [{"status": "pending"}] * 4)
    say(f"{running} tasks under way: {most} agents", gate.limits({"session_id": "no-such-session", "tool_input": {"model": "sonnet"}}, "dev-mb-1-fda")["agents"] == most)

# 5. Small files by subject, and what was saved earlier. Copies in a temporary folder stand in for the documents and the library.
import argparse, contextlib, io, shutil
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
    with open(f"{place}/roles.md", "w", encoding="utf-8") as f:
        f.write("## Roles\n\nThe Owner and a Manager may delete a booking.\n")
    after = quietly(extract.saved, ask)[1]
    say("a changed source makes the saved passage invalid", "CHANGED  " in after and "STANDS " not in after)
    extract.glob.glob, extract.os.path.isdir = real

    # 6. The extract of a task counts what the files by subject beside it quote.
    def listing(command, **_rest):
        with open(command[command.index("--json") + 1], "w", encoding="utf-8") as f:
            json.dump({"documents": [{"path": f"{place}/roles.md", "group": "open", "why": ["a test"]}]}, f)
        return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    extract.subprocess.run = listing
    shutil.copy(librarian + "/x-question-roles-extract.md", librarian + "/x-task-01-rules-roles-extract.md")
    beside, told = extract.subjects(librarian + "/x-task-01-extract.md")
    say("the task's extract sees what a file beside it quotes", [p["name"] for p in beside] != [] and extract.unquoted("23 mb-1-fda app1", beside, told) == [])
sys.exit(0 if all(results) else 1)
