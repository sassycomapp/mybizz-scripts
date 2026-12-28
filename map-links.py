#!/usr/bin/env python3
"""Follow the links of a document across every documentation repository. Read-only: it changes nothing.

  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT              links from it and links to it
  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT --depth 2    also the links of the documents it links to
  python3 /mnt/c/mybizz/scripts/map-links.py DOCUMENT --kind governs

DOCUMENT is a path (C:\\... or /mnt/c/...) or source-id:page-name.

Links from a document are read from the file itself, which is the source of truth, and each is compared with GBrain.
Links to a document come from GBrain, asked once per repository's own view so that no repository is hidden.
The kind of a link is the bold word that starts its line in the section "Links" (Governs, Uses, Built from,
Tested by, Varies); a link under the heading "Depends on", or on a line that starts with it in bold, is "uses";
any other link is "mentions".
It must run where the gbrain command works. If GBrain cannot be read it stops with an error, never with an empty list."""
import argparse, importlib.util, json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = ("governs", "uses", "built from", "tested by", "varies")
STORED = re.compile(r"\[\[\[?([a-z0-9][a-z0-9-]*):([^|\]#\n]+?)\\?(?:#[^|\]]*)?(?:\|[^\]]*)?\]\]")
UNSAVED = re.compile(r"\[\[(?!\[)([^\]:\n]+)\]\]")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
LIMIT = 60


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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("document")
    parser.add_argument("--depth", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--kind", choices=KINDS + ("mentions",))
    args = parser.parse_args()
    library = Library()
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
