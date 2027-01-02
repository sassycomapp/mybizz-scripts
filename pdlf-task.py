#!/usr/bin/env python3
"""The lock of a PDLF step. Claude does the step; only the QC closes it.

  python3 /mnt/c/mybizz/scripts/pdlf-task.py start PROJECT RUN STEP [TICKET] [FILE ...]    the session begins the step
  python3 /mnt/c/mybizz/scripts/pdlf-task.py finish PROJECT RUN STEP [TICKET]              the session says the step is ready for the QC
  python3 /mnt/c/mybizz/scripts/pdlf-task.py inspect PROJECT RUN STEP [TICKET]             the QC sees what it looks at
  python3 /mnt/c/mybizz/scripts/pdlf-task.py verdict PROJECT RUN STEP [TICKET] VERDICT     the QC records its verdict. Without a fault the step is locked
  python3 /mnt/c/mybizz/scripts/pdlf-task.py show PROJECT RUN [STEP]                       where the steps stand
  python3 /mnt/c/mybizz/scripts/pdlf-task.py progress PROJECT                              writes the project's step progress log

FILE is a document of the project, outside the step's output folder, that the step makes or changes. The session may open it from
then on, and start may be given again with more files. A file that the session writes with a file tool is added by itself.
Step 35 runs once for each ticket, and the ticket is named behind the step. A whole group of tickets may run as one piece of work:
it is named {n}-group, where n is the number of the group in the run's ticket-list.md.
The QC looks twice at most: at the whole work, then at the corrections. After that the step waits for David.

Every command that records something also writes the step progress log, {project}-project-library/step-progress-log.md, for David
to read. It is a view of the ledger; nothing reads it back. The form of the verdict stands at the top of check-task.py.

Who runs a command is read from Claude Code's own record, never from what the caller says. The program signs in to the
ledger as pdlf_checker; the ledger refuses what is not allowed, whatever this program does.
Exit code 0: done. 1: refused. 2: it could not run, and nothing was recorded as passed."""
import datetime, glob, hashlib, importlib.util, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PSQL = r"C:\Program Files\PostgreSQL\15\bin\psql.exe"
DEV = os.environ.get("MB_DEV") or "/mnt/c/dev" if os.environ.get("MB_LEDGER_TEST") else "/mnt/c/dev"
GATE_STEPS = ("16", "21", "26", "34", "44", "46")   # their receipt is written after David's approval
LOOKS = 2                                     # how often the QC looks at one piece of work


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


ct = load("check-task")


class Refused(Exception):
    pass


def sql(text):
    """Runs SQL as pdlf_checker and returns the rows. MB_LEDGER_TEST names a psql command for a test database."""
    test = os.environ.get("MB_LEDGER_TEST")
    command = json.loads(test) if test else ["powershell.exe", "-NoProfile", "-Command",
        f"$input | & '{PSQL}' -h 127.0.0.1 -p 5433 -U pdlf_checker -d pdlf -w -At -v ON_ERROR_STOP=1 -f -; exit $LASTEXITCODE"]
    try:
        run = subprocess.run(command, input=text + "\n", capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise ct.CannotRun(f"the ledger could not be reached: {problem}")
    if run.returncode:
        lock = re.search(r"LOCK: .*", run.stdout + run.stderr)
        if lock:
            raise Refused(lock[0].strip())
        raise ct.CannotRun("the ledger refused the command: " + (run.stderr or run.stdout).strip()[-300:])
    return [line.split("|") for line in run.stdout.replace("\r", "").split("\n") if line and not re.match(r"^(INSERT|UPDATE|BEGIN|COMMIT)\b", line)]


def q(value):
    return "'" + str(value).replace("'", "''") + "'"


# ---------------------------------------------------------------- the piece of work

class Work:
    """One step of a run. Step 35 runs once for each ticket."""
    def __init__(self, project, run, step, ticket=""):
        if not all(re.fullmatch(r"[A-Za-z0-9-]+", w) for w in (project, run, step)) or not re.fullmatch(r"[A-Za-z0-9-]*", ticket):
            raise Refused("a project, a run, a step and a ticket are written with letters, digits and hyphens only")
        step = step.upper().zfill(2)
        if (step in ct.TICKET_STEPS) != bool(ticket):
            raise Refused("a ticket is named with Step 35, and with no other step")
        self.asked = [project, run, step] + ([ticket] if ticket else [])
        self.project, self.run, self.ticket, self.step = project, run, ticket, step
        self.library = f"{DEV}/dev-{project}/{project}-project-library"
        self.folder = ct.folder_of(self.step)[0]
        self.home = f"{self.library}/pdlf-outputs/{self.folder}"
        self.librarian = f"{self.home}/librarian" + (f"/{ticket}" if ticket else "")
        self.name = f"{project}-{self.folder}-{run}" + (f"-{ticket}" if ticket else "")
        self.list, self.looks = f"{self.home}/qc/{self.name}-work.txt", f"{self.home}/qc/{self.name}-looks.txt"
        self.place = f"project_slug = {q(project)} AND run = {q(run)} AND step_number = {q(self.step)} AND ticket = {q(ticket)}"
        self.where = self.place + " AND status <> 'superseded'"
        self.title = f"Step {self.step}" + (f", ticket {ticket}" if ticket else "")

    def row(self):
        found = sql("SELECT task_no, status, coalesce(session, ''), coalesce(to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"'), ''), "
                    f"evidence_at IS NOT NULL, coalesce(evidence_hash, ''), released_at IS NOT NULL FROM tasks WHERE {self.where} ORDER BY task_no DESC LIMIT 1;")
        if found:                                      # an earlier round of the same work stays as it was closed
            self.where = f"{self.place} AND status <> 'superseded' AND task_no = {found[0][0]}"
        return dict(zip(("no", "status", "session", "since", "ready", "hash", "released"), found[0])) if found else None

    def live(self):
        row = self.row()
        if not row or row["status"] != "in_progress":
            raise Refused(f"{self.title} is " + ("closed" if row and row["status"] == "complete" else "not started"))
        return row

    def named(self):
        return [line for line in ct.text_of(self.list).split("\n") if line] if os.path.isfile(self.list) else []

    def belongs(self, path):
        """A file outside the step's output folder that can be work of the step: of this project, and no record of the run."""
        own = f"{DEV}/dev-{self.project}/"
        return path.startswith(own) and "/../" not in path and not path.startswith(f"{own}{self.project}-app2/") \
            and not re.search(r"-project-library/(pdlf-outputs|planned-work|sessions|temp|step-progress-log\.md)(/|$)|/\.", path)

    def add(self, files):
        have = [f for f in self.named() if os.path.exists(f)]        # a file that was removed again is no part of the work
        new = [f for f in dict.fromkeys(files) if f not in have]
        os.makedirs(os.path.dirname(self.list), exist_ok=True)
        with open(self.list, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(p + "\n" for p in have + new))

    def files(self):
        """The whole work: what stands in the step's output folder, and the files named or written outside it."""
        found = []
        for place, inner, names in os.walk(self.home):
            inner[:] = [d for d in inner if not re.match(r"librarian$|qc$|tasks$|round-|\.", d)]
            found += [os.path.join(place, n) for n in names if not n.startswith(".") and (n.startswith(self.name + "-") or place != self.home)]
        return sorted(set(found)) + [p for p in self.named() if p not in found]


# ---------------------------------------------------------------- who runs the command

def caller(command, work):
    """(who runs this command, its kind, since when) from the record. Who is 'session' or 'session/agent'."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not re.fullmatch(r"[\w-]+", session):
        raise ct.CannotRun("this command runs only inside a Claude Code session")
    wanted, now = re.compile(rf"pdlf-task\.py\s+{command}\s+{re.escape(work.project)}\s+{re.escape(work.run)}\s"), datetime.datetime.now(datetime.timezone.utc)
    for _attempt in range(10):
        hits = []
        for record in glob.glob(f"{ct.RECORDS}/*/{session}.jsonl") + glob.glob(f"{ct.RECORDS}/*/{session}/subagents/**/agent-*.jsonl", recursive=True):
            if time.time() - os.path.getmtime(record) > 900:
                continue
            with open(record, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "pdlf-task.py" not in line:
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    content = (entry.get("message") or {}).get("content")
                    for block in content if isinstance(content, list) else ():
                        if block.get("type") == "tool_use" and wanted.search(str((block.get("input") or {}).get("command", ""))):
                            hits.append((entry.get("timestamp", ""), record))
        if hits:
            moment, record = max(hits)
            if (now - datetime.datetime.fromisoformat(moment.replace("Z", "+00:00"))).total_seconds() < 600:
                break
        time.sleep(1)
    else:
        raise ct.CannotRun("the session's record does not show who runs this command")
    if "/subagents/" not in record:
        return session, "session", moment
    with open(record[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
        about = json.load(f)
    kind = str(about.get("agentType") or "unknown")
    return f"{session}/{os.path.basename(record)[len('agent-'):-len('.jsonl')]}", "agent of an agent" if about.get("parentAgentId") else kind, moment


def session_only(command, work):
    who, kind, moment = caller(command, work)
    if kind != "session":
        raise Refused(f"the session that does the step runs this itself; the caller is {kind}")
    return who, moment


def qc_only(command, work, row):
    """A QC started by the session that did the work. It is never that session itself, nor an agent of another agent."""
    who, kind, _moment = caller(command, work)
    if kind != "qc" or who.split("/")[0] != row["session"]:
        raise Refused(f"only a QC started by the session that did the step runs this; the caller is {kind}")
    return who


# ---------------------------------------------------------------- the commands

def do_start(work, files):
    who, moment = session_only("start", work)
    files = [os.path.normpath(ct.disk(f)) for f in files]
    foreign = [f for f in files if not work.belongs(f)]
    if foreign:
        raise Refused("only a document or code of this project, outside the step's output folder, is named here:\n   " + "\n   ".join(foreign))
    if not os.path.isdir(work.library):
        raise Refused(f"there is no such project library: {work.library}")
    row = work.row()
    if row and row["status"] == "complete":            # closed by the QC, and David said no at the gate or the review: a new round
        if sql(f"SELECT status FROM steps WHERE {work.place};") != [["in_progress"]]:
            raise Refused(f"{work.title} is closed. A step is opened again through its row in the ledger")
        row = None
    if row and row["status"] == "in_progress" and row["session"] == who:
        work.add(files)
        print(f"UNDER WAY: {work.title}, in this session; {len(work.named())} file(s) outside the step's folder")
        return
    if row and row["session"]:                        # an earlier session began it: what that session wrote stays part of the work
        try:
            files = [f for f in ct.Record(row["session"], row["since"]).written() if work.belongs(f)] + files
        except ct.CannotRun:
            pass                                      # its record is gone; its list of files is still there
    work.add(files)
    made = ""
    if not row:
        number = int(sql(f"SELECT coalesce(max(task_no), 0) + 1 FROM tasks WHERE {work.place};")[0][0])
        made = (f"INSERT INTO tasks (project_slug, run, step_number, ticket, task_no, title) VALUES ({q(work.project)}, {q(work.run)}, "
                f"{q(work.step)}, {q(work.ticket)}, {number}, {q(work.ticket or name_of(work.step) or work.title)});")
        work.where = f"{work.place} AND task_no = {number}"
    sql(f"BEGIN; {made} UPDATE tasks SET sheet = {q(work.list)}, sheet_hash = {q(moment)} WHERE {work.where}; "
        f"UPDATE tasks SET status = 'in_progress', session = {q(who)}, started_at = {q(moment)}, evidence_at = NULL, qc_at = NULL WHERE {work.where}; COMMIT;")
    print(f"STARTED: {work.title}, in session {who}. The Librarian's folder: {work.librarian}")


def evidence(work, row):
    """What is missing before the QC looks, or before the lock."""
    record = ct.Record(row["session"], row["since"])
    work.add([f for f in record.written() if work.belongs(f) and os.path.exists(f)])
    files = work.files()
    wrong = ct.check_work(files) + ct.check_claims(work.project, files, record.seen())
    receipt = f"{work.home}/{work.name}-receipt.md"
    if work.step not in GATE_STEPS and receipt not in files:
        wrong.append(f"the step has no receipt: {receipt}")
    extract = ct.load("extract")
    for path in record.opened():
        if re.search(r"/librarian/(?:[^/]+/)?[^/]+-extract\.md$", path) and os.path.isfile(path):
            try:
                changed = [p["name"] for p in extract.read(path)[1] if not extract.standing(p)[0] and extract.disk(p["name"].partition(" > ")[0]) not in files]
            except (extract.Refused, SystemExit):
                changed = ["the file itself was changed"]
            wrong += [f"the source has changed since the Librarian copied it, so the Librarian makes this file again: {path}: {name}" for name in changed]
    held = f"{work.library}/planned-work"
    planned = "\n".join(ct.text_of(p) for p in glob.glob(held + "/*.md") if not p.endswith("/devlog.md"))
    for finding, label in sql("SELECT t.finding_id, t.triage_label FROM triage_findings t JOIN steps s ON s.id = t.step_id WHERE "
                              f"s.project_slug = {q(work.project)} AND s.run = {q(work.run)} AND s.ticket = {q(work.ticket)} "
                              f"AND s.step_number = {q(work.step)} AND t.resolved_at IS NULL AND t.triage_label NOT IN ('wontfix', 'clear');"):
        if label != "ready-for-human" or finding not in planned:
            wrong.append(f"a finding is open: {finding}")
    return wrong, files


def ready(work, row):
    wrong, files = evidence(work, row)
    if wrong:
        sql(f"UPDATE tasks SET evidence_at = NULL WHERE {work.where} AND status = 'in_progress';")
        raise Refused(f"{len(wrong)} reason(s):\n   " + "\n   ".join(wrong))
    sql(f"UPDATE tasks SET evidence_at = now(), evidence_hash = {q(ct.fingerprint(files))} WHERE {work.where} AND status = 'in_progress';")
    return files


def do_finish(work):
    row = work.live()
    who, _moment = session_only("finish", work)
    if who != row["session"]:
        raise Refused("another session began this step; begin with start, and the step goes on in this one")
    if row["released"] == "t":
        sql(f"UPDATE tasks SET status = 'complete' WHERE {work.where} AND status = 'in_progress';")
        print(f"CLOSED: {work.title}, released by David")
        return
    if len(earlier(work, row)) >= LOOKS:
        raise Refused(TWICE)
    files = ready(work, row)
    print(f"READY: {work.title}, {len(files)} file(s). Now start the QC with the message: INSPECTION {' '.join(work.asked)}")


TWICE = ("the QC has looked twice and faults are left. The step stops here: tell David in plain words what is still wrong and what you advise. "
         "After his answer the step goes on in a new session")


def earlier(work, row):
    """[(who, verdict)] of the looks that found faults, since the step was started in this session."""
    lines = ct.text_of(work.looks).split("\n") if os.path.isfile(work.looks) else []
    return [tuple(line.split("\t")[1:3]) for line in lines if line.startswith(row["since"] + "\t")]


def left_to_read(work, files, who, looks):
    """[(file, lines)] that no QC of this work was shown yet."""
    seen = "\n".join(ct.Record(one).seen() for one in dict.fromkeys([who] + [w for w, _v in looks]))
    return [(path, ct.ranges(lines)) for path in ct.to_read(files) for lines in [ct.unseen(ct.text_of(path), seen)] if lines]


def inspected(command, work):
    row = work.live()
    who, looks, files = qc_only(command, work, row), earlier(work, row), work.files()
    if len(looks) >= LOOKS:
        raise Refused(TWICE)
    if row["ready"] != "t" or row["hash"] != ct.fingerprint(files):
        raise Refused("CHANGED: the work is not as it was when the session said it was finished. The session runs finish again")
    return row, who, looks, files


def do_inspect(work):
    row, who, looks, files = inspected("inspect", work)
    print(f"{work.title}, look {len(looks) + 1} of {LOOKS}")
    print(f"WRITE    {work.home}/qc/{work.name}-verdict-{len(looks) + 1}.yaml")
    print(f"LIBRARY  {work.librarian}")
    if looks:
        for n, fault in enumerate(ct.faults_of(verdict_of(looks[-1][1])), 1):
            print(f"FAULT    {n}. {fault.get('place')}: {fault.get('correction')} [{fault.get('rule') or fault.get('test')}]")
    else:
        for step, test in ct.tests_of([work.step]):
            print(f"TEST     {test}   ({ct.folder_of(step)[1]})")
    for path, lines in left_to_read(work, files, who, looks):
        print(f"READ     {path}: " + (f"lines {lines}" if looks else f"{len(ct.text_of(path)):,} characters"))


def verdict_of(path):
    import yaml
    try:
        data = yaml.safe_load(ct.text_of(path))
    except yaml.YAMLError as problem:
        raise Refused(f"the verdict is not valid YAML: {problem}")
    if not isinstance(data, dict):
        raise Refused("the verdict is empty")
    return data


def do_verdict(work, path):
    row, who, looks, files = inspected("verdict", work)
    path = os.path.normpath(ct.disk(path))
    if path != f"{work.home}/qc/{work.name}-verdict-{len(looks) + 1}.yaml":
        raise Refused(f"the verdict of this look is {work.home}/qc/{work.name}-verdict-{len(looks) + 1}.yaml")
    verdict = verdict_of(path)
    before = ct.faults_of(verdict_of(looks[-1][1])) if looks else []
    wrong = ct.check_verdict(verdict, ct.tests_of([work.step]), before)
    wrong += [f"not read by the QC: {p}: lines {lines}" for p, lines in left_to_read(work, files, who, looks)]
    if wrong:
        raise Refused("the verdict is not complete:\n   " + "\n   ".join(wrong))
    faults = ct.faults_of(verdict)
    if faults:
        with open(work.looks, "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{row['since']}\t{who}\t{path}\n")
        sql(f"UPDATE tasks SET evidence_at = NULL, qc_at = NULL WHERE {work.where} AND status = 'in_progress';")
        print(f"RECORDED: {len(faults)} fault(s). {work.title} stays open." + (" " + TWICE[0].upper() + TWICE[1:] + "." if len(looks) + 1 >= LOOKS else ""))
        return
    files = ready(work, row)
    sql(f"BEGIN; UPDATE tasks SET qc_at = now(), qc_by = {q(who)}, qc_hash = {q(ct.fingerprint(files))} WHERE {work.where} AND status = 'in_progress'; "
        f"UPDATE tasks SET status = 'complete' WHERE {work.where} AND status = 'in_progress'; COMMIT;")
    print(f"LOCKED: {work.title}, by the QC {who}")


def do_show(project, run, number=None):
    if not all(re.fullmatch(r"[A-Za-z0-9-]+", w) for w in (project, run, number or "0")):
        raise Refused("a project, a run and a step are written with letters, digits and hyphens only")
    for number_, ticket, title, status, ready_, released, session, since in sql(
            "SELECT step_number, ticket, title, status, evidence_at IS NOT NULL, coalesce(release_reason, ''), coalesce(session, ''), "
            "coalesce(to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'), '') "
            f"FROM tasks WHERE project_slug = {q(project)} AND run = {q(run)} AND status <> 'superseded'"
            + (f" AND step_number = {q(number.upper().zfill(2))}" if number else "") + " ORDER BY step_number, ticket, task_no;"):
        print(" | ".join(c for c in (title, standing(status, ready_), released and f"released: {released}", session and f"session {session} since {since} UTC") if c))


def name_of(step):
    steps = "/mnt/c/pdlf/pdlf-library/pdlf-explainer-docs/pdlf-step-list.md"
    named = re.search(rf"(?m)^\| {re.escape(step.lstrip('0'))} \| ([^|]+) \|", ct.text_of(steps)) if os.path.isfile(steps) else None
    return named[1].strip() if named else ""


def standing(status, ready_):
    """Where a piece of work stands, in David's words."""
    return "✅ Done" if status == "complete" else "⬜ To do" if status == "pending" else "🔄 Finished, being checked" if ready_ == "t" else "🔄 Being done"


def group_members(library, run, name):
    """[(number, name)] of the tickets of the group '{n}-group', from the run's ticket-list.md. Empty for a single ticket."""
    listing, group = f"{library}/pdlf-tickets/{run}/ticket-list.md", re.fullmatch(r"(\d+)-group", name)
    if not group or not os.path.isfile(listing):
        return []
    table = re.search(r"(?ms)^## Groups\n(.*?)(?=^## |\Z)", ct.text_of(listing))
    row = re.search(rf"(?m)^\| *{group[1]}\b[^|]*\| *(\d+)(?: to (\d+))? *\|", table[1]) if table else None
    if not row:
        return []
    files = [os.path.basename(p)[:-3].split("-", 1) for p in glob.glob(f"{library}/pdlf-tickets/{run}/[0-9]*-f-*.md")]
    return sorted((n, ticket) for n, ticket in files if n.isdigit() and int(row[1]) <= int(n) <= int(row[2] or row[1]))


def do_progress(project):
    """Writes the step the project last moved in. Returns the file, or nothing where there is none to write."""
    library = f"{DEV}/dev-{project}/{project}-project-library"
    if not re.fullmatch(r"[a-z0-9-]+", project) or (os.environ.get("MB_LEDGER_TEST") and not os.environ.get("MB_DEV")):
        return None                                                     # a test never writes in a real project
    latest = sql(f"SELECT run, step_number FROM tasks WHERE project_slug = {q(project)} AND status <> 'superseded' "
                 "ORDER BY greatest(created_at, started_at, completed_at) DESC, id DESC LIMIT 1;")
    if not latest or not os.path.isdir(library):
        return None
    run, number = latest[0]
    found = sql("SELECT ticket, title, status, evidence_at IS NOT NULL, coalesce(to_char(completed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'), '') FROM tasks "
                f"WHERE project_slug = {q(project)} AND run = {q(run)} AND step_number = {q(number)} AND status <> 'superseded' ORDER BY ticket, task_no;")
    day = lambda moment: f"{moment.day} {moment:%B %Y, %H:%M}"
    lines, tickets = [], number in ct.TICKET_STEPS
    for ticket, title, status, ready_, ended in found:
        when = day(datetime.datetime.fromisoformat(ended).astimezone()) if ended and status == "complete" else ""
        members = group_members(library, run, ticket) if tickets else []
        lines = [line for line in lines if line[0] not in {n for n, _name in members}]      # a later round of a group replaces the earlier
        lines += [(n, name, standing(status, ready_), when) for n, name in members] or [(ticket or number, title, standing(status, ready_), when)]
    if tickets:                                                         # the tickets that are not begun yet
        have = {int(re.match(r"\d+", t)[0]) for t, *_rest in lines if re.match(r"\d+", t)}
        for path in glob.glob(f"{library}/pdlf-tickets/{run}/[0-9]*-f-*.md"):
            n, name = os.path.basename(path)[:-3].split("-", 1)
            if n.isdigit() and int(n) not in have:
                lines.append((n, name, "⬜ To do", ""))
        lines.sort(key=lambda line: int(re.match(r"\d*", line[0])[0] or 0))
    done = sum("Done" in line[2] for line in lines)
    body = [f"# Step {number}" + (f": {name_of(number)}" if name_of(number) else ""), ""]
    if tickets:
        body += [f"**Where we are:** {done} of {len(lines)} tickets done.  ",
                 "**Progress:** " + "🟩" * round(10 * done / len(lines)) + "⬜" * (10 - round(10 * done / len(lines))) + "  "]
    body += [f"**Updated:** {day(datetime.datetime.now())}", "", f"| {'Ticket' if tickets else 'Step'} | Name | Status | Finished |", "|---|---|---|---|"]
    body += [f"| {n} | {title.replace('|', '/')} | {status} | {when} |" for n, title, status, when in lines]
    body += ["", "This list shows only the step under way, and it is made anew when the next step begins. "
             "It is made from the PDLF ledger each time the step moves, so it is never edited by hand. "
             "Every step of the project is in `planned-work\\devlog.md`."]
    body += ["", "## Links", "", "- **Topics:** PDLF"]
    path = f"{library}/step-progress-log.md"
    old = ct.text_of(path) if os.path.isfile(path) else ""
    front = re.match(r"(?s)\A---\n.*?\n---\n", old)
    today = datetime.date.today().isoformat()
    head = re.sub(r"(?m)^updated:.*$", f'updated: "{today}"', front[0]) if front else f'---\ntitle: "step-progress-log"\nupdated: "{today}"\n---\n'
    with open(path + ".new", "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "\n".join(body) + "\n")
    os.replace(path + ".new", path)
    return path


def refresh(project):
    """The log is a view: whatever goes wrong with it never changes the result of a command."""
    try:
        do_progress(project)
    except Exception as problem:
        print(f"the step progress log was not written: {problem}")


def work_of(given):
    """(the piece of work, what follows it on the command line)."""
    if len(given) < 3:
        raise Refused("name the project, the run and the step")
    ticket = given[3] if len(given) > 3 and re.fullmatch(r"\d[A-Za-z0-9-]*", given[3]) else ""
    return Work(*given[:3], ticket), given[4 if ticket else 3:]


def main():
    given = sys.argv[1:]
    commands = {"start": None, "finish": 0, "inspect": 0, "verdict": 1}
    try:
        if given and given[0] == "show" and len(given) in (3, 4):
            do_show(*given[1:])
        elif given and given[0] == "progress" and len(given) == 2:
            print(do_progress(given[1]) or "no step was started, so there is no step progress log to write")
        elif given and given[0] in commands:
            work, rest = work_of(given[1:])
            if commands[given[0]] is not None and len(rest) != commands[given[0]]:
                raise Refused(f"{given[0]} takes PROJECT RUN STEP [TICKET]" + (" VERDICT" if given[0] == "verdict" else ""))
            try:
                {"start": lambda: do_start(work, rest), "finish": lambda: do_finish(work), "inspect": lambda: do_inspect(work),
                 "verdict": lambda: do_verdict(work, rest[0])}[given[0]]()
            finally:
                refresh(work.project)
        else:
            print(__doc__)
            sys.exit(2)
    except Refused as reason:
        print(f"REFUSED: {reason}")
        sys.exit(1)
    except Exception as problem:
        print(f"COULD NOT RUN, so nothing is passed: {problem}")
        sys.exit(2)


if __name__ == "__main__":
    main()
