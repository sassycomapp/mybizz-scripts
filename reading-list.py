#!/usr/bin/env python3
"""The documents that govern a PDLF step, or a part of it, for one project and run. Read-only: it changes nothing.

  python3 /mnt/c/mybizz/scripts/reading-list.py STEP PROJECT RUN
  python3 /mnt/c/mybizz/scripts/reading-list.py 22 mb-1-fda app1 --ticket 04 --ticket 05
  python3 /mnt/c/mybizz/scripts/reading-list.py 22 mb-1-fda app1 --json FILE     also written as JSON

It follows three trails and joins them, so that a gap in one cannot hide a document:
  1. the links of the step's own files, with their kinds;
  2. every file and folder the step's configuration names under Inputs and Canonical folders, looked up on the disk;
  3. the tickets of the run (all of them, or those given with --ticket): their links, and the folders of their features.
Each document is listed once, in the strongest group that names it:
  open      must be opened and applied
  built     the source the result is compared with
  tests     the proof the result must pass
  uses      opened when the work touches it
  data      not a document (yaml, json, xml, code): used by scripts, or opened where the work needs it
  folder    a folder the configuration names whose files are chosen during the work
A name the configuration gives that is not on the disk is listed under "not found", never left out: an output of a
later step, or a fault. The part of a document that the configuration names, such as a section, stands behind it."""
import argparse, glob, importlib.util, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FACTORY = "/mnt/c/pdlf/app-factory"
GLOBAL = "/mnt/c/dev/project-library-global"
GROUPS = ("open", "built", "tests", "uses", "data", "folder")
FROM_KIND = {"governs": "open", "varies": "open", "built from": "built", "tested by": "tests", "uses": "uses"}
DISCIPLINE = "/mnt/c/pdlf/pdlf-library/specifications-local/spec-execution-discipline.md"
PLACE = re.compile(r"`([^`\n]*[\\/][^`\n]*|[\w.{}-]+\.(?:md|yaml|json|xml))`")
SECTION = re.compile(r"\bsections? [\d.]+(?:(?:, | and | to )[\d.]+)*")
BFT = "/mnt/c/pdlf/pdlf-library/specifications-local/spec-bft.md"
IN_FEATURE = ("scope.md", "specification.md", "tests.md", "screens.md")    # found through the features of the tickets
FEATURE = re.compile(r"\bf-(\d{3})\b")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def stop(message):
    sys.exit("reading-list: " + message)


def section_of(text, heading):
    m = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m[1] if m else ""


class ReadingList:
    def __init__(self, step, project, run, tickets=(), links=None, library=None):
        self.links = links or load("map-links")
        self.library = library or self.links.Library()
        self.pages = {path: page for page, path in self.library.pages.items()}
        self.step, self.project, self.run = step.lower(), project, run
        self.app = "mgmt" if project == "mb-5-mgmt" else "app1"
        self.home = f"/mnt/c/dev/dev-{project}/{project}-project-library"
        if not os.path.isdir(self.home):
            stop(f"no project library: {self.home}")
        self.found, self.missing = {}, {}
        config = glob.glob(f"{FACTORY}/*/[a-g]{self.step}-config.md")
        if len(config) != 1:
            stop(f"no such step: {step}")
        self.stem = config[0][:-len("-config.md")]
        self.tickets = self.pick(tickets)

    def pick(self, wanted):
        every = sorted(glob.glob(f"{self.home}/pdlf-tickets/{self.run}/[0-9]*.md"))
        if not wanted:
            return every
        chosen = []
        for w in wanted:
            hit = [t for t in every if os.path.basename(t)[:-3] == w or os.path.basename(t).split("-")[0] == w]
            if len(hit) != 1:
                stop(f"no such ticket in the run {self.run}: {w}")
            chosen += hit
        return chosen

    def add(self, path, group, why, part=""):
        if group in ("open", "built", "uses", "tests") and not path.endswith(".md"):
            group = "folder" if os.path.isdir(path) else "data"
        old = self.found.get(path)
        if old is None:
            old = self.found[path] = {"group": group, "why": [], "part": []}
        elif GROUPS.index(group) < GROUPS.index(old["group"]):
            old["group"] = group
        for key, value in (("why", why), ("part", part)):
            if value and value not in old[key]:
                old[key].append(value)

    def follow(self, path, why, kinds=None, mentions=False):
        """The links of one document, each in the group of its kind. With mentions, a link in the text counts as used."""
        page = self.pages.get(path)
        if not page:
            return
        for target, kind in self.library.read(page)[0].items():
            if kind in FROM_KIND and (kinds is None or kind in kinds) and target in self.library.pages:
                self.add(self.library.pages[target], FROM_KIND[kind], f"{kind}: {why}")
            elif mentions and kind == "mentions" and target in self.library.pages:
                self.add(self.library.pages[target], "uses", f"named in the text of {why}")

    def fill(self, name):
        for key, value in (("{slug}", self.project), ("{app-run}", self.app), ("{run}", self.run),
                           ("{app}", "mb-5-mgmt" if self.app == "mgmt" else f"{self.project}-app1")):
            name = name.replace(key, value)
        return name.replace("\\", "/").strip()

    def places(self, name, root):
        """Where a name of the configuration is on the disk: its full path, or None for a pattern filled later."""
        name = self.fill(name)
        m = re.match(r"^([A-Za-z]):/(.*)$", name)
        if m:
            return f"/mnt/{m[1].lower()}/{m[2]}"
        m = re.match(r"^((mb-\d-[a-z]+)(?:-app\d|-deploy|-project-library|)?)(?=/|$)", name)
        if m and not m[1].endswith("-project-library") and os.path.isdir(f"/mnt/c/dev/dev-{m[2]}/{m[1]}"):
            return f"/mnt/c/dev/dev-{m[2]}/{name}"
        if re.match(r"^[a-g]\d\d[a-z]?/", name):               # the output folder of another step
            return f"{self.home}/pdlf-outputs/{name}"
        for start, base in ((f"{self.project}-project-library", self.home), ("project-library-global", GLOBAL),
                            ("mb-5-mgmt-project-library", "/mnt/c/dev/dev-mb-5-mgmt/mb-5-mgmt-project-library"), ("/mnt/", "/mnt")):
            if name.startswith(start):
                return base + "/" + name[len(start):].lstrip("/")
        if name.startswith(("http", "/")):
            return None
        for base in [root] if root else [self.home, GLOBAL, "/mnt/c/pdlf/pdlf-library"]:
            if os.path.exists(f"{base}/{name}"):
                return f"{base}/{name}"
        return f"{root or self.home}/{name}"

    def configured(self, text, heading):
        for row in section_of(text, heading).split("\n"):
            if not row.lstrip().startswith("|") or re.match(r"^\s*\|[\s|:-]+\|?\s*$", row):
                continue
            cells = re.split(r"(?<!\\)\|", row.strip().strip("|"))
            root = None
            if heading == "Canonical folders":
                head = cells[0].lower()
                root = GLOBAL if "project-library-global" in head else self.home if "project" in head else \
                    "/mnt/c/pdlf/pdlf-library" if "pdlf" in head else None
            label = re.sub(r"\[\[\[.*?\]\]\]\([^)]*\)", "", cells[0]).strip(" `") or heading
            body = "|".join(cells[1:])
            for m in self.links.STORED.finditer(body):
                page = (m[1], m[2].strip().lower())
                if page in self.library.pages:
                    tail = body[m.end():].split(";")[0]
                    said = SECTION.search(tail)
                    self.add(self.library.pages[page], "open", f"{heading.lower()}: {label}", said[0] if said else "")
            last = ""
            for name in PLACE.findall(re.sub(r"\[\[\[.*?\]\]\]\([^)]*\)", "", body)):
                if "nnn" in name or name.endswith("-a\\") or "{ticket}" in name or name in IN_FEATURE:
                    continue                                   # the tickets and their features fill these
                path = self.places(name, root)
                if last and not re.match(r"^[A-Za-z]:|^\{slug\}|^mb-\d|^[a-g]\d\d[a-z]?\\", name) and not (path and os.path.exists(path)):
                    path = last.rstrip("/") + "/" + self.fill(name)   # a name that continues the folder before it
                if not path or re.search(r"[{}*]", path):
                    continue
                if os.path.isdir(path):
                    last = path
                    self.add(path.rstrip("/"), "folder", f"{heading.lower()}: {label}")
                elif os.path.exists(path):
                    self.add(path, "open", f"{heading.lower()}: {label}")
                else:
                    self.missing.setdefault(path, f"{heading.lower()}: {label}")

    def earlier(self, config):
        """The outputs of the steps this step reads, from the row inputs_used of its configuration."""
        row = re.search(r"^\| `inputs_used` \|(.*)\|", config, re.M)
        every = {os.path.basename(p)[1:].split("-")[0]: os.path.basename(p).split("-")[0] for p in glob.glob(f"{FACTORY}/*/*-config.md")}
        wanted = set()
        for a, b in re.findall(r"\b(\d\d[A-Z]?)(?: to (\d\d[A-Z]?))?\b", row[1]) if row else ():
            wanted |= {n for n in every if a.lower() <= n <= (b or a).lower()}
        for number in sorted(wanted - {self.step}):
            for path in sorted(glob.glob(f"{self.home}/pdlf-outputs/{every[number]}/{self.project}-*-{self.run}-*.md")):
                if not path.endswith("-receipt.md"):
                    self.add(path, "uses", f"output of Step {number}")

    def features(self):
        for ticket in self.tickets:
            text = open(ticket, encoding="utf-8").read()
            number = re.match(r"\d+-f-(\d{3})", os.path.basename(ticket))
            yield ticket, sorted({number[1]} if number else set(FEATURE.findall(text)))

    def build(self):
        config = open(self.stem + "-config.md", encoding="utf-8").read()
        for part in ("config", "reference", "explainer", "learnings"):
            if os.path.exists(f"{self.stem}-{part}.md"):
                self.add(f"{self.stem}-{part}.md", "open", "the step's own file")
        self.add(f"{self.stem}-test-spec.md", "tests", "the step's own tests")
        self.add(DISCIPLINE, "open", "how every step runs")
        if re.search(r"^\| BFT level \| (Full|Light)", config, re.M):
            self.add(BFT, "open", "the step's BFT checkpoint")
        for part in ("config", "reference", "test-spec"):
            self.follow(f"{self.stem}-{part}.md", f"Step {self.step}", mentions=True)
        self.earlier(config)
        self.configured(config, "Inputs")
        self.configured(config, "Canonical folders")
        if re.search(r"ticket|feature", section_of(config, "Inputs") + section_of(config, "Canonical folders"), re.I):
            listing = f"{self.home}/pdlf-tickets/{self.run}/ticket-list.md"
            if os.path.exists(listing):
                self.add(listing, "open", "the run's tickets")
            for ticket, numbers in self.features():
                label = "ticket " + os.path.basename(ticket).split("-")[0]
                self.add(ticket, "open", label)
                self.follow(ticket, label)
                for number in numbers:
                    for folder in (f"{GLOBAL}/shared-features/shared-f-{number}", f"{self.home}/features/{self.project}-f-{number}",
                                   f"{self.home}/features/{self.project}-f-{number}-a"):
                        for path in sorted(glob.glob(folder + "/*.md")):
                            self.add(path, "tests" if path.endswith("/tests.md") else "open", f"feature f-{number} ({label})")
                            self.follow(path, f"f-{number}", ("governs", "varies"))
        return self

    def rows(self):
        for path, item in sorted(self.found.items(), key=lambda x: (GROUPS.index(x[1]["group"]), x[0])):
            size = os.path.getsize(path) if os.path.isfile(path) else 0
            yield {"path": path, "group": item["group"], "why": item["why"], "part": item["part"], "bytes": size,
                   **({"files": sorted(os.listdir(path))} if item["group"] == "folder" else {})}


def headings(path):
    code, out = False, []
    for number, line in enumerate(open(path, encoding="utf-8", errors="replace"), 1):
        if line.startswith("```"):
            code = not code
        if not code and re.match(r"^#{2,4} ", line):
            out.append((number, line.strip()))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step")
    parser.add_argument("project")
    parser.add_argument("run")
    parser.add_argument("--ticket", action="append", default=[], help="its number or its file name without .md")
    parser.add_argument("--sections", action="store_true", help="also the headings of every document to open, with line numbers")
    parser.add_argument("--json", metavar="FILE")
    args = parser.parse_args()
    listing = ReadingList(args.step, args.project, args.run, args.ticket).build()
    rows = list(listing.rows())
    for group in GROUPS:
        members = [r for r in rows if r["group"] == group]
        if members:
            print(f"\n== {group}: {len(members)}, {sum(r['bytes'] for r in members) // 1000} thousand characters")
        for r in members:
            why = "; ".join(r["why"][:3]) + (f"; and {len(r['why']) - 3} more" if len(r["why"]) > 3 else "")
            print(f"   {r['path']}" + (f"  [{', '.join(r['part'])}]" if r["part"] else "") + f"  ({why})")
            if group == "folder":
                names = r["files"]
                print("        " + ", ".join(names[:40]) + (f", and {len(names) - 40} more" if len(names) > 40 else ""))
            if args.sections and group == "open":
                for number, line in headings(r["path"]):
                    print(f"        {number}: {line}")
    if listing.missing:
        print(f"\n== not found: {len(listing.missing)}")
        for path, why in sorted(listing.missing.items()):
            print(f"   {path}  ({why})")
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"step": args.step, "project": args.project, "run": args.run,
                       "tickets": [os.path.basename(t)[:-3] for t in listing.tickets],
                       "documents": rows, "not_found": listing.missing}, f, indent=1)


if __name__ == "__main__":
    main()
