#!/usr/bin/env python3
"""Writes a project's PDLF devlog, {slug}-project-library/planned-work/devlog.md, from the ledger.

    python3 pdlf-devlog.py {slug}            writes the devlog
    python3 pdlf-devlog.py {slug} --check    writes nothing; exit 1 when the devlog differs from the ledger
    python3 pdlf-devlog.py {slug} --out F    writes to F instead (for trials)

It reads temp/devlog.json, which pdlf-devlog.sql has just written from the ledger, and removes that file. The step
names come from pdlf-step-list.md; the routes and gates come from Step 1's configuration, their one home. The whole
devlog is built again each time, so it cannot drift from the ledger. Its front matter is kept.
"""
import datetime
import json
import os
import re
import sys
import time

PDLF = "/mnt/c/pdlf"
STEP_LIST = PDLF + "/pdlf-library/pdlf-explainer-docs/pdlf-step-list.md"
CONFIG = PDLF + "/app-factory/phase-a-init/a01-config.md"
MAX_AGE = 300  # seconds: older ledger data is refused
STEP = r"\d{1,2}[AB]?"


def fail(msg):
    print("devlog NOT written: " + msg, file=sys.stderr)
    sys.exit(1)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def rows(text):
    """The cells of every table row in the text."""
    return [[c.strip() for c in line.strip().strip("|").split("|")]
            for line in text.splitlines() if line.startswith("|") and not re.match(r"^\|[\s:|-]+\|$", line)]


def section(text, heading):
    m = re.search(r"(?ms)^## " + re.escape(heading) + r"\n(.*?)(?=^## |\Z)", text)
    if not m:
        fail(f"'{heading}' is not in {CONFIG}")
    return m.group(1)


def load_steps():
    steps, phase = [], None
    for line in read(STEP_LIST).splitlines():
        m = re.match(r"^## Phase ([A-G])\b", line)
        if m:
            phase = m.group(1)
        m = re.match(rf"^\| ({STEP}) \| ([^|]+) \|", line)
        if m and phase:
            steps.append((m.group(1), m.group(2).strip(), phase))
    if len(steps) != 49:
        fail(f"the step list holds {len(steps)} steps, not 49")
    return sorted(steps, key=lambda s: (int(re.match(r"\d+", s[0]).group()), s[0]))


def load_routes(known):
    parts, routes = {}, {}
    for cells in rows(section(read(CONFIG), "The routes")):
        name = cells[0].strip("`")
        if name in ("Design", "Tickets", "Product release", "Mgmt release"):
            parts[name] = re.findall(rf"(?<![\w`]){STEP}(?!\w)", cells[1])
        elif cells[0].startswith("`"):
            routes[name] = cells[1]
    if len(parts) != 4 or len(routes) != 6:
        fail("the routes in Step 1's configuration are not in the form this script reads")
    for name, found in parts.items():
        if not found or set(found) - known:
            fail(f"the route part '{name}' names a step that does not exist: {found}")
    return parts, routes


def load_gates():
    gates = {}
    for cells in rows(section(read(CONFIG), "The gates")):
        m = re.match(rf"({STEP})\b", cells[1])
        if cells[0].startswith("`") and m:
            gates[m.group(1)] = cells[0].strip("`")
    if len(gates) != 7:
        fail(f"Step 1's configuration names {len(gates)} gates, not 7")
    return gates


def required_steps(route, app_number, parts, routes):
    text = routes[route]
    need = set(re.findall(rf"(?<!\w){STEP}(?!\w)", text))
    for name in parts:
        if name in text:
            need |= set(parts[name])
    if "release part of its app" in text:
        need |= set(parts["Mgmt release" if app_number == 5 else "Product release"])
    return need


def ticket_total(library, run):
    folder = os.path.join(library, "pdlf-tickets", run)
    if not os.path.isdir(folder):
        return 0
    return sum(1 for f in os.listdir(folder) if re.match(r"^\d+-f-.+\.md$", f))


def status_of(row, total):
    """(status, result) of a required step. total: the run's tickets for a ticket step, otherwise None."""
    if not row:
        return "Not started", ""
    done = row["complete"] + row["skipped"]
    if total is None:
        if row["blocked"]:
            return "WIP (blocked)", ""
        if row["in_progress"]:
            return "WIP", ""
        if row["pending"]:
            return "To run again", ""
        if row["skipped"]:
            return "Skipped", ""
    else:
        total = max(total, row["rows"])
        if done < total:
            return f"WIP ({done} of {total} tickets{', blocked' if row['blocked'] else ''})", ""
    n = int(row["issues"])
    return "Run Completed", f"Build Complete (with open issues: {n})" if n else "Build Complete (without open issues)"


def gate_of(step, row, gates, total):
    if step not in gates:
        return ""
    if total is not None and (total or row):
        return f"Gate ({row['gates_passed'] if row else 0} of {max(total, row['rows'] if row else 0)} passed)"
    if row and row["gates_passed"]:
        return "Gate (passed)"
    return "Gate (reopened)" if row and row["gates_reopened"] else "Gate"


def build(data, library):
    steps = load_steps()
    parts, routes = load_routes({s[0] for s in steps})
    gates = load_gates()
    names = {s[0]: s[1] for s in steps}
    out = [f"# {data['project_name']} — Devlog", "",
           "Where each PDLF step of this project stands. It is made from the PDLF ledger every time a step's state "
           "changes, so it is never edited by hand.", "",
           "| Word | Meaning |", "|---|---|",
           "| Required, Not required | Whether this run needs the step |",
           "| Gate | The step ends with David's yes or no |",
           "| WIP | Work on the step is going on now |",
           "| Run Completed | The step has been run |",
           "| Build Complete | The step's work is finished, with or without open issues |",
           "| To run again | The step was run, and a later change needs it once more |", ""]
    if not data["entries"]:
        out += ["No run has started yet.", ""]
    for e in data["entries"]:
        run, entry = e["run"], str(int(e["step"]))
        record = e["record"] or {}
        route = record.get("route")
        if route not in routes:  # an entry record made before the routes were named
            route = {"2": "application", "3": "application", "6": "release", "7": "client-template",
                     "8": "management-app"}.get(entry, "feature")
        need = required_steps(route, e["app_number"], parts, routes) | {"1", entry}
        found = {(str(int(r["step_number"])) if r["step_number"].isdigit() else r["step_number"]): r
                 for r in data["steps"] if r["run"] == run}
        tickets = ticket_total(library, run)
        table, finished, wip = [], True, []
        for num, name, phase in steps:
            if num not in need:
                table.append((num, name, phase, "Not required", "", "", ""))
                continue
            row = found.get(num)
            total = tickets if num in parts["Tickets"] else None
            status, result = status_of(row, total)
            if num != "1":
                finished = finished and status in ("Run Completed", "Skipped")
                if status.startswith("WIP"):
                    wip.append(f"Step {num}, {name}")
            table.append((num, name, phase, "Required", gate_of(num, row, gates, total), status, result))
        table[0] = table[0][:5] + (("Run Completed", "Build Complete (without open issues)") if finished else ("WIP", ""))
        now = "finished" if finished else ("now at " + "; ".join(wip) if wip else "between two steps")
        out += [f"## Run `{run}` — {names[entry]}", "", f"**{now[0].upper() + now[1:]}.**", ""]
        if route != "client-template" and e["app_number"] != 5:
            out += ["Steps 47 and 48 run in App 3's own run, and Step 49 in Mgmt's.", ""]
        out += ["| Step | Name | Phase | Required | Gate | Status | Result |", "|---|---|---|---|---|---|---|"]
        out += ["| " + " | ".join(r) + " |" for r in table]
        out.append("")
    return "\n".join(out)


def split_front(text):
    m = re.match(r"(?s)\A---\n.*?\n---\n", text)
    return (m.group(0), text[m.end():]) if m else ("", text)


def main():
    args = sys.argv[1:]
    check = "--check" in args
    out_path = args[args.index("--out") + 1] if "--out" in args else None
    slug = args[0] if args else ""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        fail("give the project's slug, for example mb-1-fda")
    library = f"/mnt/c/dev/dev-{slug}/{slug}-project-library"
    folder = library + "/planned-work"
    if not os.path.isdir(folder):
        fail(f"{folder} does not exist yet")
    source = library + "/temp/devlog.json"
    if not os.path.isfile(source):
        fail("read the ledger first, with pdlf-devlog.sql")
    data = json.loads(read(source))
    os.remove(source)
    if data["slug"] != slug or abs(time.time() - data["read_at"]) > MAX_AGE:
        fail("the ledger data is for another project or too old; read the ledger again")
    if not data["project_name"]:
        fail(f"the ledger has no project {slug}")
    body = "\n" + build(data, library)
    path = out_path or folder + "/devlog.md"
    front, old = split_front(read(path)) if os.path.isfile(path) else ("", "")
    if check:
        if old.strip() != body.strip():
            fail_text = "devlog DIFFERS from the ledger" if old else "devlog is MISSING"
            print(fail_text, file=sys.stderr)
            sys.exit(1)
        print("devlog matches the ledger")
        return
    today = datetime.date.today().isoformat()
    front = re.sub(r'(?m)^updated:.*$', f'updated: "{today}"', front) if front \
        else f'---\ntitle: "devlog"\nupdated: "{today}"\n---\n'
    if old.strip() != body.strip():
        with open(path + ".new", "w", encoding="utf-8", newline="\n") as f:
            f.write(front + body.rstrip() + "\n")
        os.replace(path + ".new", path)
    print(f"devlog up to date: {path}")


if __name__ == "__main__":
    main()
