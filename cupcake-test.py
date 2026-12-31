#!/usr/bin/env python3
"""Has the real Cupcake judge every test of the compiled rules for Claude Code.

The developer runs it, through cupcake-switch.sh. Each test is one tool call, handed to
cupcake-gate.py exactly as Claude Code hands it over. Nothing in a test is carried out.
Exit code 0 only when every test gives the expected answer.
"""
import concurrent.futures
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

RULES = "/mnt/c/dev/project-library-global/rules-cupcake-global/"
GATE = "/mnt/c/mybizz/scripts/cupcake-gate.py"
LIVE = "/home/dev-p/.config/cupcake/policies/claude/"


def message_of(rule, label):
    """The message that a test expects: a rule can hold several, each in the source as - **Label:** "the message"."""
    source = open(RULES + rule + ".md", encoding="utf-8").read()
    part = source.split("## Message shown to the agent on block", 1)[1].split("\n## ", 1)[0]
    return re.search(r'(?m)^- \*\*%s:\*\* "(.+)"\s*$' % re.escape(label), part).group(1)


def judge(test):
    start = time.time()
    done = subprocess.run(["python3", GATE], input=json.dumps(test["call"]), capture_output=True, text=True, timeout=320,
                          env=dict(os.environ, CLAUDE_PROJECT_DIR=test["call"]["cwd"]))
    took = time.time() - start
    if done.returncode != 0:
        return "no answer: " + done.stderr.strip()[:300], took
    if not done.stdout.strip():
        return "allow", took
    answer = json.loads(done.stdout)["hookSpecificOutput"]
    return (answer["permissionDecision"], answer.get("permissionDecisionReason", "")), took


def main():
    tests = json.load(open(RULES + "compiled/tests.json"))
    rules = sorted(f[:-5] for f in os.listdir(LIVE) if f.startswith("cup-") and f != "cup-shared-facts.rego")
    first, alone = judge(next(t for t in tests if t["expect"] == "allow"))
    if first != "allow":
        print("STOP: Cupcake does not work at all. The first test gave:", first)
        sys.exit(1)
    wrong, times = [], []
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for test, (answer, took) in zip(tests, pool.map(judge, tests)):
            times.append(took)
            if test["expect"] == "allow":
                good = answer == "allow"
            else:
                good = isinstance(answer, tuple) and answer[0] == "deny" and message_of(test["rule"], test["message"]) in answer[1]
            if not good:
                wrong.append((test, answer))
    print("%-42s %8s %8s" % ("RULE", "refused", "allowed"))
    for rule in rules:
        count = {e: [t for t in tests if t["rule"] == rule and t["expect"] == e] for e in ("deny", "allow")}
        fault = {e: [w for w, _ in wrong if w["rule"] == rule and w["expect"] == e] for e in ("deny", "allow")}
        cells = ["%d of %d" % (len(count[e]) - len(fault[e]), len(count[e])) for e in ("deny", "allow")]
        print("%-42s %8s %8s%s" % (rule, cells[0], cells[1], "" if not (fault["deny"] or fault["allow"]) else "   WRONG"))
        if not count["deny"] or not count["allow"]:
            wrong.append(({"rule": rule, "expect": "one refused and one allowed test"}, "missing"))

    # Without an answer from Cupcake the gate must refuse
    spec = importlib.util.spec_from_file_location("gate", GATE)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    for name, program in (("Cupcake missing", "/nonexistent/cupcake"), ("Cupcake fails", "/bin/false"), ("Cupcake says nothing", "/bin/true"), ("Rules missing", None)):
        code = ("import importlib.util,sys\ns=importlib.util.spec_from_file_location('g',%r)\ng=importlib.util.module_from_spec(s)\n"
                "s.loader.exec_module(g)\n%s\nsys.argv=['g']\ng.main()\n"
                % (GATE, "g.CUPCAKE=%r" % program if program else "g.RULES='/nonexistent/'"))
        call = {"hook_event_name": "PreToolUse", "cwd": "/tmp", "tool_name": "Read", "tool_input": {"file_path": "/tmp/x"}}
        done = subprocess.run(["python3", "-c", code], input=json.dumps(call), capture_output=True, text=True, timeout=60)
        print("%-42s %s" % (name + ": all work stops", "yes" if done.returncode == 2 else "NO"))
        if done.returncode != 2:
            wrong.append(({"rule": name, "expect": "refusal"}, done.returncode))

    for test, answer in wrong[:10]:
        print("WRONG", test["rule"], "| expected", test["expect"], "| got", answer, "|", json.dumps(test.get("call", {}).get("tool_input", ""))[:200])
    times.sort()
    print("Time added to one tool call: %.1f seconds alone; %.1f (middle) and %.1f (longest) with six at a time" % (alone, times[len(times) // 2], times[-1]))
    print("%d tests, %d rules, %d wrong" % (len(tests), len(rules), len(wrong)))
    sys.exit(1 if wrong else 0)


main()
