#!/usr/bin/env python3
"""Compare a task's job sheet with the record of the session that did the task, and test the finished work. Read-only.

  python3 /mnt/c/mybizz/scripts/check-task.py sheet SHEET                    is the job sheet complete and right
  python3 /mnt/c/mybizz/scripts/check-task.py work SHEET SESSION [--since T]  the evidence of the finished task
  python3 /mnt/c/mybizz/scripts/check-task.py reached SESSION DOCUMENT ...    how much of a document reached a session

A job sheet is a YAML file:
  project, run, step, task, title       ticket: only for a ticket of the build loop
  tickets: [..]                         the tickets the task covers; left out, all tickets of the run
  runs_in: step session                 or leading session
  difficulty: ...                       what makes the task easy or hard, for the choice of model and effort
  full: [..]                            documents opened in full
  items:                                the work, in order
    - do: ...
      outputs: [..]
      rules: [{doc: .., sections: [..]}]   the headings that hold the rules; without sections, the whole document
  pointers: [..]                        opened when the work touches them
  scripts: [..]                         used by programs only
  leave_out: [{doc: .., why: ..}]       on the reading list, and why it does not govern this task
  searches: [..]   skills: [..]
  checks:                               each tied to its rule, one of:
    - {rule: .., run: "check-screens.py mb-1-fda app1"}    a check program of C:\\mybizz\\scripts
    - {rule: .., results: FILE.xml}                         test results in which every test passed
    - {rule: .., read: "what to look for"}                  read by the Systems Manager
Exit code 0: passed. 1: refused, with every reason. 2: the check could not run, which is never a pass."""
import argparse, glob, hashlib, importlib.util, json, os, re, shlex, subprocess, sys
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.environ.get("MB_SESSION_RECORDS") or os.path.expanduser("~/.claude/projects")
PROGRAMS = ("check-screens.py",)
WRITES = re.compile(r">|\bcp\b|\bmv\b|\btee\b|sed -i|\.write\(|write_text|dump\(")
ENOUGH = 40                                  # a line this long is told apart from every other line
LONGEST = 1500                               # the Read tool cuts a line after 2,000 characters
MOST = 400_000                               # what one task may have to open: about a third of a session's memory
LATER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|to be (?:decided|confirmed|added|written)|"
                   r"(?:left|deferred|decided) (?:for|to|in) (?:a )?later|in a later (?:step|session|run)", re.I)


class CannotRun(Exception):
    pass


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def disk(path):
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", path)
    return f"/mnt/{m[1].lower()}/" + m[2].replace("\\", "/") if m else path


def text_of(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as problem:
        raise CannotRun(f"{path} cannot be read: {problem.strerror}")


# ---------------------------------------------------------------- the job sheet

def read_sheet(path):
    try:
        sheet = yaml.safe_load(text_of(path))
    except yaml.YAMLError as problem:
        raise CannotRun(f"the job sheet is not valid YAML: {problem}")
    if not isinstance(sheet, dict):
        raise CannotRun("the job sheet is empty")
    for key in ("full", "items", "pointers", "scripts", "leave_out", "searches", "skills", "checks", "tickets"):
        sheet[key] = sheet.get(key) or []
    for key in ("full", "pointers", "scripts"):
        sheet[key] = [disk(p) for p in sheet[key]]
    for item in sheet["items"]:
        item["outputs"] = [disk(p) for p in item.get("outputs") or []]
        item["rules"] = [{"doc": disk(r["doc"]), "sections": r.get("sections") or []} for r in item.get("rules") or []]
    for entry in sheet["leave_out"]:
        entry["doc"] = disk(entry["doc"])
    return sheet


def outputs(sheet):
    return list(dict.fromkeys(p for item in sheet["items"] for p in item["outputs"]))


def section(text, heading):
    """The text under a heading, down to the next heading of its own level or higher. None when there is no such heading."""
    lines, code, start, level = text.split("\n"), False, None, 0
    want = heading.strip().lstrip("#").strip().lower()
    for n, line in enumerate(lines):
        if line.startswith("```"):
            code = not code
        m = None if code else re.match(r"^(#{1,6}) +(.*?)\s*$", line)
        if m and start is not None and len(m[1]) <= level:
            return "\n".join(lines[start:n])
        if m and start is None and m[2].lower() == want:
            start, level = n, len(m[1])
    return None if start is None else "\n".join(lines[start:])


def check_sheet(sheet):
    wrong = [f"the job sheet has no {key}" for key in ("project", "run", "step", "task", "title", "runs_in", "difficulty")
             if not sheet.get(key)]
    if wrong:
        return wrong
    if sheet["runs_in"] not in ("step session", "leading session"):
        wrong.append("runs_in is step session or leading session")
    if not outputs(sheet):
        wrong.append("no item names an output")
    named = set(sheet["full"]) | set(sheet["pointers"]) | set(sheet["scripts"]) | set(outputs(sheet))
    for number, item in enumerate(sheet["items"], 1):
        if not item.get("do"):
            wrong.append(f"item {number} does not say what is done")
        if not item["rules"] and not sheet["full"]:
            wrong.append(f"item {number} names no rule")
        for rule in item["rules"]:
            named.add(rule["doc"])
            if not os.path.isfile(rule["doc"]):
                wrong.append(f"item {number}: no such document: {rule['doc']}")
                continue
            wrong += [f"item {number}: {rule['doc']} has no heading \"{h}\"" for h in rule["sections"]
                      if section(text_of(rule["doc"]), h) is None]
    wrong += [f"no such document: {p}" for p in sheet["full"] + sheet["pointers"] if not os.path.exists(p)]
    for entry in sheet["leave_out"]:
        named.add(entry["doc"])
        if len(str(entry.get("why") or "").strip()) < 10:
            wrong.append(f"left out without a reason: {entry['doc']}")
    opened = {(p, None) for p in sheet["full"]} | {(r["doc"], h) for i in sheet["items"] for r in i["rules"] for h in r["sections"] or [None]}
    size = sum(len((text_of(p) if h is None else section(text_of(p), h)) or "") for p, h in opened if os.path.isfile(p))
    if size > MOST:
        wrong.append(f"the task must open {size:,} characters, more than {MOST:,}: cut it into smaller tasks, or name sections")
    for check in sheet["checks"]:
        kind = [k for k in ("run", "results", "read") if check.get(k)]
        if not check.get("rule") or len(kind) != 1:
            wrong.append(f"a check needs its rule and one of run, results or read: {check}")
        elif kind == ["run"]:
            wrong += program(check["run"])[1]
    if not any(c.get("run") or c.get("results") or c.get("read") for c in sheet["checks"]):
        wrong.append("no check of the finished work")
    tickets = [str(t) for t in sheet["tickets"]] or ([str(sheet["ticket"])] if sheet.get("ticket") else [])
    try:
        listing = load("reading-list").ReadingList(str(sheet["step"]), sheet["project"], sheet["run"], tickets).build()
    except SystemExit as problem:
        raise CannotRun(str(problem))
    for row in listing.rows():
        if row["group"] in ("open", "built", "tests") and row["path"] not in named:
            wrong.append(f"on the reading list, and neither used nor left out with a reason: {row['path']} ({'; '.join(row['why'][:2])})")
    return wrong


# ---------------------------------------------------------------- the session's record

class Record:
    """What a session saw and wrote, in order. A new part begins each time its memory was cleared."""
    def __init__(self, session, since=""):
        agent = session.split("/")
        shape = f"{RECORDS}/*/{agent[0]}.jsonl" if len(agent) == 1 else f"{RECORDS}/*/{agent[0]}/subagents/**/agent-{agent[1]}.jsonl"
        found = glob.glob(shape, recursive=True) if re.fullmatch(r"[\w-]+(/[\w-]+)?", session) else []
        if len(found) != 1:
            raise CannotRun(f"the record of session {session} was not found")
        self.parts, self.uses = [{"seen": [], "writes": {}}], []
        place = 0
        with open(found[0], encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
                    if since and entry.get("timestamp", "") < since:      # cleared before the task began
                        continue
                    self.parts.append({"seen": [], "writes": {}})
                    continue
                content = (entry.get("message") or {}).get("content")
                if not isinstance(content, list) or (since and entry.get("timestamp", "") < since):
                    continue
                for block in content:
                    place += 1
                    if block.get("type") == "tool_result":
                        said = block.get("content")
                        said = said if isinstance(said, str) else "\n".join(b.get("text", "") for b in said or [] if isinstance(b, dict))
                        self.parts[-1]["seen"].append((place, said))
                    elif block.get("type") == "tool_use":
                        self.uses.append((block.get("name", ""), block.get("input") or {}, entry.get("timestamp", "")))
                        self.wrote(place, block)

    def wrote(self, place, block):
        given, writes = block.get("input") or {}, self.parts[-1]["writes"]
        if block.get("name") in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            writes.setdefault(given.get("file_path") or given.get("notebook_path") or "", place)
        elif block.get("name") == "Bash" and WRITES.search(given.get("command", "")):
            writes.setdefault("bash:" + given["command"], place)

    def first_write(self, part, output):
        hits = []
        for target, place in part["writes"].items():
            if target.startswith("bash:"):
                if output in target or os.path.basename(output) in target:
                    hits.append(place)
            elif target == output or target.startswith(output.rstrip("/") + "/"):
                hits.append(place)
        return min(hits, default=None)

    def seen(self, part=None, before=None):
        parts = self.parts if part is None else [part]
        return "\n".join(said for p in parts for place, said in p["seen"] if before is None or place < before)


def telling(text):
    lines = [l.strip() for l in text.split("\n")]
    long = [l[:LONGEST] for l in lines if len(l) >= ENOUGH]
    return long or [l for l in lines if len(l) >= 10]


def reached(text, seen):
    lines = telling(text)
    return sum(l in seen for l in lines), len(lines)


def check_reading(sheet, record):
    """Every governing rule reached the session before the work it governs, and again after each clearing of its memory."""
    wrong, own = [], set(outputs(sheet))
    work = [(f"item {n}", item["outputs"], item["rules"]) for n, item in enumerate(sheet["items"], 1) if item["outputs"]]
    work.append(("the task", outputs(sheet), [{"doc": d, "sections": []} for d in sheet["full"]]))
    for output in own:
        if all(record.first_write(part, output) is None for part in record.parts):
            wrong.append(f"the record shows no writing of {output}")
    everything = record.seen()
    for label, made, rules in work:
        firsts = [min((w for w in (record.first_write(part, o) for o in made) if w is not None), default=None) for part in record.parts]
        for rule in rules:
            if rule["doc"] in own:
                continue
            whole = text_of(rule["doc"])
            for heading in rule["sections"] or [None]:
                text = whole if heading is None else section(whole, heading)
                name = rule["doc"] + (f", {heading}" if heading else "")
                if text is None:
                    wrong.append(f"{label}: {name}: the heading is gone; the job sheet must be written again")
                    continue
                got, total = reached(text, everything)
                if got < total:
                    wrong.append(f"{label}: not opened in full: {name} ({got} of {total} lines reached the session)")
                    continue
                for number, (part, first) in enumerate(zip(record.parts, firsts), 1):
                    if first is not None and reached(text, record.seen(part, first))[0] < total:
                        again = " after its memory was cleared" if number > 1 else ""
                        wrong.append(f"{label}: opened only after the work it governs{again}: {name}")
                        break
    return wrong


def named_documents(project):
    """{short name: path} of every document an agent may name in a receipt; a name two documents share is left out."""
    library, theme = load("map-links").Library(), "/mnt/c/dev/dev-m3-custom-theme/m3-custom-theme-project-library/docs"
    own, shared = {}, {}
    for (source, _slug), path in library.pages.items():
        other = source.endswith("-project-library") and source != f"{project}-project-library"
        if not other and "/anvil-docs/" not in path and "/pdlf-outputs/" not in path:
            (own if source.startswith(project) else shared).setdefault(os.path.basename(path)[:-3].lower(), set()).add(path)
    for path in glob.glob(theme + "/*.md"):
        shared.setdefault(os.path.basename(path)[:-3].lower(), set()).add(path)
    return {n: next(iter(p)) for group in (shared, own) for n, p in group.items() if len(p) == 1}


def check_claims(sheet, record):
    """A receipt that lists a document as read is true."""
    wrong, seen, names = [], record.seen(), None
    for output in outputs(sheet):
        if "receipt" not in os.path.basename(output) or not os.path.isfile(output):
            continue
        names = names or named_documents(sheet["project"])
        for line in (section(text_of(output), "Canonical files read") or "").split("\n"):
            claim = line.strip().strip("|").split("|")[0]
            for part in re.split(r",| and |;", claim):
                for word in re.findall(r"[\w-]+(?:-[\w]+)+|\b[A-Z]{4,}\b|[\w-]+(?=\.md)", part):
                    path = names.get(word.lower())
                    if not path or path in outputs(sheet):
                        continue
                    got, total = reached(text_of(path), seen)
                    if got == 0 or (got * 2 < total and not re.search(r"\bpart\b|\bsections?\b", claim)):
                        reason = f"the receipt says it was read, and the record does not: {path} ({got} of {total} lines)"
                        if reason not in wrong:
                            wrong.append(reason)
    return wrong


# ---------------------------------------------------------------- the finished work

def program(command):
    """(the command as a list, what is wrong with it). Only the check programs beside this one may be named."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = []
    if not words or words[0] not in PROGRAMS or not all(re.fullmatch(r"[\w./:-]+", w) for w in words[1:]) or "--at" in words:
        return [], [f"not a check program of {HERE}: {command}"]
    return [sys.executable, os.path.join(HERE, words[0])] + words[1:], []


def check_work(sheet):
    """(what is wrong, what the reviewer must answer)."""
    wrong, looks = [], []
    for output in outputs(sheet):
        if not os.path.exists(output):
            wrong.append(f"the output does not exist: {output}")
        elif os.path.isfile(output) and output.endswith((".md", ".yaml", ".py", ".html")):
            wrong += [f"a note leaves work for later: {output}:{n}: {line.strip()[:120]}"
                      for n, line in enumerate(text_of(output).split("\n"), 1) if LATER.search(line)]
    for check in sheet["checks"]:
        if check.get("run"):
            command, bad = program(check["run"])
            if bad:
                raise CannotRun(bad[0])
            run = subprocess.run(command, capture_output=True, text=True, timeout=300)
            if run.returncode not in (0, 1):
                raise CannotRun(f"{check['run']}: {(run.stdout + run.stderr).strip()[-300:]}")
            level = rule = ""
            for line in run.stdout.split("\n"):
                head = re.match(r"^(FAULT|LOOK)  (.*): \d+$", line)
                if head:
                    level, rule = head[1], head[2]
                elif line.startswith("   ") and level:
                    (wrong if level == "FAULT" else looks).append(f"{rule}: {line.strip()}" + (f" [{check['rule']}]" if level == "FAULT" else ""))
            if run.returncode == 1 and not any("[" + str(check["rule"]) + "]" in w for w in wrong):
                raise CannotRun(f"{check['run']} failed without naming a fault")
        elif check.get("results"):
            path = disk(check["results"])
            try:
                cases = list(ET.parse(path).getroot().iter("testcase"))
            except (OSError, ET.ParseError) as problem:
                raise CannotRun(f"the test results cannot be read: {path}: {problem}")
            if not cases:
                wrong.append(f"no test in the results: {path} [{check['rule']}]")
            for case in cases:
                if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
                    wrong.append(f"the test did not pass: {case.get('name')} in {path} [{check['rule']}]")
        else:
            looks.append(f"read: {check['read']} [{check['rule']}]")
    return wrong, looks


def check_tools(sheet, record):
    wrong = []
    asked = [n for n, given, _t in record.uses if n.startswith("mcp__gbrain__") or "gbrain" in str(given.get("command", ""))]
    if sheet["searches"] and not asked:
        wrong.append("GBrain was not searched")
    for skill in sheet["skills"]:
        if not any((n == "Skill" and skill in str(given.get("skill"))) or f"/{skill}/SKILL.md" in json.dumps(given) for n, given, _t in record.uses):
            wrong.append(f"the skill was not used: {skill}")
    return wrong


def fingerprint(sheet):
    """One value for the content of every output, so that a pass holds only for the work that was looked at."""
    total = hashlib.sha256()
    for output in sorted(outputs(sheet)):
        files = sorted(os.path.join(d, f) for d, _s, names in os.walk(output) for f in names if "__pycache__" not in d and "/.git" not in d) \
            if os.path.isdir(output) else [output]
        for path in files:
            total.update(path.encode())
            if os.path.exists(path):
                with open(path, "rb") as f:
                    total.update(hashlib.sha256(f.read()).digest())
    return total.hexdigest()


def check_task(sheet, session, since=""):
    record = Record(session, since)
    wrong = check_reading(sheet, record) + check_tools(sheet, record) + check_claims(sheet, record)
    faults, looks = check_work(sheet)
    return wrong + faults, looks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sheet").add_argument("sheet")
    work = commands.add_parser("work")
    work.add_argument("sheet")
    work.add_argument("session")
    work.add_argument("--since", default="", metavar="T")
    seen = commands.add_parser("reached")
    seen.add_argument("session")
    seen.add_argument("documents", nargs="+")
    args = parser.parse_args()
    try:
        if args.command == "reached":
            text = Record(args.session).seen()
            for path in map(disk, args.documents):
                got, total = reached(text_of(path), text)
                print(f"{got} of {total} lines reached the session: {path}")
            return
        sheet, looks = read_sheet(args.sheet), []
        if args.command == "sheet":
            wrong = check_sheet(sheet)
        else:
            wrong, looks = check_task(sheet, args.session, args.since)
    except Exception as problem:
        print(f"check-task: COULD NOT RUN, so nothing is passed: {problem}")
        sys.exit(2)
    for look in looks:
        print("LOOK     " + look)
    for reason in wrong:
        print("REFUSED  " + reason)
    print("PASSED" if not wrong else f"{len(wrong)} reason(s) to refuse")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
