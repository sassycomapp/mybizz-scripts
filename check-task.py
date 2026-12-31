#!/usr/bin/env python3
"""What pdlf-task.py asks of a step's finished work and of Claude Code's own record. Read-only.

  python3 /mnt/c/mybizz/scripts/check-task.py reached SESSION DOCUMENT ...    how much of a document reached a session or an agent

The verdict, by the QC. It stands in the step's qc folder:
  checks:
    - test: DC-16                 a test of the step's test list, its name copied exactly; or
      rule: PATH > heading        a rule or an approved requirement: the Librarian's file, or the document it quotes
      place: PATH > section       where in the work
      answer: ...                 what the QC saw there
      result: met                 met, fault, or gate for a test that only the gate itself can prove
      correction: ...             for a fault: what must be true after the correction
      results: FILE.xml           may be added: the test results that prove it. Every test in the file passed
On the second look each check that answers a fault of the first look holds  fault: N , its number.
Exit code 0: done. 2: it could not run, which is never a pass."""
import glob, hashlib, importlib.util, json, os, re, sys
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDS = os.environ.get("MB_SESSION_RECORDS") or os.path.expanduser("~/.claude/projects")
FACTORY = os.environ.get("MB_FACTORY") or "/mnt/c/pdlf/app-factory"
TEXTS = (".md", ".py", ".html", ".yaml", ".css")   # a finished file the QC reads whole
MADE = (".md", ".py", ".yaml")                     # the same, in a step's output folder: the rest there is made by programs
LONGEST = 1500                                     # the Read tool cuts a line after 2,000 characters
LATER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|to be (?:decided|confirmed|added|written)|"
                   r"(?:left|deferred|decided) (?:for|to|in) (?:a )?later|in a later (?:step|session|run)", re.I)
TICKET_STEPS = ("35", "35A", "40", "40B", "36", "37", "38", "38A", "39")     # one ticket passes through these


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


# ---------------------------------------------------------------- the step

def folder_of(step):
    """The step's folder name, such as c23, from its test list in the app factory. (name, the test list)."""
    found = glob.glob(f"{FACTORY}/phase-*/[a-g]{step.lower()}-test-spec.md")
    if len(found) != 1:
        raise CannotRun(f"Step {step} has no test list in {FACTORY}")
    return os.path.basename(found[0])[:-len("-test-spec.md")], found[0]


def tests_of(steps):
    """[(step, test)] of the test lists of these steps: the first column of each table whose head is Test."""
    found = []
    for step in steps:
        inside = False
        for line in text_of(folder_of(step)[1]).split("\n"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
            if not cells:
                inside = False
            elif cells[0] == "Test":
                inside = True
            elif inside and not re.fullmatch(r":?-+:?", cells[0]):
                found.append((step, cells[0]))
    return found


# ---------------------------------------------------------------- the session's record

class Record:
    """What a session or an agent was shown and what it used, in order, since a moment."""
    def __init__(self, who, since=""):
        agent = who.split("/")
        shape = f"{RECORDS}/*/{agent[0]}.jsonl" if len(agent) == 1 else f"{RECORDS}/*/{agent[0]}/subagents/**/agent-{agent[1]}.jsonl"
        found = glob.glob(shape, recursive=True) if re.fullmatch(r"[\w-]+(/[\w-]+)?", who) else []
        if len(found) != 1:
            raise CannotRun(f"the record of session {who} was not found")
        self.shown, self.uses = [], []
        with open(found[0], encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                content = (entry.get("message") or {}).get("content")
                if not isinstance(content, list) or (since and entry.get("timestamp", "") < since):
                    continue
                for block in content:
                    if block.get("type") == "tool_result":
                        said = block.get("content")
                        self.shown.append(said if isinstance(said, str) else "\n".join(b.get("text", "") for b in said or [] if isinstance(b, dict)))
                    elif block.get("type") == "tool_use":
                        self.uses.append((block.get("name", ""), block.get("input") or {}))

    def seen(self):
        return "\n".join(self.shown)

    def written(self):
        """The files it wrote with a file tool."""
        return list(dict.fromkeys(disk(str(g.get("file_path") or g.get("notebook_path") or "")) for n, g in self.uses if n in ("Write", "Edit", "MultiEdit", "NotebookEdit")))

    def opened(self):
        return list(dict.fromkeys(disk(str(g.get("file_path") or "")) for n, g in self.uses if n == "Read"))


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


def check_claims(project, files, seen):
    """A receipt that lists a document as read is true: at least a passage of it reached the session."""
    wrong, names = [], None
    for path in files:
        if not path.endswith("-receipt.md"):
            continue
        listed = section(text_of(path), "Canonical files read")
        names = names or (named_documents(project) if listed else None)
        for line in (listed or "").split("\n"):
            for word in re.findall(r"[\w-]+(?:-[\w]+)+|\b[A-Z]{4,}\b|[\w-]+(?=\.md)", line.strip().strip("|").split("|")[0]):
                source = names.get(word.lower())
                if source and source not in files:
                    lines = [l for l in text_of(source).split("\n") if len(l.strip()) >= 40]
                    if lines and not any(l.strip()[:LONGEST] in seen for l in lines):
                        wrong.append(f"the receipt says it was read, and the record does not: {source}")
    return list(dict.fromkeys(wrong))


# ---------------------------------------------------------------- the finished work

def failed_tests(path):
    """What is wrong with a file of test results."""
    try:
        cases = list(ET.parse(path).getroot().iter("testcase"))
    except (OSError, ET.ParseError) as problem:
        raise CannotRun(f"the test results cannot be read: {path}: {problem}")
    return [f"the test did not pass: {c.get('name')} in {path}" for c in cases if any(c.find(tag) is not None for tag in ("failure", "error"))] \
        if cases else [f"no test in the results: {path}"]


def to_read(files):
    """The files of the work that the QC reads whole."""
    return [p for p in files if os.path.isfile(p) and p.endswith(MADE if "/pdlf-outputs/" in p else TEXTS)]


def check_work(files):
    """What a program finds wrong in the finished work."""
    wrong = []
    for path in to_read(files):
        if path.endswith((".md", ".yaml", ".py", ".html")):
            wrong += [f"a note leaves work for later: {path}:{n}: {line.strip()[:120]}"
                      for n, line in enumerate(text_of(path).split("\n"), 1) if LATER.search(line)]
    for path in files:
        if path.endswith("-checks.xml") and os.path.isfile(path):
            wrong += failed_tests(path)
    return wrong


def fingerprint(files):
    """One value for the content of the work, so that a pass holds only for what was looked at."""
    total = hashlib.sha256()
    for path in sorted(files):
        total.update(path.encode())
        if os.path.isfile(path):                       # the front matter is written by the program that saves a document
            with open(path, "rb") as f:
                total.update(hashlib.sha256(re.sub(rb"\A---\r?\n.*?\n---\r?\n", b"", f.read(), count=1, flags=re.S)).digest())
    return total.hexdigest()


def faults_of(verdict):
    return [c for c in verdict.get("checks") or [] if isinstance(c, dict) and c.get("result") == "fault"]


def check_verdict(verdict, tests, earlier=()):
    """What is wrong with the form of a verdict. tests: what the first look answers. earlier: the faults the second look answers."""
    checks = verdict.get("checks")
    if not isinstance(checks, list) or not checks or not all(isinstance(c, dict) for c in checks):
        return ["the verdict holds no list of checks"]
    wrong = []
    for n, c in enumerate(checks, 1):
        if not (c.get("test") or c.get("rule") or c.get("fault")):
            wrong.append(f"check {n} names no test and no rule")
        if c.get("result") not in ("met", "fault", "gate"):
            wrong.append(f"check {n}: result is met, fault or gate")
        if len(str(c.get("answer") or "").strip()) < 10 or len(str(c.get("place") or "").strip()) < 5:
            wrong.append(f"check {n} does not say what was seen, and where")
        if c.get("rule") and not os.path.isfile(disk(str(c["rule"]).partition(" > ")[0].strip())):
            wrong.append(f"check {n}: no such document: {c['rule']}")
        if c.get("result") == "fault" and (len(str(c.get("correction") or "").strip()) < 5 or not (c.get("rule") or c.get("test"))):
            wrong.append(f"check {n} is a fault without its rule or its correction")
        if c.get("result") == "gate" and not c.get("test"):
            wrong.append(f"check {n}: only a test of the test list can wait for the gate")
        if c.get("results") and c.get("result") == "met":
            wrong += [f"check {n}: {reason}" for reason in failed_tests(disk(str(c["results"])))]
    if earlier:
        have = {str(c.get("fault")) for c in checks}
        return wrong + [f"no check answers fault {n} of the first look" for n in range(1, len(earlier) + 1) if str(n) not in have]
    have = [str(c.get("test") or "").strip() for c in checks]
    for name in dict.fromkeys(t for _s, t in tests):
        need, got = sum(t == name for _s, t in tests), have.count(name)
        if got < need:
            wrong.append(f"no check answers the test {name}" if not got else f"the test lists hold {name} {need} times, and {got} have an answer")
    return wrong


def main():
    if len(sys.argv) < 4 or sys.argv[1] != "reached":
        print(__doc__)
        sys.exit(2)
    try:
        seen = Record(sys.argv[2]).seen()
        for path in map(disk, sys.argv[3:]):
            lines = text_of(path).split("\n")
            long = [l for l in lines if len(l.strip()) >= 10]
            print(f"{len(long) - len(unseen(text_of(path), seen))} of {len(long)} lines reached it: {path}")
    except CannotRun as problem:
        print(f"check-task: COULD NOT RUN: {problem}")
        sys.exit(2)


if __name__ == "__main__":
    main()
