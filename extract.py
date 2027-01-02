#!/usr/bin/env python3
"""Writes an extract from a list of addresses, and compares an extract with its sources, word for word.

  python3 /mnt/c/mybizz/scripts/extract.py make LIST EXTRACT     copy every passage of LIST from its source into EXTRACT
  python3 /mnt/c/mybizz/scripts/extract.py add LIST EXTRACT      the same, added to an extract that exists
  python3 /mnt/c/mybizz/scripts/extract.py check EXTRACT         compare every passage with its source, as it is now
  python3 /mnt/c/mybizz/scripts/extract.py saved PROJECT WORDS / OTHER WORDS     the saved extracts of every application on these words
  python3 /mnt/c/mybizz/scripts/extract.py copy SAVED EXTRACT    a saved extract, into the folder of this step

Extracts are saved in the project library, pdlf-outputs/{step}/librarian/ (for a ticket pdlf-outputs/e35/librarian/{ticket}/), and their names end with -extract.md. saved looks
in every step of PROJECT and then of every other application. Of another application it gives only what was copied from shared
documents, never what belongs to that application alone; copy does the same. saved compares each passage with its source and says which still stand and where; one that does not is never used.
copy takes over the passages that still stand and names those that do not: they are fetched from their source with add.

Each file is small and holds one subject, so that an agent opens only what its piece of work needs: make refuses a file of
more than 30,000 characters. Its name says what is in it: {slug}-{step folder}-{run}-{subject}-extract.md, and for a ticket
{slug}-{step folder}-{run}-{ticket}-{subject}-extract.md.

LIST is a YAML file. The Librarian names the passages; this program copies them, so no rule passes through an agent's words:
  request: ...                          the work and its output, or the question
  passages:
    - from: C:\\...\\document.md          or /mnt/c/...
      heading: 1.6 Reschedule and cancel    the words of the heading, without #; the section with its subsections
      lines: 60-64                      only these lines of the file. One of the two is enough: the program adds the heading
      why: ...                          what it governs in this work
  conflicts:   [{between: [ADDRESS, ADDRESS], what: ..}]       ADDRESS is a file, or "file > heading"
  outdated:    [{document: ADDRESS, what: ..}]
  left_out:    [{document: ADDRESS, why: ..}]                  considered, and why it does not govern
  no_source:   [{question: .., looked: [..]}]                  what no document answers, and where it was looked for
A list holds at least one passage or one no_source.
check refuses a passage that differs from its source by one character, an address that does not exist, a text that this
program did not write, and an extract without an answer. Exit code 0: right. 1: refused, with every reason. 2: could not run."""
import argparse, glob, importlib.util, os, re, sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
PLACES = ("/mnt/c/dev/", "/mnt/c/pdlf/", "/mnt/c/mybizz/", "/mnt/c/data-mybizz-mgt/")
PASSAGE = re.compile(r"^### (\d+)\. (.+?)\n\nLines (\d+) to (\d+)\. (.*?)\n\n(~{4,})\n(.*?)\n\6\n", re.M | re.S)
NOTES = (("conflicts", "Conflicts"), ("outdated", "Out of date"), ("left_out", "Considered and left out"), ("no_source", "No source"),
         ("unquoted", "On the reading list and not quoted"))


ONE_FILE = 30_000                                          # characters: about 8,000 tokens, which one opening gives whole


class Refused(Exception):
    pass


def catalogue():
    spec = importlib.util.spec_from_file_location("catalogue", os.path.join(HERE, "catalogue.py"))
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


headings_of = catalogue().headings_of


def disk(path):
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", path.strip())
    return f"/mnt/{m[1].lower()}/" + m[2].replace("\\", "/") if m else path.strip()


DEV = "/mnt/c/dev"
HOME = re.compile(r"/pdlf-outputs/[^/]+/librarian/")      # where extracts are saved, in every step of a project


def library(project):
    return f"{DEV}/dev-{project}/{project}-project-library"


def owner(address):
    """The project whose own folder holds this document, or None for a shared document."""
    m = re.match(re.escape(DEV) + r"/dev-([a-z0-9-]+)/", disk(address))
    return m[1] if m and os.path.isdir(library(m[1])) else None


def usable(address, project):
    return project is None or owner(address) in (None, project)


def windows(path):
    return path[5].upper() + ":\\" + path[7:].replace("/", "\\")


# At a save, mb-doc-check turns a document's path in running text into a link, and leaves code alone. An extract must stay as it
# was written, so every path outside a passage is written as code.
IN_TEXT = re.compile(r"(?<![\w`])(?:[A-Z]:\\[^`\n]*?\.\w+(?![\w\\])|[\w.~-]*/[\w./{}-]*\.md\b)")
AS_CODE = re.compile(r"`([^`\n]*?[\\/][^`\n]*?\.\w+)`")
FRONT = re.compile(r"\A---\n.*?\n---\n\n?", re.S)              # written at the save


def coded(line):
    return IN_TEXT.sub(lambda m: f"`{m[0]}`", line)


def bare(line):
    return AS_CODE.sub(r"\1", line)


def source(address):
    """(path, lines) of a document an extract may quote."""
    path = os.path.realpath(disk(address))
    if not path.startswith(PLACES):
        raise Refused(f"{address}: not in a Mybizz folder")
    if "/obsolete/" in path or re.search(r"/\.env|/access-info/|/credentials/", path):
        raise Refused(f"{address}: this place is never a source")
    if HOME.search(path):
        raise Refused(f"{address}: a saved extract is a copy, never a source; name the document it was copied from")
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return path, f.read().replace("\r\n", "\n").split("\n")
    except (OSError, UnicodeDecodeError):
        raise Refused(f"{address}: no such document, or not a text")


def plain(words):
    return re.sub(r"\s+", " ", words.strip().lstrip("#").strip()).lower()


def section(path, lines, heading, inside=None):
    """[(first, last)] of the sections with this heading. The last line is the last one that holds text."""
    heads, found = headings_of("\n".join(lines)), []
    for n, (at, level, words) in enumerate(heads):
        if plain(words) != plain(heading):
            continue
        end = next((a - 1 for a, l, _w in heads[n + 1:] if l <= level), len(lines))
        while end > at and not lines[end - 1].strip():
            end -= 1
        if inside is None or at <= inside[0] and inside[1] <= end:
            found.append((at, end))
    if not found:
        near = [w for _a, _l, w in heads if plain(heading) in plain(w) or plain(w) in plain(heading)][:5]
        where = f" that holds lines {inside[0]} to {inside[1]}" if inside else ""
        raise Refused(f"{path}: no heading '{heading}'{where}" + (f"; it has: {'; '.join(near)}" if near else ""))
    return found


def heading_over(lines, inside):
    """The heading of the smallest section that holds these lines, or None."""
    heads, best = headings_of("\n".join(lines)), None
    for n, (at, level, words) in enumerate(heads):
        end = next((a - 1 for a, l, _w in heads[n + 1:] if l <= level), len(lines))
        if at <= inside[0] and inside[1] <= end:
            best = words
    return best


def address(text):
    """A file, or 'file > heading', that exists. Returned in its one form."""
    file, _mark, heading = str(text).partition(" > ")
    path, lines = source(file)
    if heading:
        section(path, lines, heading)
    return windows(path) + (" > " + heading.strip() if heading else "")


def one_line(text, what):
    text = re.sub(r"\[([^\[\]]*)\]\([^()]*\)", r"\1", str(text or ""))           # a link becomes its words
    text = re.sub(r"\s+", " ", re.sub(r"\[\[+|\]\]+|`", "", text)).strip()
    text = re.sub(r"/mnt/([a-z])/[^\s`]*", lambda m: windows(m[0]), text)
    if not text:
        raise Refused(f"{what} is missing")
    return text


def cut_in_code(lines, first, last):
    """True when a code block opens in these lines and is not closed in them."""
    fence, opened = None, 0
    for number, line in enumerate(lines[:last], 1):
        mark = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if mark and fence is None:
            fence, opened = mark[1], number
        elif mark and mark[1][0] == fence[0] and len(mark[1]) >= len(fence) and not mark[2].strip():
            fence = None
    return fence is not None and opened >= first


def passage(row):
    path, lines = source(one_line(row.get("from"), "'from' of a passage"))
    why = one_line(row.get("why"), f"{path}: 'why'")
    heading, wanted = row.get("heading"), row.get("lines")
    inside = None
    if wanted is not None:
        m = re.match(r"^(\d+)(?:\s*-\s*(\d+))?$", str(wanted).strip())
        if not m or not 1 <= int(m[1]) <= int(m[2] or m[1]) <= len(lines):
            raise Refused(f"{path}: lines '{wanted}' are not in the file")
        inside = (int(m[1]), int(m[2] or m[1]))
    if heading is None and inside is None:
        raise Refused(f"{path}: give the heading, the lines, or both")
    if heading is None and path.endswith(".md"):
        heading = heading_over(lines, inside)
    if heading is None:
        place, name = inside, windows(path)
    else:
        heading = re.sub(r"\s+", " ", str(heading)).strip().lstrip("#").strip()
        if not heading:
            raise Refused(f"{path}: 'heading' is missing")
        found = section(path, lines, heading, inside)
        if len(found) > 1:
            raise Refused(f"{path}: {len(found)} sections are called '{heading}', at lines "
                          f"{', '.join(str(a) for a, _e in found)}; give the lines")
        place, name = inside or found[0], windows(path) + " > " + heading
    text = "\n".join(lines[place[0] - 1:place[1]])
    if not text.strip():
        raise Refused(f"{path}: lines {place[0]} to {place[1]} are empty")
    if inside and path.endswith(".md") and cut_in_code(lines, *place):
        raise Refused(f"{path}: lines {place[0]} to {place[1]} stop inside a code block; end them after it closes")
    return {"name": name, "first": place[0], "last": place[1], "why": why, "text": text}


def notes_of(data):
    out = {key: [] for key, _t in NOTES}
    for row in data.get("conflicts") or []:
        ends = [address(a) for a in row.get("between") or []]
        if len(ends) < 2:
            raise Refused("a conflict names at least two addresses under 'between'")
        out["conflicts"].append(f"- {' and '.join(ends)}: {one_line(row.get('what'), 'what of a conflict')}")
    for key, word in (("outdated", "what"), ("left_out", "why")):
        for row in data.get(key) or []:
            out[key].append(f"- {address(row.get('document'))}: {one_line(row.get(word), f'{word} of {key}')}")
    for row in data.get("no_source") or []:
        looked = "; ".join(one_line(x, "a place under 'looked'") for x in row.get("looked") or [])
        out["no_source"].append(f"- {one_line(row.get('question'), 'question of no_source')} Looked in: {one_line(looked, 'looked')}")
    return out


def write(requests, passages, notes):
    parts = ["# Extract\n", "Copied from the sources by `extract.py`. The text between the marks is the source, word for word.\n",
             "## Request\n"] + ["\n".join("- " + coded(r) for r in requests) + "\n"]
    if passages:
        parts.append("## Passages\n")
    for n, p in enumerate(passages, 1):
        longest = max([len(m) for m in re.findall(r"^\s*(~{3,})", p["text"], re.M)] + [3])
        fence = "~" * (longest + 1)
        parts.append(f"### {n}. {coded(p['name'])}\n\nLines {p['first']} to {p['last']}. {coded(p['why'])}\n\n{fence}\n{p['text']}\n{fence}\n")
    for key, title in NOTES:
        if notes[key]:
            parts.append(f"## {title}\n\n" + "\n".join(map(coded, notes[key])) + "\n")
    return "\n".join(parts)


def read(path):
    """(requests, passages, notes) of an extract that this program wrote. Any other text in it is refused."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError as problem:
        print(f"extract: {path} cannot be read: {problem.strerror}")
        sys.exit(2)
    body = FRONT.sub("", text.replace("\r\n", "\n"), count=1)
    passages = [{"name": bare(m[2]), "first": int(m[3]), "last": int(m[4]), "why": bare(m[5]), "text": m[7]} for m in PASSAGE.finditer(body)]
    rest = PASSAGE.sub("", body)
    held = {title: [bare(r) for r in re.findall(r"^- .*$", part, re.M)] for title, part in re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", rest, re.M | re.S)}
    notes = {key: held.get(title, []) for key, title in NOTES}
    requests = [r[2:] for r in held.get("Request", [])]
    if write(requests, passages, notes).strip() != body.strip():
        raise Refused("it holds text that extract.py did not write, or its form was changed")
    return requests, passages, notes


def make(args):
    try:
        with open(args.list, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as problem:
        print(f"extract: the list cannot be read: {problem}")
        return 2
    if not isinstance(data, dict):
        print("extract: the list is not in the form this program asks for (see --help)")
        return 2
    unknown = set(data) - {"request", "passages"} - {key for key, _t in NOTES if key != "unquoted"}
    faults, passages = [f"'{k}' is not a part of a list" for k in sorted(unknown)], []
    for row in data.get("passages") or []:
        try:
            passages.append(passage(row))
        except Refused as fault:
            faults.append(str(fault))
    requests, before, notes = [], [], {key: [] for key, _t in NOTES}
    try:
        requests, notes = [one_line(data.get("request"), "'request'")], notes_of(data)
        if args.command == "add":
            old, before, held = read(args.extract)
            requests = list(dict.fromkeys(old + requests))
            notes = {key: list(dict.fromkeys(held[key] + notes[key])) for key in notes}
    except Refused as fault:
        faults.append(str(fault))
    if not passages and not notes["no_source"]:
        faults.append("the list holds no passage and no 'no_source': an answer is the text, or that no source exists")
    if faults:
        print("\n".join("REFUSED  " + f for f in faults) + "\nNothing was written.")
        return 1
    joined = {(p["name"], p["first"], p["last"]): p for p in before + passages}
    return save(args, requests, list(joined.values()), notes)


def save(args, requests, passages, notes):
    text = write(requests, passages, notes)
    folder = os.path.dirname(os.path.abspath(args.extract))
    if HOME.search(folder + "/") and re.search(r"/[a-g]\d\d[a-z]?/librarian$", folder) and os.path.isdir(os.path.dirname(os.path.dirname(folder))):   # a step's folder is made when it is first needed
        os.makedirs(folder, exist_ok=True)
    if not os.path.isdir(folder):
        print(f"REFUSED  no such folder: {folder}\nNothing was written.")
        return 1
    front = None
    if os.path.isfile(args.extract):                                                  # one made again keeps its identity
        with open(args.extract, encoding="utf-8") as f:
            front = FRONT.match(f.read())
    if len(text) > ONE_FILE:
        print(f"REFUSED  the file would hold {len(text):,} characters, more than {ONE_FILE:,}: put each subject in a file of its own, "
              "or quote fewer lines\nNothing was written.")
        return 1
    with open(args.extract, "w", encoding="utf-8", newline="\n") as f:
        f.write((front[0] if front else "") + text)
    print(f"WRITTEN  {args.extract}: {len(passages)} passages, {sum(len(p['text']) for p in passages)} characters of source text")
    for n, p in enumerate(passages, 1):
        print(f"  {n}. {p['name']}, lines {p['first']} to {p['last']}: {p['why']}")
    for key, title in NOTES:
        for row in notes[key]:
            print(f"  {title}: {row[2:]}")
    return check(args)


def copy(args):
    """A saved extract of an earlier step or of another application, with what still stands of it, into this step's folder."""
    try:
        requests, passages, notes = read(args.saved)
    except Refused as fault:
        print(f"REFUSED  {fault}")
        return 1
    if os.path.exists(args.extract):
        print(f"REFUSED  it exists already: {args.extract}\nNothing was written.")
        return 1
    kept, gone, project = [], [], owner(os.path.abspath(args.extract))
    for p in passages:
        if not usable(p["name"].partition(" > ")[0], project):
            gone.append(f"NOT TAKEN  {p['name']}: it belongs to another application")
            continue
        stands, place = standing(p)
        if stands:
            first, last = map(int, re.findall(r"\d+", place))
            kept.append(dict(p, first=first, last=last))
        else:
            gone.append(f"FETCH AGAIN  {p['name']}: {place}. {p['why']}")
    if usable(os.path.abspath(args.saved), project):
        gone += [f"SEARCH AGAIN  no source was found for: {row[2:]}" for row in notes["no_source"]]
    said = {key: [row for row in notes[key] if all(usable(a, project) for a in re.findall(r"[A-Z]:\\[^>:]*?\.\w+", row))]
            for key in ("conflicts", "outdated")}
    if not kept:
        print("\n".join(gone) + "\nNothing of it still stands, so nothing was written.")
        return 1
    code = save(args, requests, kept, dict({key: [] for key, _t in NOTES}, **said))
    print("\n".join(gone))
    return code


def check(args):
    faults = []
    try:
        requests, passages, notes = read(args.extract)
        if not requests:
            faults.append("it does not name its request")
        if not passages and not notes["no_source"]:
            faults.append("it holds no passage and does not say that no source exists")
        for key in ("conflicts", "outdated", "left_out", "unquoted"):
            for row in notes[key]:
                for part in re.findall(r"[A-Z]:\\.*?\.\w+(?: > .+?)?(?= and [A-Z]:\\|: )", row) or [None]:
                    if part is None:
                        faults.append(f"{key}: no address in '{row}'")
                    else:
                        try:
                            source(part.partition(" > ")[0])
                        except Refused as fault:
                            faults.append(str(fault))
    except Refused as fault:
        print(f"REFUSED  {fault}")
        return 1
    for n, p in enumerate(passages, 1):
        try:
            file, _mark, heading = p["name"].partition(" > ")
            path, lines = source(file)
            text = "\n".join(lines[p["first"] - 1:p["last"]])
            if text != p["text"]:
                raise Refused("the source says something else at these lines; the source or the extract was changed")
            if heading:
                section(path, lines, heading, (p["first"], p["last"]))
        except Refused as fault:
            faults.append(f"passage {n}, {p['name']}: {fault}")
    print("\n".join("REFUSED  " + f for f in faults) if faults else
          f"RIGHT  {len(passages)} passages are the same as their sources, word for word; every address exists.")
    return 1 if faults else 0


def standing(p):
    """(does the passage still stand, where) of a saved passage. A text that only moved down or up its document still stands."""
    try:
        _path, lines = source(p["name"].partition(" > ")[0])
    except Refused:
        return False, "the document is gone"
    text = p["text"].split("\n")
    places = [n for n in range(1, len(lines) - len(text) + 2) if lines[n - 1:n - 1 + len(text)] == text]
    if not places:
        return False, "the document says something else now"
    first = min(places, key=lambda n: abs(n - p["first"]))
    return True, f"lines {first}-{first + len(text) - 1}"


def saved(args):
    if not re.fullmatch(r"[a-z0-9-]+", args.project):
        print("extract: PROJECT is a slug, such as mb-1-fda")
        return 2
    home = library(args.project) + "/pdlf-outputs"
    if not os.path.isdir(home):
        print(f"extract: no such project: {home}")
        return 2
    words_of = catalogue().words_of
    asked, found = [set(words_of(a)) for a in " ".join(args.words).split(" / ")], []
    others = sorted(set(glob.glob(f"{DEV}/dev-mb-*/mb-*-project-library/pdlf-outputs")) - {home})
    for path in [p for h in [home] + others for p in sorted(glob.glob(h + "/*/librarian/**/*-extract.md", recursive=True))]:
        try:
            requests, passages, notes = read(path)
        except (Refused, SystemExit):
            print(f"NOT USABLE  {path}: extract.py did not write it so, or it was changed")
            continue
        own = path.startswith(home + "/")
        if not own:
            passages = [p for p in passages if usable(p["name"].partition(" > ")[0], args.project)]
            notes = dict(notes, no_source=[])
            if not passages:
                continue
        subject = set(words_of(" ".join(requests + [p["name"].rpartition("\\")[2] + " " + p["why"] for p in passages] + notes["no_source"])))
        score = max((len(a & subject) / len(a) for a in asked if a), default=0)
        if score >= 0.5:
            found.append((score, own, path, requests, passages, notes))
    shown, files = set(), 0                                                       # a passage that two files hold is named once
    for _score, _own, path, requests, passages, notes in sorted(found, key=lambda f: (-f[0], not f[1])):
        fresh = [p for p in passages if (p["name"], p["text"]) not in shown]
        if passages and not fresh:
            continue
        files += 1
        if files > 8:
            break
        shown.update((p["name"], p["text"]) for p in fresh)
        print(f"\n{path} ({os.path.getsize(path):,} characters)\n  Asked: {'; '.join(requests)}")
        for p in fresh:
            stands, place = standing(p)
            print(f"  {'STANDS ' if stands else 'CHANGED'}  {p['name']}: {place}. {p['why']}")
        for row in notes["no_source"]:
            print(f"  SEARCH AGAIN  no source was found for: {row[2:]}")
    if not found:
        print("No saved extract on these words.")
    print("\nA saved extract does not know a document written after it: search the catalogue by name as well.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("make", "add"):
        p = commands.add_parser(name)
        p.add_argument("list")
        p.add_argument("extract")
    commands.add_parser("check").add_argument("extract")
    p = commands.add_parser("copy")
    p.add_argument("saved")
    p.add_argument("extract")
    look = commands.add_parser("saved")
    look.add_argument("project")
    look.add_argument("words", nargs="+")
    args = parser.parse_args()
    sys.exit({"check": check, "saved": saved, "copy": copy}.get(args.command, make)(args))


if __name__ == "__main__":
    main()
