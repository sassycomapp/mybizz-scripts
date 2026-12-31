#!/usr/bin/env python3
"""The tasks of a PDLF step: their map, their job sheets, their pass and their close. The one way a task is recorded.

  python3 /mnt/c/mybizz/scripts/pdlf-task.py map MAP          records the step's task map (the Controller)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py sheet SHEET      records a task's job sheet (the Orchestrator)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py start SHEET      starts the task (the subagent that does it)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py check SHEET      the evidence check (the same subagent)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py pass SHEET VERDICT       records the verdict on the finished work (the QC)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py close SHEET      closes the task, after checking everything again (the QC)
  python3 /mnt/c/mybizz/scripts/pdlf-task.py show PROJECT RUN [STEP]  the tasks and where they stand
  python3 /mnt/c/mybizz/scripts/pdlf-task.py progress PROJECT         writes the project's step progress log

Every command that records something also writes the step progress log, {project}-project-library/step-progress-log.md: the
tasks of the step under way, for David to read. It is a view of the ledger; nothing reads it back.

The forms of the map, the job sheet and the verdict stand at the top of check-task.py.

Who runs a command is read from Claude Code's own record, never from what the caller says. The program signs in to the
ledger as pdlf_checker; the ledger refuses what is not allowed, whatever this program does.
Exit code 0: done. 1: refused. 2: it could not run, and nothing was recorded as passed."""
import datetime, glob, importlib.util, json, os, re, subprocess, sys, time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
PSQL = r"C:\Program Files\PostgreSQL\15\bin\psql.exe"
AGENTS = {"controller": "the Controller", "orchestrator": "the Orchestrator", "librarian": "the Librarian", "qc": "the QC"}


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
    return [line.split("|") for line in run.stdout.replace("\r", "").split("\n") if line and not re.match(r"^(INSERT|UPDATE) ", line)]


def q(value):
    return "'" + str(value).replace("'", "''") + "'"


def where(data, task=True):
    text = f"project_slug = {q(data['project'])} AND run = {q(data['run'])} AND step_number = {q(step(data))} AND ticket = {q(data.get('ticket') or '')}"
    return text + (f" AND task_no = {int(data['task'])}" if task else "") + " AND status <> 'superseded'"


step = ct.step_of


def caller(command, path):
    """(who runs this command, which agent, since when) from the record. Who is 'session' or 'session/agent'."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not re.fullmatch(r"[\w-]+", session):
        raise ct.CannotRun("this command runs only inside a Claude Code session")
    wanted, now = re.compile(rf"pdlf-task\.py\s+{command}\s+\S*{re.escape(os.path.basename(path))}"), datetime.datetime.now(datetime.timezone.utc)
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
    who = session if "/subagents/" not in record else f"{session}/{os.path.basename(record)[len('agent-'):-len('.jsonl')]}"
    return who, line_of(who)[0][1], moment


def line_of(who):
    """[(who, which agent)] from this agent up to the session itself, by Claude Code's record of who started whom.
    The session is the agent its workspace's settings name; without one it is 'main'."""
    session, _slash, agent = who.partition("/")
    line = []
    while agent:
        found = glob.glob(f"{ct.RECORDS}/*/{session}/subagents/**/agent-{agent}.meta.json", recursive=True)
        if len(found) != 1 or any(w == f"{session}/{agent}" for w, _k in line):
            raise ct.CannotRun(f"the record does not show who started agent {agent}")
        with open(found[0], encoding="utf-8") as f:
            data = json.load(f)
        line.append((f"{session}/{agent}", data.get("agentType") or "unknown"))
        agent = data.get("parentAgentId")
    kind = "main"
    for record in glob.glob(f"{ct.RECORDS}/*/{session}.jsonl"):
        with open(record, encoding="utf-8", errors="replace") as f:
            for text in f:
                if '"agent-setting"' in text:
                    entry = json.loads(text)
                    if entry.get("type") == "agent-setting":
                        kind = entry.get("agentSetting") or "main"
    return line + [(session, kind)]


def only(agent, command, path):
    """Who runs this command, when it is the agent whose duty it is."""
    who, kind, _moment = caller(command, path)
    if kind != agent:
        raise Refused(f"only {AGENTS[agent]} records this; the caller is {AGENTS.get(kind, kind)}")
    return who


def qc_only(command, path, task):
    """The QC, called by the Controller or the Orchestrator. One that the work itself called cannot judge that work."""
    who = only("qc", command, path)
    callers = line_of(who)[1:]
    if who == task["session"] or any(w == task["session"] or kind not in ("controller", "orchestrator") for w, kind in callers):
        raise Refused("the QC is called by the Orchestrator or the Controller, never by the agent that did the work or by another")
    return who


def row(sheet):
    found = sql(f"SELECT id, status, coalesce(sheet_hash, ''), coalesce(session, ''), coalesce(to_char(started_at AT TIME ZONE 'UTC', "
                f"'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"'), '') FROM tasks WHERE {where(sheet)};")
    if not found:
        raise Refused("this task is not in the step's task map")
    return dict(zip(("id", "status", "hash", "session", "since"), found[0]))


def live(path):
    """The sheet and its row, only when the sheet is the one recorded and the task is under way."""
    sheet = ct.read_sheet(path)
    task = row(sheet)
    if task["hash"] != ct.content(path):
        raise Refused("the job sheet or its files are not the ones that were recorded")
    if task["status"] != "in_progress":
        raise Refused(f"the task is {task['status']}, not under way")
    return sheet, task


def do_map(path):
    only("controller", "map", path)
    data = ct.read_yaml(path, "the map")
    wrong = ct.check_map(data)
    if wrong:
        raise Refused("the map is not complete:\n   " + "\n   ".join(wrong))
    tasks = data["tasks"]
    have = {int(n): (status, "|".join(title)) for n, status, *title in
            sql(f"SELECT task_no, status, title FROM tasks WHERE {where(data, False)};")}
    if set(have) - {t["task"] for t in tasks}:
        raise Refused(f"the map leaves out tasks already recorded: {sorted(set(have) - {t['task'] for t in tasks})}")
    new = [t for t in tasks if t["task"] not in have]
    renamed = [t for t in tasks if t["task"] in have and have[t["task"]][1] != str(t["title"])]
    closed = sorted(t["task"] for t in renamed if have[t["task"]][0] == "complete")
    if closed:
        raise Refused(f"the map changes the title of closed tasks: {closed}")
    if new or renamed:
        sql("BEGIN; " + " ".join([f"INSERT INTO tasks (project_slug, run, step_number, ticket, task_no, title) VALUES ({q(data['project'])}, "
            f"{q(data['run'])}, {q(step(data))}, {q(data.get('ticket') or '')}, {t['task']}, {q(t['title'])});" for t in new]
            + [f"UPDATE tasks SET title = {q(t['title'])} WHERE {where({**data, 'task': t['task']})};" for t in renamed]) + " COMMIT;")
    print(f"RECORDED: the map holds {len(tasks)} task(s), {len(new)} of them new, {len(renamed)} with a new title")


def do_sheet(path):
    only("orchestrator", "sheet", path)
    sheet = ct.read_sheet(path)
    wrong = ct.check_sheet(sheet)
    if wrong:
        raise Refused("the job sheet is not complete:\n   " + "\n   ".join(wrong))
    row(sheet)
    sql(f"UPDATE tasks SET sheet = {q(os.path.abspath(path))}, sheet_hash = {q(ct.content(path))} WHERE {where(sheet)};")
    print(f"RECORDED: the job sheet of Step {step(sheet)}, task {sheet['task']}")


def do_start(path):
    sheet = ct.read_sheet(path)
    task = row(sheet)
    if not task["hash"]:
        raise Refused("the task has no recorded job sheet and cannot start")
    if task["hash"] != ct.content(path):
        raise Refused("the job sheet or its files are not the ones that were recorded")
    who, kind, moment = caller("start", path)          # the record's own clock: what is sent together with the start counts
    if "/" not in who or kind in AGENTS:
        raise Refused(f"a task is started by the subagent that does it; the caller is {AGENTS.get(kind, 'the session itself')}")
    if task["status"] == "in_progress" and task["session"] == who:
        print("the task is already under way in this session")
        return
    sql(f"UPDATE tasks SET status = 'in_progress', session = {q(who)}, started_at = {q(moment)}, evidence_at = NULL, qc_at = NULL "
        f"WHERE {where(sheet)};")
    print(f"STARTED: Step {step(sheet)}, task {sheet['task']}, in session {who}")


def evidence(sheet, task):
    wrong, looks = ct.check_task(sheet, task["session"], task["since"])
    held = f"/mnt/c/dev/dev-{sheet['project']}/{sheet['project']}-project-library/planned-work"
    planned = "\n".join(ct.text_of(p) for p in glob.glob(held + "/*.md") if not p.endswith("/devlog.md"))
    for finding, label in sql("SELECT t.finding_id, t.triage_label FROM triage_findings t JOIN steps s ON s.id = t.step_id WHERE "
                              f"s.project_slug = {q(sheet['project'])} AND s.run = {q(sheet['run'])} AND s.ticket = {q(sheet.get('ticket') or '')} "
                              + ("" if sheet.get("ticket") else f"AND s.step_number = {q(step(sheet))} ")
                              + "AND t.resolved_at IS NULL AND t.triage_label NOT IN ('wontfix', 'clear');"):
        if label != "ready-for-human" or finding not in planned:
            wrong.append(f"a finding is open: {finding}")
    return wrong, looks


def do_check(path):
    sheet, task = live(path)
    wrong, _looks = evidence(sheet, task)
    if wrong:
        sql(f"UPDATE tasks SET evidence_at = NULL WHERE {where(sheet)};")
        raise Refused(f"{len(wrong)} reason(s):\n   " + "\n   ".join(wrong))
    sql(f"UPDATE tasks SET evidence_at = now(), evidence_hash = {q(ct.fingerprint(sheet))} WHERE {where(sheet)};")
    print("PASSED: the evidence check")


def do_pass(path, verdict_path):
    sheet, task = live(path)
    who = qc_only("pass", path, task)
    checked = sql(f"SELECT coalesce(evidence_hash, '') FROM tasks WHERE {where(sheet)} AND evidence_at IS NOT NULL;")
    if not checked or checked[0][0] != ct.fingerprint(sheet):
        raise Refused("the evidence check has not passed on this content; it comes before the pass")
    verdict = ct.read_yaml(verdict_path, "the verdict")
    wrong = ct.check_verdict(verdict, ct.check_work(sheet)[1])
    if verdict.get("findings") or wrong:
        sql(f"UPDATE tasks SET qc_at = NULL WHERE {where(sheet)};")
    if wrong:
        raise Refused("the verdict is not complete:\n   " + "\n   ".join(wrong))
    if verdict["findings"]:
        raise Refused("the verdict holds findings; the work goes back to the agent that did it:\n   "
                      + "\n   ".join(f"{f['place']}: {f['correction']} [{f['rule']}]" for f in verdict["findings"]))
    # What an earlier QC of this task was shown is not read again: the first reads all, a later one what was changed since.
    seen = "\n".join(ct.Record(one).seen() for one in dict.fromkeys([who] + ct.qcs_of(who, path)))
    for text in ct.inspection(sheet, ct.Record(task["session"], task["since"])):
        lines = ct.unseen(ct.text_of(text), seen)
        if lines:
            raise Refused(f"the QC did not open this whole: {text} (lines {ct.ranges(lines)})")
    sql(f"UPDATE tasks SET qc_at = now(), qc_by = {q(who)}, qc_hash = {q(ct.fingerprint(sheet))} WHERE {where(sheet)};")
    print(f"PASSED: the work, by the QC {who}")


def do_close(path):
    sheet, task = live(path)
    qc_only("close", path, task)
    released = sql(f"SELECT 1 FROM tasks WHERE {where(sheet)} AND released_at IS NOT NULL;")
    if not released:
        wrong, _looks = evidence(sheet, task)
        if wrong:
            raise Refused(f"{len(wrong)} reason(s):\n   " + "\n   ".join(wrong))
        sql(f"UPDATE tasks SET evidence_at = now(), evidence_hash = {q(ct.fingerprint(sheet))} WHERE {where(sheet)};")
    sql(f"UPDATE tasks SET status = 'complete' WHERE {where(sheet)};")
    print(f"CLOSED: Step {step(sheet)}, task {sheet['task']}" + (", released by David" if released else ""))


def do_show(project, run, number=None):
    data = {"project": project, "run": run, "step": number or "0"}
    for line in sql("SELECT step_number, ticket, task_no, title, status, CASE WHEN sheet_hash IS NULL THEN 'no job sheet' ELSE 'job sheet' END, "
                    "'evidence ' || (evidence_at IS NOT NULL), 'QC ' || (qc_at IS NOT NULL), coalesce('released: ' || release_reason, ''), "
                    "coalesce('session ' || session || ' since ' || to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"'), '') "
                    f"FROM tasks WHERE project_slug = {q(project)} AND run = {q(run)} AND status <> 'superseded'"
                    + (f" AND step_number = {q(step(data))}" if number else "") + " ORDER BY step_number, ticket, task_no;"):
        print(" | ".join(c for c in line if c))


def standing(status, hashed, evidence, passed):
    """Where a task stands, in David's words."""
    if status == "complete":
        return "✅ Done"
    if status == "pending":
        return "⬜ Next: its job sheet is ready" if hashed == "t" else "⬜ To do"
    if passed == "t":
        return "🔄 Checked, being closed"
    return "🔄 Finished, being checked" if evidence == "t" else "🔄 Being done"


def do_progress(project):
    """Writes the tasks of the step the project last moved in. Returns the file, or nothing where there is none to write."""
    test = os.environ.get("MB_LEDGER_TEST")
    home = os.environ.get("MB_PROGRESS_HOME") if test else None
    if not re.fullmatch(r"[a-z0-9-]+", project) or (test and not home):
        return None                                                     # a test never writes in a real project
    library = home or f"/mnt/c/dev/dev-{project}/{project}-project-library"
    latest = sql(f"SELECT run, step_number FROM tasks WHERE project_slug = {q(project)} AND status <> 'superseded' "
                 "ORDER BY greatest(created_at, started_at, completed_at) DESC, id DESC LIMIT 1;")
    if not latest or not os.path.isdir(library):
        return None
    run, number = latest[0]
    found = sql("SELECT ticket, task_no, status, sheet_hash IS NOT NULL, evidence_at IS NOT NULL, qc_at IS NOT NULL, "
                "coalesce(to_char(completed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'), ''), title FROM tasks "
                f"WHERE project_slug = {q(project)} AND run = {q(run)} AND step_number = {q(number)} AND status <> 'superseded' ORDER BY ticket, task_no;")
    day = lambda moment: f"{moment.day} {moment:%B %Y, %H:%M}"
    lines, tickets = [], number == "39"
    for ticket, task, status, hashed, evidence_, passed, ended, *title in found:
        when = day(datetime.datetime.fromisoformat(ended).astimezone()) if ended and status == "complete" else ""
        lines.append((ticket if tickets else task, "/".join(title), standing(status, hashed, evidence_, passed), when))
    if tickets:                                                         # the tickets that have no task yet
        have = {int(t) for t, *_rest in lines if t.isdigit()}
        for path in glob.glob(f"{library}/pdlf-tickets/{run}/[0-9]*-f-*.md"):
            n, name = os.path.basename(path)[:-3].split("-", 1)
            if n.isdigit() and int(n) not in have:
                lines.append((n, name, "⬜ To do", ""))
        lines.sort(key=lambda line: int(line[0]) if line[0].isdigit() else 0)
    steps = "/mnt/c/pdlf/pdlf-library/pdlf-explainer-docs/pdlf-step-list.md"
    named = re.search(rf"(?m)^\| {re.escape(number)} \| ([^|]+) \|", ct.text_of(steps)) if os.path.isfile(steps) else None
    done, word = sum("Done" in line[2] for line in lines), "tickets" if tickets else "tasks"
    body = [f"# Step {number}" + (f": {named[1].strip()}" if named else ""), "",
            f"**Where we are:** {done} of {len(lines)} {word} done.  ", "**Progress:** " + "🟩" * round(10 * done / len(lines)) + "⬜" * (10 - round(10 * done / len(lines))) + "  ",
            f"**Updated:** {day(datetime.datetime.now())}", "",
            f"| No. | {'Ticket' if tickets else 'Task'} | Status | Finished |", "|---|---|---|---|"]
    body += [f"| {n} | {title.replace('|', '/')} | {status} | {when} |" for n, title, status, when in lines]
    body += ["", "This list shows only the step under way, and it is made anew when the next step begins. "
             "It is made from the PDLF ledger each time a task moves, so it is never edited by hand. "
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


def refresh(path):
    """The log is a view: whatever goes wrong with it never changes the result of a command."""
    try:
        do_progress(str(yaml.safe_load(ct.text_of(path))["project"]))
    except Exception as problem:
        print(f"the step progress log was not written: {problem}")


def main():
    given = sys.argv[1:]
    commands = {"map": (do_map, 1), "sheet": (do_sheet, 1), "start": (do_start, 1), "check": (do_check, 1), "pass": (do_pass, 2), "close": (do_close, 1)}
    try:
        if given and given[0] == "show" and len(given) in (3, 4):
            do_show(*given[1:])
        elif given and given[0] == "progress" and len(given) == 2:
            print(do_progress(given[1]) or "no tasks, so there is no step progress log to write")
        elif given and given[0] in commands and len(given) == commands[given[0]][1] + 1:
            try:
                commands[given[0]][0](*given[1:])
            finally:
                refresh(given[1])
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
