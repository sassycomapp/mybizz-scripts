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
reasons = check.check_reading({"items": [{"outputs": ["/out.md"], "passages": [1]}], "full": []}, record)
say("the refusal says a new subagent is needed", any("new subagent" in r for r in reasons))
record.parts = [{"seen": [(1, rule)], "writes": {"/out.md": 5}}]
reasons = check.check_reading({"items": [{"outputs": ["/out.md"], "passages": [1]}], "full": []}, record)
say("no such line when the rule was open first", not any("new subagent" in r for r in reasons))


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
sys.exit(0 if all(results) else 1)
