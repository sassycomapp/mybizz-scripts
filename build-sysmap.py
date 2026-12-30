#!/usr/bin/env python3
"""Build the system map: for each PDLF step, the skills, rules, documents and earlier steps it uses.

  python3 /mnt/c/mybizz/scripts/build-sysmap.py            say whether the map is up to date (changes nothing)
  python3 /mnt/c/mybizz/scripts/build-sysmap.py --write    write sysmap.md

Everything comes from the files: each step's configuration, its links and the skills catalogue. The map points to facts
and copies none. Exit code 1: the map on the disk is out of date."""
import datetime, glob, importlib.util, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FACTORY = "/mnt/c/pdlf/app-factory"
MAP = "/mnt/c/mybizz/mybizz-os-docs/os-reference-docs/sysmap.md"
CATALOGUE = "/mnt/c/mybizz/mybizz-os-docs/os-reference-docs/skills-catalog.md"

HEAD = """# Mybizz Division: System Map

**Purpose:** for each PDLF step, what the step uses and how the systems connect. The folders of the division are in {docmap}. Agent-facing.

**Kept current:** a script builds this file from each step's configuration, the links and {catalogue}: `python3 /mnt/c/mybizz/scripts/build-sysmap.py --write`. It is never changed by hand.

**For a real task** the map is only the start. The documents that govern a step for one project, down to its tickets and features, come from `python3 /mnt/c/mybizz/scripts/reading-list.py STEP PROJECT RUN`.

## How the systems connect

| System | What it gives a step | Where its facts are |
|---|---|---|
| PDLF | The steps, their order and how each is run and closed | {a01}; {discipline} |
| The ledger | Where every run, step, task and gate stands. Its lock refuses a start without a job sheet and a close without its passes | {ledger} |
| The Agency | The task map from the Controller, the rules from the Librarian, the inspection and release by the QC | {agency} |
| `project-library-global` | The rules, features, tests and Anvil manuals every product shares | {structure} |
| The project library | What the product varies, its tickets, and what each step produced | {projects} |
| Links and GBrain | The way from a task to every document that governs it. The files are the source; GBrain is the index | {linking} |
| Skills | The method of a piece of work | {catalogue} |
| The test suite | The proof that a result is right | {tests} |
| The theme | Every component, colour and size of a screen | {screens} |

## The steps

"Rules" are the documents the step's configuration says govern it. "Reads" are the earlier steps whose results it uses, and "Read by" the later steps that use its own.

"""
NAMED = {"docmap": "mybizz-os-docs:os-reference-docs/docmap", "catalogue": "mybizz-os-docs:os-reference-docs/skills-catalog",
         "a01": "pdlf:app-factory/phase-a-init/a01-config", "discipline": "pdlf:pdlf-library/specifications-local/spec-execution-discipline",
         "ledger": "pdlf:pdlf-library/specifications-local/spec-postgres-ledger",
         "agency": "pdlf:pdlf-library/agency/agency-reference",
         "structure": "mybizz-os-docs:os-reference-docs/mybizz-structure", "projects": "mybizz-os-docs:os-reference-docs/projects-explainer",
         "linking": "mybizz-os-docs:os-reference-docs/documentation-linking-explainer", "tests": "default:test-suite/ts-method",
         "screens": "default:docs-platform/mo-ui-production"}


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def stop(message):
    sys.exit("build-sysmap: " + message)


class Builder:
    def __init__(self):
        self.links = load("map-links")
        self.library = self.links.Library()
        with open(CATALOGUE, encoding="utf-8") as f:
            table = [[c.strip() for c in l.strip().strip("|").split("|")] for l in f if l.startswith("|")]
        self.skills = {r[2] for r in table if len(r) > 6}
        self.steps, self.read_by = {}, {}
        for path in sorted(glob.glob(FACTORY + "/*/*-config.md")):
            self.step(path)

    def link(self, name, text=None):
        source, slug = name.split(":", 1)
        path = self.library.pages.get((source, slug))
        if not path:
            stop(f"no such document: {name}")
        return f"[[[{name}" + (f"\\|{text}" if text else "") + f"]]]({re.sub(r'^/mnt/([a-z])/', lambda m: m[1].upper() + ':/', path)})"

    def step(self, path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        code = os.path.basename(path)[:-len("-config.md")]
        number = code[1:].upper()
        row = lambda name: (re.search(rf"^\| {re.escape(name)} \|\s*(.*?)\s*\|\s*$", text, re.M) or [None, ""])[1]
        title = re.sub(r"^\d+[A-Z]?,\s*", "", row("Step"))
        if not title:
            stop(f"{path} does not name its step")
        found = set()
        tools = re.search(r"^## Skills and tools\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
        for line in tools[1].split("\n") if tools else ():
            if line.startswith("|"):
                found |= set(re.findall(r"`/?([a-z][a-z0-9_-]+)`", line.strip("|").split("|")[0]))
        found |= {n for n in re.findall(r"`/([a-z][a-z0-9-]+)`", row("Carried out by") + row("Started by"))}
        found |= {row(n).strip("`") for n in ("`skill_name`",) if row(n)}
        skills = sorted(n for n in found if n in self.skills)
        used = row("`inputs_used`")
        links, _topics, _unsaved = self.library.read(self.library.find(path))
        self.steps[number] = {"code": code, "title": title, "path": path, "skills": skills, "used": used,
                              "other": sorted(n for n in found if n not in self.skills),
                              "governs": sorted(self.links.name(t) for t, k in links.items() if k == "governs"),
                              "gate": row("Gate"), "sentinel": row("Sentinel scrutiny")}

    def earlier(self):
        for number, step in self.steps.items():
            reads = set()
            for a, b in re.findall(r"\b(\d\d[A-Z]?)(?: to (\d\d[A-Z]?))?\b", step["used"]):
                reads |= {n for n in self.steps if a <= n <= (b or a)}
            step["reads"] = sorted(reads - {number})
            for n in step["reads"]:
                self.read_by.setdefault(n, []).append(number)

    def text(self, date):
        self.earlier()
        out = [f'---\ntitle: "sysmap"\nupdated: "{date}"\ndoc-id: "{self.identity()}"\n{self.fields()}---\n' if self.identity() else
               f'---\ntitle: "sysmap"\nupdated: "{date}"\n---\n', HEAD.format(**{k: self.link(v) for k, v in NAMED.items()})]
        phase = ""
        for number, s in self.steps.items():
            folder = s["path"].split("/")[-2]
            if folder != phase:
                phase = folder
                out.append(f"### {folder.split('-')[0].title()} {folder.split('-')[1].upper()}: {' '.join(folder.split('-')[2:]).capitalize()}\n\n"
                           "| Step | Rules | Skills and programs | Reads | Read by |\n|---|---|---|---|---|\n")
            page = f"pdlf:app-factory/{folder}/{s['code']}-config"
            rules = "; ".join(self.link(g) for g in s["governs"]) or "—"
            out.append(f"| {self.link(page, number + ' ' + s['title'])} | {rules} | {', '.join(f'`{k}`' for k in s['skills'] + s['other']) or '—'} | "
                       f"{', '.join(s['reads']) or '—'} | {', '.join(self.read_by.get(number, [])) or '—'} |\n")
            last = list(self.steps).index(number) + 1
            following = list(self.steps.values())[last]["path"].split("/")[-2] if last < len(self.steps) else ""
            if following != phase:
                out.append("\n")
        out.append("## Links\n\n- **Uses:** " + "; ".join(self.link(NAMED[k]) for k in ("docmap", "catalogue", "agency", "linking", "a01"))
                   + ".\n- **Topics:** PDLF; documents.\n")
        return "".join(out)

    def identity(self):
        if not os.path.exists(MAP):
            return ""
        with open(MAP, encoding="utf-8") as f:
            m = re.search(r'^doc-id: "([^"]+)"', f.read(600), re.M)
        return m[1] if m else ""

    @staticmethod
    def fields():
        """The type, tags and aliases that the save wrote; they are kept."""
        if not os.path.exists(MAP):
            return ""
        with open(MAP, encoding="utf-8") as f:
            return "".join(re.findall(r"^(?:type|tags|aliases):.*\n", f.read(900).split("\n---\n")[0] + "\n", re.M))


def main():
    if sys.argv[1:] not in ([], ["--write"]):
        sys.exit(__doc__)
    builder = Builder()
    old = open(MAP, encoding="utf-8").read() if os.path.exists(MAP) else ""
    dated = re.search(r'^updated: "([^"]+)"', old, re.M)
    text = builder.text(dated[1] if dated else "")
    if text == old:
        print(f"up to date: {len(builder.steps)} steps")
        return
    if not sys.argv[1:]:
        print("OUT OF DATE: run it with --write")
        sys.exit(1)
    builder.read_by = {}
    text = builder.text(datetime.date.today().isoformat())      # before the file is opened: it holds the map's own code
    with open(MAP, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"written: {len(builder.steps)} steps")


if __name__ == "__main__":
    main()
