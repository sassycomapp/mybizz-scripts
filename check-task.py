#!/usr/bin/env python3
"""Compare a task's job sheet with the record of the agent that did the task, and test the finished work. Read-only.

  python3 /mnt/c/mybizz/scripts/check-task.py sheet SHEET                    is the job sheet complete and right
  python3 /mnt/c/mybizz/scripts/check-task.py work SHEET SESSION [--since T]  the evidence of the finished task
  python3 /mnt/c/mybizz/scripts/check-task.py reached SESSION DOCUMENT ...    how much of a document reached an agent

The files of a task stand in the step's tasks folder, each in YAML. The Librarian's files stand in its librarian folder, each
written by extract.py and small: task-NN-extract.md holds what governs the whole task; task-NN-rules-SUBJECT-extract.md the
rules of one subject; task-NN-SUBJECT-extract.md what the work is about.

The task map, by the Controller. Its name ends with map.yaml:
  project, run, step                    ticket: only for a ticket of the build loop
  tasks:
    - task: 1
      title: ...
      output: ...                       what the task delivers
      scope: ...                        what belongs to it, and what does not
      model: sonnet                     sonnet, or opus where the work needs it: the agent that does the task, and its QC
      effort: medium                    low, medium or high
      size: 180000                      characters: what the task must read, and three times what it writes
      minutes: 60                       its time limit
      needs: []                         the tasks it depends on, by number
      writes: [..]                      the files it writes

The job sheet, by the Orchestrator. Its name ends with task-NN.yaml:
  project, run, step, task, ticket
  map: ..   extract: ..                 the task map, and the file of what governs the whole task
  criteria:                             what the finished work must meet
    - must: ...
      sources: [2, "rules-roles:1"]     passage 2 of the extract, passage 1 of the file rules-roles, or "FILE > HEADING" for an approved intent or a test
      run: "check-screens.py mb-1-fda app1"    proved by a check program of C:\\mybizz\\scripts, or
      results: FILE.xml                        by test results in which every test passed, or
      read: ...                                by reading: what the QC looks at
  no_rule: [{passage: 3, why: ..}]      a passage that states no rule to prove. Every other passage of the extract and the files of rules has a criterion
  items:                                the work, in order
    - do: ...
      outputs: [..]
      files: [..]                       the Librarian's files this item needs, and no other. Every file of rules of the task is in one item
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
RULES = re.compile(r"-task-\d+-(rules-[\w-]+)-extract\.md$")       # a file of rules: each of its passages has a criterion
REFERENCE = re.compile(r"rules-[\w-]+:\d+")
MOST = 150_000                               # what a task must open: the job sheet, the Librarian's files and the documents under full
SIZE = 300_000                               # a task's size in the map: what it reads, and three times what it writes
TICKET = 2                                   # a ticket is one task for five steps: both figures twice
COVERAGE = ("The criteria of the job sheet cover every rule that governs this work and state what it must make possible. "
            "A rule without its criterion is a finding [the extract and the files of rules]")
LATER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|to be (?:decided|confirmed|added|written)|"
                   r"(?:left|deferred|decided) (?:for|to|in) (?:a )?later|in a later (?:step|session|run)", re.I)


PARTS = ("map", "extract")                    # the files a job sheet joins to its items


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
    sheet["path"] = os.path.abspath(disk(path))
    for key in ("full", "items", "pointers", "skills", "criteria", "no_rule"):
        sheet[key] = sheet.get(key) or []
    for key in ("full", "pointers"):
        sheet[key] = [disk(p) for p in sheet[key]]
    for key in PARTS:
        sheet[key] = disk(str(sheet.get(key) or ""))
    for item in sheet["items"]:
        item["outputs"] = [disk(p) for p in item.get("outputs") or []]
        item["files"] = [disk(p) for p in item.get("files") or []]
    return sheet


def content(path):
    """One value for a job sheet with the Librarian's files it names: what the ledger records, and what a start is held to.
    The front matter of a file does not count, because the program that saves a document writes it."""
    sheet, total = read_sheet(path), hashlib.sha256(text_of(path).encode())
    for one in ([sheet["extract"]] if sheet["extract"] else []) + files_of(sheet):
        text = text_of(one) if os.path.isfile(one) else ""
        total.update(hashlib.sha256(re.sub(r"\A---\n.*?\n---\n\n?", "", text, count=1, flags=re.S).encode()).digest())
    return total.hexdigest()


def files_of(sheet):
    """The Librarian's files that the items name."""
    return list(dict.fromkeys(p for item in sheet["items"] for p in item.get("files") or []))


def rule_files(sheet):
    return [p for p in files_of(sheet) if RULES.search(p)]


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


def governing(text):
    """A document without its front matter and its last section, Links: these lead to other documents and govern no work, so a
    change of them does not send finished work back."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S)
    links = section(text, "Links")
    return text[:-len(links)] if links and text.endswith(links) else text


def rules_of(sheet):
    """{reference: passage} of every rule a criterion accounts for: 2 is passage 2 of the extract, "rules-x:3" passage 3 of that file."""
    found = dict(enumerate(passages_of(sheet), 1))
    for path in rule_files(sheet):
        found.update((f"{RULES.search(path)[1]}:{n}", p) for n, p in enumerate(passages_of({"extract": path}), 1))
    return found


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
        wrong += [f"task {t['task']} does not state its {key}" for key in ("title", "output", "scope", "writes") if not t.get(key)]
        if t.get("model") not in ("sonnet", "opus"):
            wrong.append(f"task {t['task']}: model is sonnet or opus")
        if t.get("effort") not in ("low", "medium", "high"):
            wrong.append(f"task {t['task']}: effort is low, medium or high")
        most = SIZE * (TICKET if data.get("ticket") else 1)
        if type(t.get("size")) is not int or t["size"] < 1:
            wrong.append(f"task {t['task']} does not state its size in characters: what it must read, and three times what it writes")
        elif t["size"] > most:
            wrong.append(f"task {t['task']} has a size of {t['size']:,} characters, more than {most:,}: divide it")
        if type(t.get("minutes")) is not int or t["minutes"] < 1:
            wrong.append(f"task {t['task']} does not state its time limit in minutes")
        if not isinstance(t.get("needs"), list) or not all(type(n) is int and 0 < n < t["task"] for n in t["needs"]):
            wrong.append(f"task {t['task']}: needs is a list of earlier tasks, or [] for none")
    return wrong


def check_criteria(data, rules):
    """What is wrong with the criteria of a job sheet, beside the rules of its files."""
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
            if type(source) is int or REFERENCE.fullmatch(str(source)):
                met.add(source)
                if source not in rules:
                    wrong.append(f"criterion {number}: the files of the task have no passage {source}")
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
    return wrong + [f"passage {n} of the {'extract' if type(n) is int else 'files of rules'} has no criterion: {p['name']}"
                    for n, p in rules.items() if n not in met]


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
    ends = {"map": "map.yaml", "extract": f"task-{int(sheet['task']):02d}-extract.md"}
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
    if not outputs(sheet):
        wrong.append("no item names an output")
    for number, item in enumerate(sheet["items"], 1):
        if not item.get("do"):
            wrong.append(f"item {number} does not say what is done")
    wrong += [f"no such document: {p}" for p in sheet["full"] + sheet["pointers"] if not os.path.exists(p)]
    wrong += [f"a document reaches the subagent as passages of the extract, not under pointers: {p}" for p in sheet["pointers"] if CLOSED.match(p)]
    stem, one_file, broken = sheet["extract"][:-len("extract.md")], load("extract").ONE_FILE, False
    wrong += [f"a file of rules that no item names: {p}" for p in sorted(glob.glob(glob.escape(stem) + "rules-*-extract.md")) if p not in files_of(sheet)]
    for path in [sheet["extract"]] + files_of(sheet):
        if not os.path.isfile(path) or not path.endswith("-extract.md"):
            wrong.append(f"a file under 'files' is one that the Librarian made: {path}")
            broken = True
            continue
        if path != sheet["extract"]:
            done = subprocess.run([sys.executable, os.path.join(HERE, "extract.py"), "check", path], capture_output=True, text=True, timeout=300)
            if done.returncode:
                wrong.append(f"the file {os.path.basename(path)}: {(done.stdout + done.stderr).strip()[:300]}")
                broken = True
        if len(text_of(path)) > one_file:
            wrong.append(f"the file {os.path.basename(path)} holds {len(text_of(path)):,} characters, more than {one_file:,}: divide it by subject")
    if broken:
        return wrong
    wrong += check_criteria(sheet, rules_of(sheet))
    size = sum(len(text_of(p)) for p in dict.fromkeys([sheet["path"], sheet["extract"]] + files_of(sheet) + sheet["full"]) if os.path.isfile(p))
    most = MOST * (TICKET if sheet.get("ticket") else 1)
    if size > most:
        wrong.append(f"the task must open {size:,} characters, more than {most:,}: cut it into smaller tasks, or name sections")
    try:
        listing = load("reading-list").ReadingList(words[0], sheet["project"], sheet["run"], words[4::2]).build()
    except SystemExit as problem:
        raise CannotRun(str(problem))
    named = set(sheet["full"]) | set(sheet["pointers"]) | set(outputs(sheet))
    told = "\n".join(text_of(p) for p in [sheet["extract"]] + files_of(sheet))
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
    """The extract and the documents under full reached the agent before the work, the files of an item before that item's
    output, and each again after a clearing of its memory."""
    wrong, own, passages = [], set(outputs(sheet)), passages_of(sheet)
    extract = load("extract")
    title = lambda n: f"passage {n} of the extract, {passages[n - 1]['name']}"
    work = [(f"item {number}", item["outputs"], [(f"the file {os.path.basename(p)}", text_of(p)) for p in item.get("files") or []])
            for number, item in enumerate(sheet["items"], 1) if item["outputs"]]
    work.append(("the task", outputs(sheet), [(title(n), p["text"]) for n, p in enumerate(passages, 1)]
                 + [(d, governing(text_of(d))) for d in sheet["full"] if d not in own]))
    quoted = [(title(n), p) for n, p in enumerate(passages, 1)]
    for path in files_of(sheet):
        quoted += [(f"passage {n} of {os.path.basename(path)}, {p['name']}", p) for n, p in enumerate(passages_of({"extract": path}), 1)]
    for label, p in quoted:                                  # a source that was changed while the work was under way
        source = extract.disk(p["name"].partition(" > ")[0])
        if source not in own and (not os.path.isfile(source) or p["text"] not in text_of(source)):
            wrong.append(f"the source has changed since the extract was made: {label}. The Librarian makes it again")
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
    rules = rules_of(sheet)
    looks.append(COVERAGE)
    for check in (dict(c) for c in sheet["criteria"]):
        check["rule"] = "; ".join(rules[s]["name"] if s in rules else str(s) for s in check["sources"])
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
    same = lambda text: re.sub(r"^LOOK ", "", re.sub(r"\s+", " ", str(text)).strip())     # with or without the word LOOK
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


def qcs_of(session, sheet_path):
    """The QCs of a session, called by it or its Orchestrator, that have handed in a verdict on this job sheet."""
    root, found = session.split("/")[0], []
    if not re.fullmatch(r"[\w-]+", root):
        return found
    handed, agents = re.compile(rf"pdlf-task\.py\s+pass\s+\S*{re.escape(os.path.basename(sheet_path))}(?=\s|$)"), {}
    for meta in glob.glob(f"{RECORDS}/*/{root}/subagents/**/agent-*.meta.json", recursive=True):
        agents[os.path.basename(meta)[len("agent-"):-len(".meta.json")]] = (read_yaml(meta, "the record of an agent"), meta[:-len(".meta.json")])
    for key, (about, record) in agents.items():
        parent = about.get("parentAgentId")
        if about.get("agentType") != "qc" or parent and agents.get(parent, ({},))[0].get("agentType") != "orchestrator":
            continue
        one = f"{root}/{key}"
        if os.path.isfile(record + ".jsonl") and any(n == "Bash" and handed.search(str(g.get("command", ""))) for n, g, _t in Record(one).uses):
            found.append(one)
    return found


def unseen(text, seen):
    """The numbers of the lines of a text that did not reach an agent. A line too short to tell apart is left out."""
    return [n for n, line in enumerate(text.split("\n"), 1) if len(line.strip()) >= 10 and line.strip()[:LONGEST] not in seen]


def ranges(numbers):
    """1, 2, 3, 7 as "1-3, 7"."""
    found = []
    for n in numbers:
        if found and n == found[-1][1] + 1:
            found[-1][1] = n
        else:
            found.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in found)


def inspection(sheet, record):
    """What the QC reads whole on a first inspection: the outputs, the job sheet, the extract and the files of rules."""
    return finished(sheet, record) + [sheet["path"], sheet["extract"]] + rule_files(sheet)


def new_lines(sheet, session, since):
    """After a first verdict: the lines that no earlier QC of the task was shown, which are the corrections. None before it."""
    earlier = qcs_of(session, sheet["path"])
    if not earlier:
        return None
    seen = "\n".join(Record(one).seen() for one in earlier)
    return [(path, ranges(lines)) for path in inspection(sheet, Record(session, since)) for lines in [unseen(text_of(path), seen)] if lines]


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
        looks, fresh = [], None
        if args.command == "sheet":
            wrong = check_sheet(read_sheet(args.sheet))
        else:
            sheet = read_sheet(args.sheet)
            wrong, looks = check_task(sheet, args.session, args.since)
            fresh = new_lines(sheet, args.session, args.since)
    except Exception as problem:
        print(f"check-task: COULD NOT RUN, so nothing is passed: {problem}")
        sys.exit(2)
    for look in [] if wrong else looks:                       # questions for the QC, once nothing else is wrong
        print("LOOK     " + look)
    for path, lines in fresh or []:
        print(f"NEW      {path}: lines {lines}")
    if fresh == []:
        print("NEW      no line: nothing has changed since the last verdict")
    for reason in wrong:
        print("REFUSED  " + reason)
    print("PASSED" if not wrong else f"{len(wrong)} reason(s) to refuse")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
