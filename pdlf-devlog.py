#!/usr/bin/env python3
"""Writes a project's PDLF devlog, {slug}-project-library/planned-work/devlog.md, from the ledger.

    python3 pdlf-devlog.py {slug}            writes the devlog
    python3 pdlf-devlog.py {slug} --check    writes nothing; exit 1 when the devlog differs from the ledger
    python3 pdlf-devlog.py {slug} --out F    writes to F instead (for trials)

It reads temp/devlog.json, which pdlf-devlog.sql has just written from the ledger, and removes that file. The step
names come from pdlf-step-list.md; the routes, gates and planned stops come from Step 1's configuration, their one
home; the groups of tickets come from the run's ticket-list.md. The whole devlog is built again each time, so it cannot
drift from the ledger. Its front matter is kept.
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
    """The 41 steps as (number, name, phase), and the name of each phase."""
    steps, phases, phase = [], {}, None
    for line in read(STEP_LIST).splitlines():
        m = re.match(r"^## Phase ([A-G]) — (.+)$", line)
        if m:
            phase = m.group(1)
            phases[phase] = m.group(2).strip()
        m = re.match(rf"^\| ({STEP}) \| ([^|]+) \|", line)
        if m and phase:
            steps.append((m.group(1), m.group(2).strip(), phase))
    if len(steps) != 41:
        fail(f"the step list holds {len(steps)} steps, not 41")
    if len(phases) != 7:
        fail(f"the step list names {len(phases)} phases, not 7")
    return sorted(steps, key=lambda s: (int(re.match(r"\d+", s[0]).group()), s[0])), phases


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


def load_stops(known):
    """The planned stops: step number -> what David does there."""
    stops = {}
    for cells in rows(section(read(CONFIG), "The planned stops")):
        m = re.match(rf"({STEP})\b", cells[0])
        if m:
            stops[m.group(1)] = cells[1][0].lower() + cells[1][1:]
    if len(stops) != 11 or set(stops) - known:
        fail("the planned stops in Step 1's configuration are not in the form this script reads")
    return stops


def run_order(route, app_number, parts, routes):
    """The route's steps in the order in which the run carries them out."""
    order = []
    for piece in (x.strip() for x in routes[route].split(",")):
        if "release part of its app" in piece:
            order += parts["Mgmt release" if app_number == 5 else "Product release"]
        elif piece in parts:
            order += parts[piece]
        elif re.fullmatch(STEP, piece):
            order.append(piece)
        elif piece != "with one ticket":
            fail(f"the route '{route}' holds a part this script does not know: {piece}")
    return order


def load_tickets(library, run, route):
    """(tickets, groups): the ticket names of the run in build order, and [(label, tickets, what David can try, number of the group)]."""
    folder = os.path.join(library, "pdlf-tickets", run)
    names = sorted((f[:-3] for f in os.listdir(folder) if re.match(r"^\d+-f-.+\.md$", f)),
                   key=lambda n: int(n.split("-")[0])) if os.path.isdir(folder) else []
    groups, grouped = [], set()
    listing = os.path.join(folder, "ticket-list.md")
    if os.path.isfile(listing):
        m = re.search(r"(?ms)^## Groups\n(.*?)(?=^## |\Z)", read(listing))
        for cells in rows(m.group(1)) if m else []:
            n = re.fullmatch(r"(\d+)(?: to (\d+))?", cells[1]) if len(cells) > 1 else None
            if n:
                first, last = int(n.group(1)), int(n.group(2) or n.group(1))
                members = [t for t in names if first <= int(t.split("-")[0]) <= last and t not in grouped]
                grouped |= set(members)
                number = re.match(r"\d+", cells[0])
                groups.append((cells[1], members, cells[2] if len(cells) > 2 else "", number.group() if number else ""))
    if groups or route == "correction":  # a ticket written later, by a correction or by Step 41
        groups += [(t.split("-")[0], [t], "", "") for t in names if t not in grouped]
    if route == "correction" and not groups:
        groups = [("", [], "", "")]
    return names, groups


def spread(tickets, groups):
    """Where a group ran as one piece of work, the ledger holds one row for it, {n}-group. That row is given to each of its
    tickets. Returns how many tickets that adds to the count of Step 35, by status."""
    added = {}
    for group in groups:
        row = tickets.get(f"{group[3]}-group") if group[3] and group[1] else None
        if row:
            del tickets[row["ticket"]]
            new = [t for t in group[1] if t not in tickets]
            tickets.update({t: {**row, "group": group[3]} for t in new})
            status = row["steps"].get("35")
            added[status] = added.get(status, 0) + len(new) - 1
    return added


def called(ticket):
    """A ticket or a group, as it is named in a sentence."""
    group = re.fullmatch(r"(\d+)-group", ticket)
    return f"group {group.group(1)}" if group else f"ticket {ticket}"


def status_of(row, total, waiting):
    """(status, result) of a required step. total: the run's tickets for a ticket step, otherwise None."""
    if not row:
        return "Not started", ""
    done = row["complete"] + row["skipped"]
    if total is None:
        if row["blocked"]:
            return "WIP (blocked)", ""
        if waiting:
            return "WIP (waiting for David)", ""
        if row["in_progress"]:
            return "WIP", ""
        if row["pending"]:
            return "To run again", ""
        if row["skipped"]:
            return "Skipped", ""
    else:
        total = max(total, row["rows"])
        if done < total:
            extra = ", blocked" if row["blocked"] else ", waiting for David" if waiting else ""
            return f"WIP ({done} of {total} tickets{extra})", ""
    n = int(row["issues"])
    return "Run Completed", f"Build Complete (with open issues: {n})" if n else "Build Complete (without open issues)"


def group_status(members, tickets):
    """The status of a group of tickets."""
    state = [tickets.get(t) for t in members]
    if members and all(t and t["passed"] and t["steps"].get("35") == "complete" for t in state):
        return "Finished"
    ready = sum(1 for t in state if t and (t["passed"] or t["ready"]))
    if members and ready == len(members):
        return "Ready for David"
    return f"WIP ({ready} of {len(members)} ready)" if any(state) else "Not started"


def label(group):
    text = group[0]
    return ("Tickets " if " to " in text else "Ticket ") + text if text else "The ticket"


def plain(text, limit=300):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def table_line(*cells):
    return "| " + " | ".join(c.replace("|", "/") for c in cells) + " |"


def build_run(e, data, library, steps, phases, parts, routes, gates, stops):
    run, entry = e["run"], str(int(e["step"]))
    names = {s[0]: s[1] for s in steps}
    route = (e["record"] or {}).get("route")
    if route not in routes:  # an entry record made before the routes were named
        route = {"2": "application", "3": "application", "6": "release", "7": "client-template",
                 "8": "management-app"}.get(entry, "feature")
    order = ["1", entry] + run_order(route, e["app_number"], parts, routes)
    found = {(str(int(r["step_number"])) if r["step_number"].isdigit() else r["step_number"]): r
             for r in data["steps"] if r["run"] == run}
    waiting = [w for w in data["waiting"] if w["run"] == run]
    tickets = {t["ticket"]: t for t in data["tickets"] if t["run"] == run}
    ticket_names, groups = load_tickets(library, run, route)
    added = spread(tickets, groups)
    for num in parts["Tickets"]:
        if num in found and added:
            found[num] = {**found[num], "rows": found[num]["rows"] + sum(added.values()),
                          **{status: found[num][status] + n for status, n in added.items() if status in found[num]}}

    def step_state(num):
        row = found.get(num)
        waits = any(w["step"] == num and w["status"] != "blocked" for w in waiting)
        return status_of(row, len(ticket_names) if num in parts["Tickets"] else None, waits)

    # The planned stops of this run, in order: [step, group or None, status]
    run_stops = []
    for num in order:
        if num not in stops:
            continue
        for g in (groups if num in parts["Tickets"] else [None]):
            row = found.get(num)
            if g is not None:
                own = [tickets.get(t) for t in g[1]]
                passed = bool(own) and all(t and t["passed"] for t in own)
                reopened = False
            elif num in gates:
                passed = bool(row and row["gates_passed"])
                reopened = bool(row and row["gates_reopened"])
            else:
                passed, reopened = bool(row and row["complete"]), False
            run_stops.append([num, g, "Passed" if passed else "Reopened" if reopened else "Not reached"])
    upcoming = next((x for x in run_stops if x[2] != "Passed"), None)
    ungrouped = "35" in order and not groups
    before = order.index("35") if ungrouped else None
    next_is_unknown = ungrouped and (upcoming is None or order.index(upcoming[0]) > before)
    if upcoming and not next_is_unknown and upcoming[2] == "Not reached":
        upcoming[2] = "Next stop"

    states = {num: step_state(num) for num in order[1:]}
    finished = all(st in ("Run Completed", "Skipped") for st, _ in states.values())
    states["1"] = ("Run Completed", "Build Complete (without open issues)") if finished else ("WIP", "")

    # Head: progress, now, next stop, waiting for David
    head = f"{sum(x[2] == 'Passed' for x in run_stops)} of {len(run_stops)} planned stops passed"
    if ungrouped:
        head += ", plus the ticket groups, not set yet"
    out = [f"## Run `{run}` — {names[entry]}", "", f"**{data['project_name']}: {head}**", ""]
    work = []
    for num in order[1:]:
        if num in parts["Tickets"]:
            work += dict.fromkeys(f"Step {num}, {names[num]}, " + called(f"{tickets[t]['group']}-group" if "group" in tickets[t] else t)
                                  + (" (blocked)" if state == "blocked" else "")
                                  for t in ticket_names if t in tickets and not tickets[t]["ready"]
                                  for state in [tickets[t]["steps"].get(num)] if state in ("in_progress", "blocked"))
        elif states[num][0].startswith("WIP"):
            work.append(f"Step {num}, {names[num]}")
    left = next((n for n in order[1:] if states[n][0] not in ("Run Completed", "Skipped")), None)
    review = next((x for x in run_stops if x[1] is not None and x[2] == "Next stop"
                   and group_status(x[1][1], tickets) == "Ready for David"), None)
    if finished:
        now = "The run is finished."
    elif work:
        now = "; ".join(work) + "."
    elif review:
        now = f"{label(review[1])} finished and ready for David."
    elif left == "50" and left not in found:
        now = "Between two steps. Step 50 is next, once Mgmt's platform and this product's App 3 are ready."
    elif left in parts["Tickets"] and tickets:
        ahead = next((t for t in ticket_names if t not in tickets), None)
        now = "Between two steps. " + (f"Ticket {ahead} is next." if ahead else "The ticket at work goes on.")
    else:
        now = f"Between two steps. Step {left}, {names[left]}, is next."
    out += [f"**Now:** {now}", ""]
    if next_is_unknown:
        out += ["**Next stop:** the first group of tickets, not set yet.", ""]
    elif upcoming:
        what = f"{label(upcoming[1])}: David {stops['35']}" if upcoming[1] else f"after Step {upcoming[0]}: David {stops[upcoming[0]]}"
        out += [f"**Next stop:** {what}.", ""]
    asks = []
    for w in waiting:
        reason = re.sub(r"(?i)^waiting for david:?\s*", "", plain((w["notes"] or "").strip().splitlines()[0])) \
            if re.match(r"(?i)\s*waiting for david", w["notes"] or "") else plain(w["blockers"])
        asks.append(f"Step {w['step']}{', ' + called(w['ticket']) if w['ticket'] else ''}: "
                    + (reason or "the step is blocked"))
    if review:
        asks.append(f"the review of {label(review[1])[0].lower() + label(review[1])[1:]}")
    out += ["**Waiting for David:** " + ("; ".join(asks) if asks else "nothing") + ".", ""]
    out[-2] = out[-2].replace("..", ".") if not out[-2].endswith("...") else out[-2]

    # The table
    if route != "client-template" and e["app_number"] != 5:
        out += ["Steps 47 and 48 run in App 3's own run, and Step 49 in Mgmt's.", ""]
    out += ["| Step | Name | Status | Result |", "|---|---|---|---|"]
    number = 0

    def stop_line(x):
        nonlocal number
        number += 1
        out.append(table_line("🛑", f"**STOP {number}: David {stops[x[0]]}**", f"**{x[2]}**", ""))

    for key in ("A", "B", "C", "D", "E", "FG"):
        own = [s[0] for s in steps if s[2] in key]
        used = [n for n in order if n in own]
        done = [states[n][0] in ("Run Completed", "Skipped") for n in used]
        idle = [states[n][0] == "Not started" for n in used]
        phase_state = "Not required" if not used else "Finished" if all(done) else "Not started" if all(idle) else "WIP"
        title = f"Phase{'s' * (len(key) > 1)} {' and '.join(key)} — {', '.join(phases[k] for k in key)}"
        out.append(table_line("", f"**{title}**", f"**{phase_state}**", ""))
        for num in used:
            out.append(table_line(num, names[num] + (" (Gate)" if num in gates else ""), *states[num]))
            if num not in parts["Tickets"]:
                for x in run_stops:
                    if x[0] == num:
                        stop_line(x)
        if key == "E" and used:
            for x in run_stops:
                if x[1] is not None:
                    text = label(x[1]) + (f": {x[1][2]}" if x[1][2] else "")
                    out.append(table_line("", text, group_status(x[1][1], tickets), ""))
                    stop_line(x)
            if ungrouped:
                out.append(table_line("🛑", f"**One STOP for each group of tickets: David {stops['35']}**",
                                      "**Not set yet**", ""))
        out += [table_line(n, names[n], "Not required", "") for n in own if n not in order]
    out.append("")
    return out


def build(data, library):
    steps, phases = load_steps()
    known = {s[0] for s in steps}
    parts, routes = load_routes(known)
    gates, stops = load_gates(), load_stops(known)
    out = [f"# {data['project_name']} — Devlog", "",
           "Where this project stands in PDLF. It is made from the PDLF ledger every time a step's state changes, so it "
           "is never edited by hand.", ""]
    if not data["entries"]:
        out += ["No run has started yet.", ""]
    for e in data["entries"]:
        out += build_run(e, data, library, steps, phases, parts, routes, gates, stops)
    out += ["## The words", "",
            "| Word | Meaning |", "|---|---|",
            "| 🛑 STOP | A planned stop: Claude works by itself from one to the next |",
            "| Gate | The step ends with David's yes or no |",
            "| WIP | Work in progress |",
            "| Run Completed | The step has been run |",
            "| Build Complete | The step's work is finished, with or without open issues |",
            "| To run again | The step was run, and a later change needs it once more |",
            "| Not required | This run does not need the step |", ""]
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
