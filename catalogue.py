#!/usr/bin/env python3
"""The catalogue: one entry for every document in every documentation repository, built from the files.

  python3 /mnt/c/mybizz/scripts/catalogue.py find WORDS [--project SLUG] [--type T] [--topic T] [--records] [--top N]
                                             WORDS / OTHER WORDS   several searches in one; --text prints the best sections
  python3 /mnt/c/mybizz/scripts/catalogue.py read "DOCUMENT > HEADING" ["DOCUMENT > 20-45"] ...   the text, with line numbers
  python3 /mnt/c/mybizz/scripts/catalogue.py show DOCUMENT           its entry: headings with lines, links both ways
  python3 /mnt/c/mybizz/scripts/catalogue.py show DOCUMENT --used-by   also the projects that use it
  python3 /mnt/c/mybizz/scripts/catalogue.py list [--topic T] [--type T] [--project SLUG]
  python3 /mnt/c/mybizz/scripts/catalogue.py prove                   count the catalogue against the disk
  python3 /mnt/c/mybizz/scripts/catalogue.py gaps                    documents without topics or links, links to nothing

DOCUMENT is a path (C:\\... or /mnt/c/...), source-id:page-name, or a doc-id (mb-xxxxxxxx).

Every run looks at the disk first and reads again whatever changed, so an answer is never older than the files. What was
read is kept in the temporary folder, only for speed; it can be deleted at any time and nothing is lost.
find searches titles, headings, topics and text. It adds the documents' words for everyday words, from the table of
spec-search-lexicon. Records (sessions, outputs, planned work) and templates are left out unless --records is given.
The entries come from the files alone; GBrain is not asked. Read-only: it changes no document.
Exit code of prove: 0 when every document is counted once and every heading is where the catalogue says, else 1."""
import argparse, collections, importlib.util, json, math, os, re, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(os.environ.get("TMPDIR") or "/tmp/claude-%d" % os.getuid(), "mybizz-catalogue.json")
FORM = 4                                            # raised when the form of an entry changes
LEXICON = "/mnt/c/dev/project-library-global/specifications-global/spec-search-lexicon.md"
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
WORD = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
ROOM = 20000                                        # characters of text one find prints; more would not reach the agent whole
QUIET = ("record", "template")
RULING = ("policy", "specification", "standard", "security-rule", "decision", "feature")      # these say what must be obeyed
SMALL = set("a an and are as at be by can do does for from has have how i if in is it its may me must my not of on or our "
            "shall should so that the their then there they this to was we what when where which who why will with you".split())


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def stop(message):
    sys.exit("catalogue: " + message)


def headings_of(text):
    """[(line, level, words)] of a document. Headings inside a code block are text, not headings."""
    out, fence, lines = [], None, text.split("\n")
    start = 0
    if lines and lines[0].strip("\ufeff\r ") == "---":
        start = next((n + 1 for n, x in enumerate(lines[1:], 1) if x.strip() == "---"), 0)
    for number, line in enumerate(lines[start:], start + 1):
        mark = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if mark and fence is None:
            fence = mark[1]
        elif mark and mark[1][0] == fence[0] and len(mark[1]) >= len(fence) and not mark[2].strip():
            fence = None
        elif fence is None and (h := HEADING.match(line.rstrip("\r"))):
            out.append((number, len(h[1]), h[2]))
    return out


def root_of(word):
    for end, put in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", "e"), ("s", "")):
        if word.endswith(end) and len(word) - len(end) >= 3 and not (end == "s" and word.endswith("ss")):
            word = word[:-len(end)] + put
            break
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    return word[:-1] if len(word) > 4 and word[-1] == word[-2] else word          # cancelled and cancel are one word


def words_of(text):
    out = []
    for word in WORD.findall(text.lower()):
        parts = [p for p in re.split(r"[-_.]", word) if p]
        out += [root_of(p) for p in parts if p not in SMALL]
        if len(parts) > 1:
            out.append(word)
    return out


def print_lines(path, first, last):
    with open(path, encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f, 1):
            if first <= number <= last and line.strip():
                print(f"         {number}| {line.rstrip()}")


def read(addresses):
    """Prints passages. A path is opened as it is; only another name of a document needs the catalogue."""
    catalogue, room = None, ROOM
    for address in addresses:
        name, _mark, place = (x.strip() for x in address.partition(" > "))
        path = re.sub(r"^([A-Za-z]):[\\/]", lambda m: f"/mnt/{m[1].lower()}/", name).replace("\\", "/")
        if not path.startswith("/"):
            catalogue = catalogue or Catalogue()
            path = catalogue.find_document(name)
        print(f"\n===== {path}" + (f" > {place}" if place else ""))
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            print("         NO SUCH DOCUMENT")
            continue
        lines, heads = text.split("\n"), headings_of(text)
        numbers = re.match(r"^(\d+)(?:-(\d+))?$", place)
        spans = [(int(numbers[1]), int(numbers[2] or numbers[1]))] if numbers else [] if place else [(1, len(lines))]
        for n, (at, level, words) in enumerate(heads):
            if place and not numbers and words.strip().lower() == place.lstrip("#").strip().lower():
                spans.append((at, next((a - 1 for a, l, _w in heads[n + 1:] if l <= level), len(lines))))
        if not spans:
            print("         NO SUCH HEADING. It has: " + "; ".join(f"{w} ({a})" for a, _l, w in heads))
        for first, last in spans:
            end = first - 1
            for number in range(first, min(last, len(lines)) + 1):
                room -= len(lines[number - 1]) + 14 if lines[number - 1].strip() else 0
                if room < 0:
                    break
                end = number
            print_lines(path, first, end)
            if end < min(last, len(lines)):
                print(f"         [cut for length: ask again for lines {end + 1} to {min(last, len(lines))}]")


class Catalogue:
    def __init__(self):
        self.links = load("map-links")
        self.rules = self.links.doc_check()
        scan, roots = self.rules.scan_tree, list(self.rules.SourceMap.load().by_id.values())
        with ThreadPoolExecutor(len(roots) or 1) as pool:
            scanned = dict(zip(roots, pool.map(lambda root: self.scan(scan, root), roots)))
        self.rules.scan_tree = lambda root: (scanned[root], [])
        self.links.doc_check = lambda: self.rules
        self.library = self.links.Library()
        self.path_page = {path: page for page, path in self.library.pages.items()}
        self.read_again = 0
        self.entries = self.refresh()

    def scan(self, scan, root):
        """The live documents of a repository: scan_tree of mb-doc-check, run on many folders at once."""
        found, tasks = [], []
        skip = lambda folder: (self.rules._skip_dir_name(os.path.basename(folder)) or os.path.basename(folder).lower() == self.rules.OBSOLETE
                               or os.path.exists(folder + "/anvil.yaml"))

        def open_folder(folder):
            with os.scandir(folder) as entries:
                rows = [(x.name, x.path, x.is_dir()) for x in entries]
            return ([p for n, p, d in rows if not d and n.lower().endswith(".md") and not n.startswith(".") and not n.lower().startswith("tmp-")],
                    [p for _n, p, d in rows if d and not os.path.islink(p) and not skip(p)])
        level = [root]
        with ThreadPoolExecutor(24) as pool:
            for _ in range(2):
                results = list(pool.map(open_folder, level))
                found += [p for files, _folders in results for p in files]
                level = [p for _files, folders in results for p in folders]
            tasks = list(pool.map(lambda folder: scan(folder)[0], level))
        return sorted(found + [p for files in tasks for p in files])

    def refresh(self):
        try:
            with open(STORE, encoding="utf-8") as f:
                kept = json.load(f)
            kept = kept["entries"] if kept.get("form") == FORM else {}
        except (OSError, ValueError, KeyError):
            kept = {}
        paths = sorted(self.path_page)
        with ThreadPoolExecutor(16) as pool:
            marks = dict(zip(paths, pool.map(self.mark, paths)))
            stale = [p for p in paths if p not in kept or kept[p]["mark"] != marks[p]]
            fresh = dict(zip(stale, pool.map(self.entry, stale)))
        for path, entry in fresh.items():
            entry["mark"] = marks[path]
        self.read_again = len(stale)
        entries = {p: fresh.get(p) or kept[p] for p in paths}
        if stale or len(kept) != len(entries):
            os.makedirs(os.path.dirname(STORE), exist_ok=True)
            draft = STORE + ".%d" % os.getpid()
            with open(draft, "w", encoding="utf-8") as f:
                json.dump({"form": FORM, "entries": entries}, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(draft, STORE)
        return entries

    @staticmethod
    def mark(path):
        s = os.stat(path)
        return [s.st_mtime_ns, s.st_size]

    def entry(self, path):
        raw = self.rules.read_bytes(path)
        text = raw.decode("utf-8", "replace")
        page = self.path_page[path]
        links, topics, _unsaved = self.library.read(page)
        title = re.search(r"^title:\s*[\"']?(.*?)[\"']?\s*$", text[:3000], re.M)
        heads = headings_of(text)
        lines = text.split("\n")
        bounds = [(1, 0, "")] + heads
        counts = []
        for n, (at, _level, _words) in enumerate(bounds):
            end = bounds[n + 1][0] - 1 if n + 1 < len(bounds) else len(lines)
            body = self.links.STORED.sub(" ", " ".join(lines[at - 1 if n else 0:end])) if _words.lower() != "links" else ""
            body = re.sub(r"\(?[A-Z]:/[^)\s]*\)?", " ", body)
            counts.append(dict(collections.Counter(words_of(body))))
        return {"id": self.rules.read_id(raw) or "", "title": title[1] if title else os.path.basename(path)[:-3],
                "type": self.rules.type_of("/".join(page)), "topics": topics, "headings": heads, "words": counts,
                "links": [[t[0], t[1], kind] for t, kind in links.items()], "lines": len(lines)}

    def find_document(self, name):
        if self.rules.ID_RE.match(name):
            held = [p for p, e in self.entries.items() if e["id"] == name]
            if len(held) != 1:
                stop(f"{len(held)} documents carry the doc-id {name}")
            return held[0]
        return self.library.pages[self.library.find(name)]

    def chosen(self, args):
        for path, e in self.entries.items():
            source = self.path_page[path][0]
            if args.type and e["type"] not in args.type:
                continue
            if args.topic and not set(args.topic) & set(e["topics"]):
                continue
            if not args.type and e["type"] in QUIET and not args.records:
                continue
            if args.project and source.endswith("-project-library") and source != args.project + "-project-library":
                continue
            yield path, e

    def lexicon(self):
        table = {}
        try:
            with open(LEXICON, encoding="utf-8") as f:
                part = f.read().split("\n## The words", 1)[1].split("\n## ", 1)[0]
        except (OSError, IndexError):
            return table
        for row in part.split("\n"):
            cells = [c.strip(" `") for c in row.strip().strip("|").split("|")]
            if row.startswith("|") and len(cells) == 2 and not set(cells[0]) <= set("- "):
                for said in cells[0].split(","):
                    table[said.strip().lower()] = [w.strip(" `") for w in cells[1].split(";")]
        return table

    def find(self, args):
        shown, searches = set(), " ".join(args.words).split(" / ")
        for asked in searches:
            print(f"\n===== {asked}")
            self.room = ROOM // len(searches)
            self.search(asked, args, shown)

    def passages(self, path, found, shown, most=45):
        """The text of the two best sections of a document, with its line numbers."""
        e = self.entries[path]
        for n in [n for _s, n, _h in found if n][:2]:
            if (path, n) in shown:
                continue
            shown.add((path, n))
            first = e["headings"][n - 1][0]
            last = e["headings"][n][0] - 1 if n < len(e["headings"]) else e["lines"]
            end = min(last, first + most - 1)
            with open(path, encoding="utf-8", errors="replace") as f:
                size = sum(len(line) + 14 for line in f.read().split("\n")[first - 1:end] if line.strip())
            if size > self.room:
                print(f"         [not printed, for length: lines {first} to {last}]")
                continue
            self.room -= size
            print_lines(path, first, end)
            if last > end:
                print(f"         [cut: the section goes on to line {last}]")

    def search(self, asked, args, shown):
        wanted, everyday = {w: 1.0 for w in words_of(asked)}, set()
        plain, added = " " + " ".join(root_of(w) for w in WORD.findall(asked.lower())) + " ", []
        for said, used in self.lexicon().items():
            if " " + " ".join(root_of(w) for w in WORD.findall(said)) + " " in plain:
                everyday |= set(words_of(said)) - {w for phrase in used for w in words_of(phrase)}
                for phrase in used:
                    added.append(phrase)
                    for w in words_of(phrase):
                        wanted.setdefault(w, 1.0)
        wanted = {w: 0.3 if w in everyday else v for w, v in wanted.items()}
        if not wanted:
            stop("no word to search for")
        documents = list(self.chosen(args))
        held, sections, length = collections.Counter(), [], 0
        for path, e in documents:
            named = collections.Counter(words_of(e["title"] + " " + os.path.basename(path)[:-3]))
            topics = set(words_of(" ".join(e["topics"])))
            seen = set()
            for n, counts in enumerate(e["words"]):
                size = sum(counts.values())
                length += size
                hit = {w: counts[w] for w in wanted if w in counts}
                seen |= set(hit)
                if hit:
                    head = set(words_of(e["headings"][n - 1][2])) if n else set()
                    sections.append((path, n, hit, size, head))
            for w in wanted:
                if w in seen or w in named or w in topics:
                    held[w] += 1
        average = max(1, length / max(1, sum(len(e["words"]) for _p, e in documents)))
        worth = {w: weight * math.log(1 + (len(documents) - held[w] + 0.5) / (held[w] + 0.5)) for w, weight in wanted.items()}
        best = collections.defaultdict(list)
        for path, n, hit, size, head in sections:
            score = sum(worth[w] * (c * 2.2 / (c + 1.2 * (0.25 + 0.75 * size / average)) + (1.5 if w in head else 0)) for w, c in hit.items())
            best[path].append((score * (0.5 + 0.5 * sum(wanted[w] for w in hit) / sum(wanted.values())), n, set(hit)))
        ranked = []
        for path, e in documents:
            named = set(words_of(e["title"] + " " + os.path.basename(path)[:-3])) | set(words_of(" ".join(e["topics"])))
            own = sum(worth[w] * 2 for w in wanted if w in named)
            found = sorted(best.get(path, []), key=lambda x: -x[0])[:4]
            if own or found:
                rule = 1.3 if e["type"] in RULING else 1.0
                ranked.append((rule * (own + sum(s / (k + 1) for k, (s, _n, _h) in enumerate(found))), path, e, found))
        ranked.sort(key=lambda x: (-x[0], x[1]))
        none = sorted(w for w in wanted if not held[w])
        print(f"{len(ranked)} of {len(documents)} documents hold a word of the search." +
              (f" Also searched, from the word list: {', '.join(added)}." if added else ""))
        if none:
            print("In no document: " + ", ".join(none))
        for score, path, e, found in ranked[:args.top]:
            print(f"\n{score:5.1f}  {path}  [{e['type']}]" + (f"  topics: {'; '.join(e['topics'])}" if e["topics"] else ""))
            for _s, n, hit in found:
                at, title = (e["headings"][n - 1][0], e["headings"][n - 1][2]) if n else (1, "(before the first heading)")
                print(f"         {at}: {title}   ({', '.join(sorted(hit))})")
            if args.text:
                self.passages(path, found, shown)

    def show(self, args):
        path = self.find_document(args.document)
        e, page = self.entries[path], self.path_page[path]
        print(f"{e['title']}\n   file: {path}\n   doc-id: {e['id'] or 'none'}   type: {e['type']}   lines: {e['lines']}")
        print("   topics: " + ("; ".join(e["topics"]) or "none"))
        print("   headings:")
        for at, level, words in e["headings"]:
            print(f"     {at}: {'#' * level} {words}")
        print("   links from it:")
        for source, slug, kind in sorted(e["links"], key=lambda x: (x[2] == "mentions", x[2], x[1])):
            there = self.library.pages.get((source, slug))
            print(f"     {kind:<10} {there or source + ':' + slug + '   [NO SUCH DOCUMENT]'}")
        print("   links to it:")
        for other, o in self.entries.items():
            for source, slug, kind in o["links"]:
                if (source, slug) == page:
                    print(f"     {kind:<10} {other}")
        if args.used_by:
            self.library.read = lambda p: ({(s, g): k for s, g, k in self.entries[self.library.pages[p]]["links"]}, [], [])
            print(self.links.used_by_report(self.library, page))

    def listing(self, args):
        rows = sorted(self.chosen(args), key=lambda x: ("; ".join(x[1]["topics"]), x[0]))
        groups = collections.defaultdict(list)
        for path, e in rows:
            for topic in (e["topics"] or ["(no topic)"]):
                if not args.topic or topic in args.topic:
                    groups[topic].append((path, e))
        for topic, members in sorted(groups.items()):
            print(f"\n== {topic}: {len(members)}")
            for path, e in members:
                print(f"   {path}  [{e['type']}]  {e['title']}")

    def prove(self):
        """Counts by a walk of its own, which leaves nothing out without naming the reason."""
        faults, reasons, live = [], collections.Counter(), set()
        for root in self.library.sources.by_id.values():
            for folder, names, files in os.walk(root):
                inner = os.path.relpath(folder, root).split(os.sep)
                names[:] = [d for d in names if d not in self.rules.PRUNE_DIRS]
                app = any(os.path.exists(os.path.join(root, *inner[:n + 1], "anvil.yaml")) for n in range(len(inner)))
                for name in files:
                    if not name.lower().endswith(".md"):
                        continue
                    low = [p.lower() for p in inner if p != "."]
                    why = ("in a hidden folder" if any(p.startswith(".") for p in low) or name.startswith(".") else
                           "obsolete" if self.rules.OBSOLETE in low else
                           "in a folder no program reads (%s)" % ", ".join(sorted(self.rules.TREATMENT_DIRS))
                           if set(low) & self.rules.TREATMENT_DIRS else
                           "temporary (tmp-)" if name.lower().startswith("tmp-") or any(p.startswith("tmp-") for p in low) else
                           "inside an app" if app else "")
                    if why:
                        reasons[why] += 1
                    else:
                        live.add(os.path.join(folder, name))
        missing, extra = live - set(self.entries), set(self.entries) - live
        faults += ["not in the catalogue: " + p for p in sorted(missing)] + ["not on the disk: " + p for p in sorted(extra)]
        ids = collections.Counter(e["id"] for e in self.entries.values() if e["id"])
        faults += [f"doc-id {i} is carried by {n} documents" for i, n in ids.items() if n > 1]

        def compare(path):
            with open(path, encoding="utf-8", errors="replace", newline="") as f:
                lines = f.read().split("\n")
            return [f"{path}, line {at}: the heading '{words}' is not there" for at, level, words in self.entries[path]["headings"]
                    if at > len(lines) or not re.match(r"^#{%d}\s" % level, lines[at - 1]) or words not in lines[at - 1]]
        with ThreadPoolExecutor(16) as pool:
            for found in pool.map(compare, [p for p in self.entries if p in live]):
                faults += found
        print(f"In the catalogue: {len(self.entries)}. On the disk: {len(live)}. Headings checked in their documents: "
              f"{sum(len(e['headings']) for e in self.entries.values())}.")
        print("Without a doc-id: %d." % sum(1 for e in self.entries.values() if not e["id"]))
        for why, n in sorted(reasons.items()):
            print(f"Left out on purpose: {n}, {why}.")
        for fault in faults:
            print("FAULT  " + fault)
        print("PROVED: every document is counted once." if not faults else f"NOT PROVED: {len(faults)} faults.")
        return 1 if faults else 0

    def gaps(self):
        needs, nowhere, alone = [], [], []
        reached = {(s, g) for e in self.entries.values() for s, g, _k in e["links"]}
        for path, e in self.entries.items():
            page = self.path_page[path]
            nowhere += [f"{path} -> {s}:{g}" for s, g, _k in e["links"] if (s, g) not in self.library.pages]
            if self.rules.NO_LINKS_SECTION.search("/".join((page[0], os.path.relpath(path, self.library.sources.by_id[page[0]])))):
                continue
            if not e["topics"]:
                needs.append(path)
            if page not in reached:
                alone.append(path)
        for title, rows in (("No topic, and its kind of document needs one", needs), ("A link to a document that does not exist", nowhere),
                            ("No other document links to it", alone)):
            print(f"\n== {title}: {len(rows)}")
            print("\n".join("   " + r for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    find, listing = commands.add_parser("find"), commands.add_parser("list")
    find.add_argument("words", nargs="+")
    find.add_argument("--top", type=int, default=10)
    find.add_argument("--text", action="store_true", help="also prints the best section of each document")
    for p in (find, listing):
        p.add_argument("--project", help="leaves out the libraries of the other projects")
        p.add_argument("--type", action="append")
        p.add_argument("--topic", action="append")
        p.add_argument("--records", action="store_true")
    show = commands.add_parser("show")
    show.add_argument("document")
    show.add_argument("--used-by", action="store_true")
    commands.add_parser("read").add_argument("addresses", nargs="+")
    commands.add_parser("prove")
    commands.add_parser("gaps")
    args = parser.parse_args()
    if args.command == "read":
        return read(args.addresses)
    catalogue = Catalogue()
    if args.command == "prove":
        sys.exit(catalogue.prove())
    {"find": lambda: catalogue.find(args), "show": lambda: catalogue.show(args), "list": lambda: catalogue.listing(args),
     "gaps": catalogue.gaps}[args.command]()


if __name__ == "__main__":
    main()
