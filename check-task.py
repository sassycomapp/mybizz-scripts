#!/usr/bin/env python3
"""Compare a task's job sheet with the record of the agent that did the task, and test the finished work. Read-only.

  python3 /mnt/c/mybizz/scripts/check-task.py sheet SHEET                    is the job sheet complete and right
  python3 /mnt/c/mybizz/scripts/check-task.py criteria CRITERIA EXTRACT      are the criteria complete and right
  python3 /mnt/c/mybizz/scripts/check-task.py work SHEET SESSION [--since T]  the evidence of the finished task
  python3 /mnt/c/mybizz/scripts/check-task.py reached SESSION DOCUMENT ...    how much of a document reached an agent

The files of a task stand together in the step's tasks folder. Each is YAML, except the extract, which extract.py writes.

The task map, by the Controller. Its name ends with map.yaml:
  project, run, step                    ticket: only for a ticket of the build loop
  tasks:
    - task: 1
      title: ...
      output: ...                       what the task delivers
      scope: ...                        what belongs to it, and what does not
      difficulty: ...                   what makes it easy or hard, for the choice of model and effort
      minutes: 60                       its time limit
      needs: []                         the tasks it depends on, by number
      writes: [..]                      the files it writes

The criteria, by the QC. Their name ends with task-NN-criteria.yaml:
  project, run, step, task, ticket
  criteria:
    - must: ...                         what the finished work must meet
      sources: [2, 5]                   passages of the extract by number, or "FILE > HEADING" for an approved intent or a test
      run: "check-screens.py mb-1-fda app1"    proved by a check program of C:\\mybizz\\scripts, or
      results: FILE.xml                        by test results in which every test passed, or
      read: ...                                by reading: what the QC looks at
  no_rule: [{passage: 3, why: ..}]      a passage that states no rule to prove. Every other passage has a criterion

The job sheet, by the Orchestrator. Its name ends with task-NN.yaml. It points to the other three and copies none of them:
  project, run, step, task, ticket
  map: ..   extract: ..   criteria: ..
  items:                                the work, in order
    - do: ...
      outputs: [..]
      passages: [1, 4]                  the passages of the extract that govern this item. One that no item names governs the whole task
      material: [..]                    the Librarian's files by type of data that this item needs, and no other
  full: [..]                            opened in full beside the extract, such as the result of an earlier task
  pointers: [..]                        opened when the work touches them
  skills: [..]

The verdict, by the QC. Its name ends with task-NN-verdict.yaml:
  findings: [{place: .., rule: .., correction: ..}]     rule is its document and section. Empty for a pass
  answers: [{look: .., answer: .., source: ..}]         one for each LOOK line, copied exactly
Exit code 0: passed. 1: refused, with every reason. 2: the check could not run, which is never a pass."""
import argparse, glob, hashlib, importlib.util, json, os, re, shlex, subprocess, sys
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.environ.get("MB_SESSION_RECORDS") or os.path.expanduser("~/.claude/projects")
PROGRAMS = ("check-screens.py",)
PROOFS = ("run", "results", "read")
TEXTS = (".md", ".py", ".html", ".yaml", ".css")   # a finished file the QC reads whole
WRITES = re.compile(r">|\bcp\b|\bmv\b|\btee\b|sed -i|\.write\(|write_text|dump\(")
ENOUGH = 40                                  # a line this long is told apart from every other line
LONGEST = 1500                               # the Read tool cuts a line after 2,000 characters
CLOSED = re.compile(r"^/mnt/c/(dev/project-library-global/(?!test-suite/)|pdlf/pdlf-library/(specifications|policy|docs)-local/|dev/dev-[^/]+/[^/]+-project-library/docs(-local)?/)")   # the Librarian's
ONE_FILE = 80_000                            # a file that opens in one go
MOST = 480_000                               # what one task is given: 120,000 tokens, 30% of the context window, at four characters a token
LATER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|to be (?:decided|confirmed|added|written)|"
                   r"(?:left|deferred|decided) (?:for|to|in) (?:a )?later|in a later (?:step|session|run)", re.I)


PARTS = ("map", "extract", "criteria")        # the files a job sheet joins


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

def read_yaml(path, what):
    try:
        data = yaml.safe_load(text_of(path))
    except yaml.YAMLError as problem:
        raise CannotRun(f"{what} is not valid YAML: {problem}")
    if not isinstance(data, dict):
        raise CannotRun(f"{what} is empty")
    return data


def read_sheet(path):
    sheet = read_yaml(path, "the job sheet")
    for key in ("full", "items", "pointers", "skills"):
        sheet[key] = sheet.get(key) or []
    for key in ("full", "pointers"):
        sheet[key] = [disk(p) for p in sheet[key]]
    for key in PARTS:
        sheet[key] = disk(str(sheet.get(key) or ""))
    for item in sheet["items"]:
        item["outputs"] = [disk(p) for p in item.get("outputs") or []]
        item["passages"] = item.get("passages") or []
        item["material"] = [disk(p) for p in item.get("material") or []]
    return sheet


def content(path):
    """One value for a job sheet with its extract and its criteria: what the ledger records, and what a start is held to.
    The front matter of the extract does not count, because the program that saves a document writes it."""
    sheet, total = read_sheet(path), hashlib.sha256(text_of(path).encode())
    for key in ("extract", "criteria"):
        if sheet[key]:
            total.update(hashlib.sha256(re.sub(r"\A---\n.*?\n---\n\n?", "", text_of(sheet[key]), count=1, flags=re.S).encode()).digest())
    for path in material(sheet):
        total.update(hashlib.sha256(re.sub(r"\A---\n.*?\n---\n\n?", "", text_of(path) if os.path.isfile(path) else "", count=1, flags=re.S).encode()).digest())
    return total.hexdigest()


def material(sheet):
    return list(dict.fromkeys(p for item in sheet["items"] for p in item.get("material") or []))


def outputs(sheet):
    return list(dict.fromkeys(p for item in sheet["items"] for p in item["outputs"]))


def step_of(data):
    return f"{int(data['step']):02d}" if str(data.get("step")).isdigit() else str(data.get("step")).upper()


def name_of(data):
    """The step a map, a job sheet or criteria belong to."""
    return str(data.get("project")), str(data.get("run")), step_of(data), str(data.get("ticket") or "")


def passages_of(sheet):
    """[{name, text}] of the extract, in order, exactly as they stand in it."""
    try:
        return load("extract").read(sheet["extract"])[1]
    except SystemExit:
        raise CannotRun(f"{sheet['extract']} cannot be read")
    except Exception as problem:
        raise CannotRun(f"{sheet['extract']}: {problem}")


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


def check_map(data):
    """What is wrong with a task map."""
    wrong = [f"the map has no {key}" for key in ("project", "run", "step") if not data.get(key)]
    tasks = data.get("tasks") or []
    if not tasks or [t.get("task") for t in tasks] != list(range(1, len(tasks) + 1)):
        return wrong + ["a map lists its tasks as 1, 2, 3 and so on"]
    for t in tasks:
        wrong += [f"task {t['task']} does not state its {key}" for key in ("title", "output", "scope", "difficulty", "writes") if not t.get(key)]
        if type(t.get("minutes")) is not int or t["minutes"] < 1:
            wrong.append(f"task {t['task']} does not state its time limit in minutes")
        if not isinstance(t.get("needs"), list) or not all(type(n) is int and 0 < n < t["task"] for n in t["needs"]):
            wrong.append(f"task {t['task']}: needs is a list of earlier tasks, or [] for none")
    return wrong


def check_criteria(data, passages):
    """What is wrong with the criteria of a task, beside its extract."""
    wrong, met = [], set()
    if not data.get("criteria"):
        wrong.append("there is no criterion")
    for number, c in enumerate(data.get("criteria") or [], 1):
        kind = [k for k in PROOFS if c.get(k)]
        if len(str(c.get("must") or "").strip()) < 10:
            wrong.append(f"criterion {number} does not say what the work must meet")
        if len(kind) != 1:
            wrong.append(f"criterion {number} is proved by one of run, results or read")
        elif kind == ["run"]:
            wrong += program(str(c["run"]))[1]
        if not isinstance(c.get("sources"), list) or not c["sources"]:
            wrong.append(f"criterion {number} names no source")
            continue
        for source in c["sources"]:
            if type(source) is int:
                met.add(source)
                if not 1 <= source <= len(passages):
                    wrong.append(f"criterion {number}: the extract has no passage {source}")
                continue
            file, _mark, heading = str(source).partition(" > ")
            if not os.path.isfile(disk(file)):
                wrong.append(f"criterion {number}: no such document: {file}")
            elif file.endswith(".md") and (not heading or section(text_of(disk(file)), heading) is None):
                wrong.append(f"criterion {number}: no such heading: {source}")
    for row in data.get("no_rule") or []:
        met.add(row.get("passage"))
        if len(str(row.get("why") or "").strip()) < 10:
            wrong.append(f"passage {row.get('passage')} is without a criterion, and no reason is given")
    return wrong + [f"passage {n} of the extract has no criterion: {p['name']}" for n, p in enumerate(passages, 1) if n not in met]


def check_extract(sheet):
    """(what is wrong, the task line). extract.py compares every passage with its source, word for word."""
    run = subprocess.run([sys.executable, os.path.join(HERE, "extract.py"), "check", sheet["extract"]], capture_output=True, text=True, timeout=300)
    if run.returncode not in (0, 1):
        raise CannotRun(f"extract.py: {(run.stdout + run.stderr).strip()[-300:]}")
    if run.returncode:
        return ["the extract: " + line[len("REFUSED  "):] for line in run.stdout.split("\n") if line.startswith("REFUSED  ")] or ["the extract is refused"], []
    words = next((r[len("Task: "):].split() for r in load("extract").read(sheet["extract"])[0] if r.startswith("Task: ")), [])
    project, run_name, step, ticket = name_of(sheet)
    if len(words) < 3 or words[1:3] != [project, run_name]:
        return ["the extract was made for another project or run"], []
    if ticket:                                               # a ticket is one task, under Step 39, and covers Steps 35 to 39
        if not re.fullmatch(r"3[5-9]A?", words[0].upper()) or [w.split("-")[0] for w in words[4::2]] != [ticket.split("-")[0]]:
            return [f"the extract was made for another ticket than {ticket}"], []
    elif step_of({"step": words[0]}) != step:
        return [f"the extract was made for Step {words[0]}"], []
    return [], words


def check_sheet(sheet):
    wrong = [f"the job sheet has no {key}" for key in ("project", "run", "step", "task") + PARTS if not sheet.get(key)]
    if wrong:
        return wrong
    ends = {"map": "map.yaml", "extract": f"task-{int(sheet['task']):02d}-extract.md", "criteria": f"task-{int(sheet['task']):02d}-criteria.yaml"}
    for key in PARTS:
        if not sheet[key].endswith(ends[key]):
            wrong.append(f"the name of the {key} ends with {ends[key]}: {sheet[key]}")
        elif not os.path.isfile(sheet[key]):
            wrong.append(f"no such file: {sheet[key]}")
    if wrong:
        return wrong
    tasks = read_yaml(sheet["map"], "the map")
    wrong += check_map(tasks)
    if name_of(tasks) != name_of(sheet) or int(sheet["task"]) not in [t.get("task") for t in tasks.get("tasks") or []]:
        wrong.append("the map does not hold this task")
    faults, words = check_extract(sheet)
    if faults:
        return wrong + faults
    passages, criteria = passages_of(sheet), read_yaml(sheet["criteria"], "the criteria")
    if name_of(criteria) != name_of(sheet) or criteria.get("task") != sheet["task"]:
        wrong.append("the criteria belong to another task")
    wrong += check_criteria(criteria, passages)
    if not outputs(sheet):
        wrong.append("no item names an output")
    for number, item in enumerate(sheet["items"], 1):
        if not item.get("do"):
            wrong.append(f"item {number} does not say what is done")
        wrong += [f"item {number}: the extract has no passage {n}" for n in item["passages"] if type(n) is not int or not 1 <= n <= len(passages)]
    wrong += [f"no such document: {p}" for p in sheet["full"] + sheet["pointers"] if not os.path.exists(p)]
    wrong += [f"a document reaches the subagent as passages of the extract, not under pointers: {p}" for p in sheet["pointers"] if CLOSED.match(p)]
    for path in material(sheet):
        if not os.path.isfile(path) or not path.endswith("-extract.md"):
            wrong.append(f"material is a file that the Librarian made: {path}")
            continue
        done = subprocess.run([sys.executable, os.path.join(HERE, "extract.py"), "check", path], capture_output=True, text=True, timeout=300)
        if done.returncode:
            wrong.append(f"the material {os.path.basename(path)}: {(done.stdout + done.stderr).strip()[:300]}")
        if len(text_of(path)) > ONE_FILE:
            wrong.append(f"the material {os.path.basename(path)} holds {len(text_of(path)):,} characters, more than {ONE_FILE:,}: divide it")
    size = len(text_of(sheet["criteria"])) + sum(len(text_of(p)) for p in material(sheet) if os.path.isfile(p)) + sum(len(p["text"]) for p in passages) + sum(len(text_of(p)) for p in sheet["full"] if os.path.isfile(p))
    if size > MOST:
        wrong.append(f"the task must open {size:,} characters, more than {MOST:,}: cut it into smaller tasks, or name sections")
    try:
        listing = load("reading-list").ReadingList(words[0], sheet["project"], sheet["run"], words[4::2]).build()
    except SystemExit as problem:
        raise CannotRun(str(problem))
    named, told = set(sheet["full"]) | set(sheet["pointers"]) | set(outputs(sheet)), text_of(sheet["extract"])
    windows = load("extract").windows
    for row in listing.rows():
        if row["group"] in ("open", "built", "tests") and row["path"] not in named and windows(row["path"]) not in told:
            wrong.append(f"on the reading list, and not accounted for in the extract: {row['path']} ({'; '.join(row['why'][:2])})")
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
        place, results = 0, {}                                     # results: what each message showed the agent
        with open(found[0], encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
                    if since and entry.get("timestamp", "") < since:      # cleared before the task began
                        continue
                    # A clearing keeps the latest messages as they are. The agent still holds them, so the new part begins with them.
                    kept = ((entry.get("compactMetadata") or {}).get("preservedMessages") or {}).get("uuids") or []
                    self.parts.append({"seen": [(place, said) for one in kept for said in results.get(one, [])], "writes": {}})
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
                        results.setdefault(entry.get("uuid"), []).append(said)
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
    """Every governing passage reached the agent before the work it governs, and again after each clearing of its memory."""
    wrong, own, passages = [], set(outputs(sheet)), passages_of(sheet)
    extract = load("extract")
    title = lambda n: f"passage {n} of the extract, {passages[n - 1]['name']}"
    given = {n for item in sheet["items"] for n in item["passages"]}
    work = [(f"item {number}", item["outputs"], [(title(n), passages[n - 1]["text"]) for n in item["passages"]]
             + [(f"the material {os.path.basename(p)}", text_of(p)) for p in item.get("material") or []])
            for number, item in enumerate(sheet["items"], 1) if item["outputs"]]
    work.append(("the task", outputs(sheet), [(title(n), p["text"]) for n, p in enumerate(passages, 1) if n not in given]
                 + [(d, text_of(d)) for d in sheet["full"] if d not in own]))
    for n, p in enumerate(passages, 1):                      # a rule that was changed while the work was under way
        source = extract.disk(p["name"].partition(" > ")[0])
        if source not in own and (not os.path.isfile(source) or p["text"] not in text_of(source)):
            wrong.append(f"the source has changed since the extract was made: {title(n)}. The Librarian makes it again")
    for output in own:
        if all(record.first_write(part, output) is None for part in record.parts):
            wrong.append(f"the record shows no writing of {output}")
    everything = record.seen()
    for label, made, rules in work:
        firsts = [min((w for w in (record.first_write(part, o) for o in made) if w is not None), default=None) for part in record.parts]
        for name, text in rules:
            got, total = reached(text, everything)
            if got < total:
                wrong.append(f"{label}: not opened in full: {name} ({got} of {total} lines reached the session)")
                continue
            for number, (part, first) in enumerate(zip(record.parts, firsts), 1):
                if first is not None and reached(text, record.seen(part, first))[0] < total:
                    again = " after its memory was cleared" if number > 1 else ""
                    wrong.append(f"{label}: opened only after the work it governs{again}: {name}")
                    break
    if any(": opened only after the work it governs" in reason for reason in wrong):
        wrong.append("this session cannot put right what it wrote before a rule was open: the task goes to a new subagent")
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
    """(what is wrong, what the QC must answer)."""
    wrong, looks = [], []
    for output in outputs(sheet):
        if not os.path.exists(output):
            wrong.append(f"the output does not exist: {output}")
        elif os.path.isfile(output) and output.endswith((".md", ".yaml", ".py", ".html")):
            wrong += [f"a note leaves work for later: {output}:{n}: {line.strip()[:120]}"
                      for n, line in enumerate(text_of(output).split("\n"), 1) if LATER.search(line)]
    passages = passages_of(sheet)
    for check in read_yaml(sheet["criteria"], "the criteria").get("criteria") or []:
        check["rule"] = "; ".join(passages[s - 1]["name"] if type(s) is int else str(s) for s in check["sources"])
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
            looks.append(re.sub(r"\s+", " ", f"{check['must']} Read: {check['read']} [{check['rule']}]").strip())
    return wrong, looks


def check_verdict(verdict, looks):
    """What is wrong with a verdict that passes the work, or with the form of its findings."""
    if not isinstance(verdict.get("findings"), list):
        return ["the verdict does not state its findings; [] is a pass"]
    wrong = [f"finding {n} does not state its {key}" for n, f in enumerate(verdict["findings"], 1) for key in ("place", "rule", "correction")
             if not isinstance(f, dict) or len(str(f.get(key) or "").strip()) < 5]
    if verdict["findings"]:
        return wrong
    same = lambda text: re.sub(r"\s+", " ", str(text)).strip()
    answers = {same(a.get("look")): a for a in verdict.get("answers") or []}
    for look in looks:
        given = answers.get(same(look))
        if not given or len(str(given.get("answer") or "")) < 10 or not given.get("source"):
            wrong.append(f"no answer with its source for: {look}")
    return wrong


def finished(sheet, record):
    """The texts the QC reads whole: every output, and in an output that is a folder every file the agent wrote there."""
    found = []
    for output in outputs(sheet):
        if os.path.isdir(output):
            found += [t for _name, given, _t in record.uses for t in [str(given.get("file_path") or "")] if t.startswith(output.rstrip("/") + "/")]
        else:
            found.append(output)
    return [p for p in dict.fromkeys(found) if p.endswith(TEXTS) and os.path.isfile(p)]


def check_tools(sheet, record):
    return [f"the skill was not used: {skill}" for skill in sheet["skills"]
            if not any((n == "Skill" and skill in str(given.get("skill"))) or f"/{skill}/SKILL.md" in json.dumps(given) for n, given, _t in record.uses)]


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
    judged = commands.add_parser("criteria")
    judged.add_argument("criteria")
    judged.add_argument("extract")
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
        looks = []
        if args.command == "criteria":
            wrong = check_criteria(read_yaml(disk(args.criteria), "the criteria"), passages_of({"extract": disk(args.extract)}))
        elif args.command == "sheet":
            wrong = check_sheet(read_sheet(args.sheet))
        else:
            wrong, looks = check_task(read_sheet(args.sheet), args.session, args.since)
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
