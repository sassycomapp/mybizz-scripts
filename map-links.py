#!/usr/bin/env python3
"""Follow the links of a document across every documentation repository. Read-only: it changes nothing.

  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT              links from it and links to it
  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT --depth 2    also the links of the documents it links to
  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT --kind governs
  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT --used-by    which projects use a shared item

DOCUMENT is a path (C:\\... or /mnt/c/...), source-id:page-name, or a doc-id (mb-xxxxxxxx).

Links from a document are read from the file itself, which is the source of truth, and each is compared with GBrain.
Links to a document come from GBrain, asked once per repository's own view so that no repository is hidden.
The kind of a link is the bold word that starts its line in the section "Links" (Governs, Uses, Built from,
Tested by, Varies, Implements, Supersedes); a link under the heading "Depends on", or on a line that starts with it in bold, is "uses";
any other link is "mentions".
--used-by reads the files only. Which project uses a feature comes from the feature register. A project uses a rule when
one of its documents links to the rule, or when it uses a feature that links to it. Every project runs the PDLF steps, so
an item a step uses is used by every project. A link that only mentions the item is marked "mentions only".
Records (step outputs, session pages, planned work, working files) are left out.
Without --used-by it must run where the gbrain command works. If GBrain cannot be read it stops with an error, never with an empty list."""
import argparse, importlib.util, json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = ("governs", "uses", "built from", "tested by", "varies", "implements", "supersedes")
STORED = re.compile(r"\[\[\[?([a-z0-9][a-z0-9-]*):([^|\]#\n]+?)\\?(?:#[^|\]]*)?(?:\|[^\]]*)?\]\]")
UNSAVED = re.compile(r"\[\[(?!\[)([^\]:\n]+)\]\]")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
LIMIT = 60
REGISTER = ("default", "docs-platform/project-suite-scope/mybizz-feature-register")
FEATURE = re.compile(r"^shared-features/shared-f-(\d{3})/")
RECORDS = re.compile(r"(^|/)(pdlf-outputs|sessions|planned-work|wip)/|^desktop/")
PROJECT = "-project-library"


def doc_check():
    """The save program's own rules for repositories and page names, so that there is one copy of them."""
    spec = importlib.util.spec_from_file_location("mb_doc_check", os.path.join(HERE, "mb-doc-check.py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def stop(message):
    sys.exit("map-links: " + message)


def gbrain(source, tool, slug):
    command = os.environ.get("MB_GBRAIN_BIN") or os.path.expanduser("~/.bun/bin/gbrain")
    try:
        run = subprocess.run([command, "call", "--source", source, tool, json.dumps({"slug": slug})],
                             capture_output=True, text=True, timeout=90, cwd=os.path.expanduser("~"))
    except (OSError, subprocess.TimeoutExpired) as problem:
        stop(f"GBrain could not be read ({problem})")
    start = re.search(r"^\[(?=\s*[\]{])", run.stdout, re.M)
    if run.returncode or not start:
        stop(f"GBrain could not be read for {source}:{slug}: {(run.stderr or run.stdout).strip()[-300:]}")
    return json.JSONDecoder().raw_decode(run.stdout[start.start():])[0]


class Library:
    def __init__(self):
        self.rules = doc_check()
        self.sources = self.rules.SourceMap.load()
        if not self.sources.enabled:
            stop("mb-doc-check.sources was not found or is empty")
        self.pages = {}
        for source, root in self.sources.by_id.items():
            for path in self.rules.scan_tree(root)[0]:
                self.pages[(source, self.rules.slugify_path(os.path.relpath(path, root)))] = path

    def find(self, name):
        if self.rules.ID_RE.match(name):
            held = [p for p, path in self.pages.items() if self.rules.read_id(self.rules.read_bytes(path)) == name]
            if len(held) != 1:
                stop(f"{len(held)} documents carry the doc-id {name}")
            return held[0]
        m = re.match(r"^([a-z0-9][a-z0-9-]+):(?![\\/])(.+)$", name)
        if m:
            page = (m.group(1), m.group(2).lower())
        else:
            path = os.path.abspath(self.rules.win_to_wsl(name))
            page = (self.sources.source_of(path), self.sources.slug_of(path))
        if page not in self.pages:
            stop(f"no such document in the documentation repositories: {name}")
        return page

    def read(self, page):
        """(links {page: kind}, topics, links not saved yet) of one document, from the file."""
        with open(self.pages[page], encoding="utf-8", errors="replace") as f:
            text = CODE.sub("", f.read())
        links, topics, unsaved, heading = {}, [], [], ""
        for line in text.split("\n"):
            if line.startswith("#"):
                heading = line.lstrip("#").strip().lower()
                continue
            depends = heading == "depends on" or re.match(r"^\s*[-*]\s+\*\*Depends on:?\*\*", line)
            kind = "uses" if depends else "mentions"
            label = re.match(r"^\s*[-*]\s+\*\*([^*:]+):?\*\*", line) if heading == "links" else None
            if label:
                word = label.group(1).strip().lower()
                if word == "topics":
                    topics = [t.strip(" .") for t in line.split("**", 2)[2].split(";") if t.strip(" .")]
                    continue
                kind = word if word in KINDS else "mentions"
            for source, slug in STORED.findall(line):
                target = (source, slug.strip().lower())
                if target != page and (links.get(target, "mentions") == "mentions"):
                    links[target] = kind
            unsaved += [(u, kind) for u in UNSAVED.findall(line)]
        return links, topics, unsaved


def name(page):
    return f"{page[0]}:{page[1]}"


def report(library, page, kind):
    links, topics, unsaved = library.read(page)
    with ThreadPoolExecutor(2) as pool:
        held = pool.submit(gbrain, page[0], "get_links", page[1])
        back = pool.submit(gbrain, page[0], "get_backlinks", page[1])
        held = {(x["to_source_id"], x["to_slug"].lower()) for x in held.result() if x["from_source_id"] == page[0]}
        back = {(x["from_source_id"], x["from_slug"].lower()) for x in back.result() if x["to_source_id"] == page[0]}
    out = [f"\n== {name(page)}", f"   file: {library.pages[page]}"]
    if topics:
        out.append("   topics: " + "; ".join(topics))
    out.append("   links from it:")
    for k in KINDS + ("mentions",):
        for target in sorted(t for t, v in links.items() if v == k and kind in (None, k)):
            note = "" if target in library.pages else "   [NO SUCH DOCUMENT]"
            note += "" if target in held else "   [not in GBrain yet]"
            out.append(f"     {k:<10} {name(target)}{note}")
    for target, k in unsaved:
        if kind in (None, k):
            out.append(f"     {k:<10} {target}   [typed, not saved yet]")
    out.append("   links to it:")
    for source in sorted(back - {page}):
        k = library.read(source)[0].get(page) if source in library.pages else None
        if kind in (None, k or "mentions"):
            out.append(f"     {k or 'mentions':<10} {name(source)}" + ("" if k else "   [no longer in the file]"))
    return "\n".join(out), [t for t, v in links.items() if kind in (None, v) and t in library.pages]


def register_use(library):
    """{feature number: {project: [(part, mark)]}} from the feature register, the one home of this fact."""
    if REGISTER not in library.pages:
        stop("the feature register was not found: " + name(REGISTER))
    with open(library.pages[REGISTER], encoding="utf-8") as f:
        lines = f.read().split("\n")
    use, columns = {}, []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if cells and cells[0].startswith("No."):
            columns = cells
            continue
        number = re.match(r"^f-(\d{3})(\.\d+)?", cells[0]) if cells else None
        for column, mark in zip(columns, cells) if number else ():
            if re.match(r"^mb-\d", column) and mark:
                if mark not in ("✔", "A"):
                    stop(f"the feature register holds a mark that is not ✔ or A: {cells[0]}, {column}, {mark}")
                use.setdefault(number[1], {}).setdefault(column, []).append((number[2] or "", mark))
    if not use:
        stop("the feature register could not be read: no feature with a project was found")
    return use


def used_by(library, page):
    """What uses a document: {projects: {project: [reasons]}, steps, features, shared}, from the files."""
    use = register_use(library)
    projects, steps, features, shared = {}, {}, {}, {}
    everyone = sorted({p for row in use.values() for p in row})
    own = FEATURE.match(page[1]) if page[0] == "default" else None
    for project, parts in sorted(use.get(own[1], {}).items()) if own else ():
        whole = "" if [p for p, _m in parts] == [""] else " parts " + ", ".join(f"f-{own[1]}{p}" for p, _m in parts if p)
        adapts = " (adapts it)" if any(m == "A" for _p, m in parts) else ""
        projects[project] = [f"the register: uses f-{own[1]}{whole}{adapts}"]
    others = [p for p in library.pages if p not in (page, REGISTER) and not RECORDS.search(p[1])]
    with ThreadPoolExecutor(8) as pool:
        kinds = pool.map(lambda p: library.read(p)[0].get(page), others)
    for source, kind in zip(others, kinds):
        if not kind:
            continue
        feature = FEATURE.match(source[1]) if source[0] == "default" else None
        if source[0].endswith(PROJECT):
            projects.setdefault(source[0][:-len(PROJECT)], []).append(f"{kind}: {source[1]}")
        elif feature:
            if not own or feature[1] != own[1]:
                features.setdefault("f-" + feature[1], set()).add(kind)
        elif source[0] == "pdlf" and source[1].startswith("app-factory/"):
            steps.setdefault(source[1].split("/")[-1].split("-")[0], set()).add(kind)
        else:
            shared[name(source)] = {kind}
    only = lambda kinds: " (mentions only)" if kinds == {"mentions"} else ""
    if not own:
        through = {}
        for feature, kinds in sorted(features.items()):
            for project in use.get(feature[2:], {}):
                through.setdefault(project, []).append(feature + only(kinds))
        for project, names in through.items():
            projects.setdefault(project, []).insert(0, "through " + ", ".join(names))
    if any(kinds != {"mentions"} for kinds in steps.values()):
        for project in everyone:
            projects.setdefault(project, []).append("through the PDLF steps, which every project runs")
    mark = lambda group: [key + only(kinds) for key, kinds in sorted(group.items())]
    return {"projects": projects, "steps": mark(steps), "features": mark(features), "shared": mark(shared)}


def used_by_report(library, page):
    found = used_by(library, page)
    out = [f"\n== {name(page)}", f"   file: {library.pages[page]}", "   used by these projects:"]
    for project, reasons in sorted(found["projects"].items()):
        out += [f"     {project}"] + [f"       {reason}" for reason in reasons]
    if not found["projects"]:
        out.append("     none: no project, feature in use or PDLF step leads to it")
    for title, key in (("features", "features"), ("PDLF steps", "steps"), ("other shared documents", "shared")):
        if found[key]:
            out.append(f"   {title} that link to it: " + ", ".join(found[key]))
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("document")
    parser.add_argument("--depth", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--kind", choices=KINDS + ("mentions",))
    parser.add_argument("--used-by", action="store_true")
    args = parser.parse_args()
    if args.used_by and (args.kind or args.depth != 1):
        parser.error("--used-by is asked on its own, without --kind or --depth")
    library = Library()
    if args.used_by:
        print(used_by_report(library, library.find(args.document)))
        return
    level, seen = [library.find(args.document)], set()
    for _ in range(args.depth):
        level = [p for p in dict.fromkeys(level) if p not in seen]
        if len(seen) + len(level) > LIMIT:
            print(f"\nSTOPPED: the next level holds {len(level)} documents, more than the limit of {LIMIT} in one run. "
                  "Use --kind, or start from one of the documents above.")
            sys.exit(3)
        seen.update(level)
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda p: report(library, p, args.kind), level))
        for text, _targets in results:
            print(text)
        level = [t for _text, targets in results for t in targets]
    print(f"\n{len(seen)} document(s) read.")


if __name__ == "__main__":
    main()
