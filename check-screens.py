#!/usr/bin/env python3
"""Test the screen requirements (screens.md) of a project's run against the rules that govern them. Read-only.

  python3 /mnt/c/mybizz/scripts/check-screens.py PROJECT RUN
  python3 /mnt/c/mybizz/scripts/check-screens.py mb-1-fda app1 --feature 031 --feature 048
  python3 /mnt/c/mybizz/scripts/check-screens.py mb-1-fda app1 --at "2026-12-27 21:00"    the files as Git held them then

Every rule is read from its source each time: component prefixes from spec-nomenclature section 1.6, properties and
events from the theme's component inventory, roles from the access matrix, tables from the application schema, build
order from the tickets.
  FAULT   a rule is broken. Any fault ends with exit code 1
  LOOK    a rule may be broken; whoever reviews the work answers each one from the documents
Exit code 2: the check could not run, which is never a pass."""
import argparse, collections, glob, os, re, subprocess, sys

import yaml

GLOBAL = "/mnt/c/dev/project-library-global"
THEME = "/mnt/c/dev/dev-m3-custom-theme/m3-custom-theme-project-library"
ACTS = {"Button", "IconButton", "Link", "InteractiveCard", "NavigationLink", "MenuItem", "AvatarMenu"}
CHOICES = {"Tabs", "SearchBar", "ButtonGroup"}
INPUTS = {"TextBox", "TextArea", "DropdownMenu", "DatePicker", "TimePicker", "Switch", "Checkbox", "FileLoader",
          "IconButtonMenu", "RadioGroupPanel"}
SECRET = re.compile(r"password|passphrase|secret|api[ _]?key|(?<!phrase )\bkey\b|_key\b|signing|token", re.I)
LATER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|to be (?:decided|confirmed|added|written)|\bwaits? for\b|once the theme|"
                   r"(?:left|deferred|decided) (?:for|to|in) (?:a )?later|in a later (?:step|session|run)", re.I)
PART_LATER = re.compile(r"\bbuilt (?:with|by)\b|\bwired with\b|\bticket\b", re.I)


class Files:
    """Reads files from the disk, or as Git held them at a moment."""
    def __init__(self, at):
        self.at, self.revisions = at, {}

    def repo(self, path):
        folder = os.path.dirname(path)
        while not os.path.exists(folder + "/.git"):
            folder = os.path.dirname(folder)
            if len(folder) < 6:
                raise FileNotFoundError(f"no repository holds {path}")
        return folder

    def git(self, repo, *args):
        run = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8")
        if run.returncode:
            raise FileNotFoundError(run.stderr.strip()[:200])
        return run.stdout

    def revision(self, repo):
        if repo not in self.revisions:
            self.revisions[repo] = self.git(repo, "rev-list", "-1", "--before=" + self.at, "HEAD").strip()
        return self.revisions[repo]

    def read(self, path):
        if not self.at:
            with open(path, encoding="utf-8") as f:
                return f.read()
        repo = self.repo(path)
        return self.git(repo, "show", f"{self.revision(repo)}:{os.path.relpath(path, repo)}")

    def list(self, pattern):
        if not self.at:
            return sorted(glob.glob(pattern))
        base = pattern.split("*")[0].rsplit("/", 1)[0]
        repo = self.repo(base + "/x")
        names = self.git(repo, "ls-tree", "-r", "--name-only", self.revision(repo)).split("\n")
        shape = re.compile(re.escape(pattern).replace(r"\*", "[^/]*") .replace(r"\[0\-9\]", "[0-9]") + "$")
        return sorted(f"{repo}/{n}" for n in names if shape.match(f"{repo}/{n}"))


def rows(text):
    table = [[c.strip() for c in line.strip().strip("|").split("|")] for line in text.split("\n") if line.startswith("|")]
    return table[2:]


def bare(cell):
    return cell.strip().strip("`")


class Check:
    def __init__(self, project, run, features, at):
        self.files, self.found = Files(at), collections.OrderedDict()
        library = f"/mnt/c/dev/dev-{project}/{project}-project-library"
        app = "mgmt" if project == "mb-5-mgmt" else "app1"
        inventory = yaml.safe_load(open(f"{THEME}/docs/component-inventory.yaml", encoding="utf-8"))["components"]
        self.properties, self.events, self.options = {}, {}, {}
        for name, item in inventory.items():
            short = name.split(".")[-1]
            self.properties[short] = {p["name"] for p in item["properties"]}
            self.options[short] = {p["name"]: p.get("options") for p in item["properties"]}
            self.events[short] = [e if isinstance(e, str) else e.get("name") for e in item.get("events") or []]
        names = self.files.read(f"{GLOBAL}/specifications-global/spec-nomenclature.md")
        self.prefix = {c.split(" ")[0]: p for c, p in re.findall(r"^\| ([A-Z]\w+)[^|]* \| `([a-z]+_)` \|", names, re.M)}
        if len(self.prefix) < 40 or len(self.events) < 30:
            raise ValueError("the component prefixes or the theme's inventory could not be read")
        matrix = yaml.safe_load(self.files.read(f"{library}/docs-local/design/{app}/access-matrix.yaml"))
        self.functions, self.form_scopes = matrix["server_functions"], matrix.get("forms") or {}
        self.tables = {}
        for part in re.split(r"\n(?=#{2,4} )", self.files.read(f"{library}/docs-local/application-schema.md")):
            head = re.match(r"#{2,4} [^\n]*?`?([a-z_]+)`?\s*$", part.split("\n")[0])
            if head:
                self.tables[head[1]] = part
        self.tickets = {os.path.basename(p)[:2]: self.files.read(p) for p in self.files.list(f"{library}/pdlf-tickets/{run}/[0-9]*.md")}
        self.of_form = collections.defaultdict(list)
        for number, text in sorted(self.tickets.items()):
            line = re.search(r"\*\*Forms:\*\*([^\n]*)", text)
            for form in re.findall(r"\b([a-z_]+\.[A-Z]\w+)", line[1] if line else ""):
                self.of_form[form].append(number)
        self.forms = 0
        paths = self.files.list(f"{GLOBAL}/shared-features/shared-f-*/screens.md") + self.files.list(f"{library}/features/*/screens.md")
        wanted = set(features) or {n for t in self.tickets.values() for n in re.findall(r"\bf-(\d{3})\b", t)}
        self.texts = collections.defaultdict(set)
        for path in paths:
            number = re.search(r"-f-(\d{3})", path)[1]
            if number in wanted:
                self.screens(path, shared=path.startswith(GLOBAL))
        for key, said in self.texts.items():
            if len(said) > 1:
                self.fault("one phrase key has two texts", "all", key)
        if not self.forms:
            raise ValueError("no screen was found to test")

    def note(self, level, rule, where, detail):
        self.found.setdefault((level, rule), []).append(f"{where}: {detail}")

    def fault(self, rule, where, detail):
        self.note("FAULT", rule, where, detail)

    def look(self, rule, where, detail):
        self.note("LOOK", rule, where, detail)

    def screens(self, path, shared):
        text = self.files.read(path)
        feature = re.search(r"((?:shared|mb-\d-[a-z]+)-f-\d{3}(?:-a)?)", path)[1]
        body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S).split("\n## Links")[0]
        for number, line in enumerate(body.split("\n"), 1):
            if shared and re.search(r"Mybizz-(?:FDA|CS|Subs|Ecom)|\bmb-\d-[a-z]+", line):
                self.fault("a shared file names a product", feature, line.strip()[:120])
            if shared and re.search(r"\btickets? \d", line, re.I):
                self.fault("a shared file names a ticket number", feature, line.strip()[:120])
            if LATER.search(line):
                self.fault("a note leaves work for later", feature, line.strip()[:160])
        for part in re.split(r"\n(?=## )", body)[1:]:
            sections = {int(m[1]): m[2] for m in re.finditer(r"\n### (\d)\. [^\n]*\n(.*?)(?=\n### \d\.|\Z)", part, re.S)}
            if sections:
                self.form(feature, part, sections)

    def form(self, feature, part, s):
        about = {r[0]: r[1] for r in rows(s.get(1, "")) if len(r) > 1}
        name = bare(about.get("Module path") or about.get("Page name") or part.split("\n")[0][3:])
        where = f"{feature} {name}"
        self.forms += 1
        lost = [n for n in range(1, 9) if not s.get(n, "").strip()]
        if lost:
            self.fault("a section is empty or missing", where, f"sections {lost}")
            if {2, 4, 6, 7} & set(lost):
                return
        page = "Module path" not in about                    # a page the server makes, outside Anvil's forms
        texts = {bare(r[0]): r[1] for r in rows(s[7]) if len(r) > 1}
        for key, said in texts.items():
            self.texts[key].add(said)
            if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+", key):
                self.fault("a phrase key has the wrong form", where, key)
        elements = [r for r in rows(s[2]) if len(r) >= 6]
        kinds = self.elements(where, elements, texts, page)
        self.actions(where, name, part, s, elements, kinds, page)
        self.layout(where, name, about, part, s, texts, kinds, elements, page)

    def elements(self, where, elements, texts, page):
        kinds, filled = {}, []
        for name, times in collections.Counter(bare(e[0]) for e in elements).items():
            if times > 1:
                self.fault("two elements have one name", where, name)
        for e in elements:
            name, named = bare(e[0]), [x.split(".")[-1] for x in re.findall(r"`([\w.]+)`", e[1])]
            kind = named[0] if named else e[1]
            kinds[name] = kind
            tip = bare(e[5])
            if tip != "—" and tip not in texts:
                self.fault("a tooltip has no text", where, f"{name}: {tip}")
            if "Primary action" in e[2]:
                self.fault("the reason for a component is garbled", where, f"{name}: {e[2][:80]}")
            if "(filled)" in e[1]:
                filled.append(name)
            if page:
                continue
            want = self.prefix.get(kind)
            if want and not name.startswith(want):
                self.fault("a name has the wrong prefix", where, f"{name} is a {kind}: {want}")
            if tip == "—" and set(named) & (ACTS | CHOICES | INPUTS) and "`enabled` false" not in e[1]:
                self.look("something that can be used has no tooltip", where, f"{name}: {e[1][:60]}")
            known = [n for n in named if n in self.properties]
            if tip != "—" and known and not any("tooltip" in self.properties[n] for n in known) and "RichTooltip" not in " ".join(e):
                self.fault("a tooltip cannot show: the component has no tooltip property", where, f"{name} ({known[0]})")
            style = re.match(r"(display|headline|title|body|label)-(small|medium|large)$", bare(e[3]))
            allowed = self.options.get(kind, {}).get("style") if kind in ("Text", "Heading") else None
            if style and allowed and style[1] not in allowed:
                self.fault("a text style the component does not have", where, f"{name}: {kind} has no {style[1]}")
            if kind == "TextBox" and SECRET.search(name + " " + tip) and "hide_text" not in " ".join(e):
                self.fault("a secret shows on the screen", where, name)
        for e in [] if page else elements:                    # "`Link` in a `RepeatingPanel`": the panel is an element too
            for holder in re.findall(r"\bin an? `(?:[\w.]+\.)?(\w+)`", e[1]):
                if holder not in kinds.values():
                    self.look("a container has no row of its own", where, f"{bare(e[0])} stands in a {holder}")
        if len(filled) > 1:
            self.look("more than one filled button", where, ", ".join(filled))
        return kinds

    def actions(self, where, name, part, s, elements, kinds, page):
        scopes = {r[0]: r[1] for r in rows(s[6]) if len(r) > 1}
        handled, first = " ".join(r[1] for r in rows(s[4]) if len(r) > 1), min(self.of_form.get(name, [""]))
        for r in rows(s[4]):
            if len(r) < 4:
                self.fault("an action is incomplete", where, " | ".join(r))
                continue
            for handler in re.findall(r"`([\w<>]+)`", r[1]):
                if handler in ("form_show", "form_hide", "form_refreshing_data_bindings") or "<" in handler:
                    continue
                owners = [k for k in kinds if handler.startswith(k + "_")]
                if not owners:
                    self.fault("an action belongs to no element", where, handler)
                    continue
                owner = max(owners, key=len)
                event = handler[len(owner) + 1:]
                if not page and kinds[owner] in self.events and event not in self.events[kinds[owner]]:
                    self.fault("an event the component does not have", where, f"{handler}: {kinds[owner]} has {self.events[kinds[owner]]}")
            if r[2].startswith("none"):
                continue
            for function in re.findall(r"`([a-z_]+)`", r[2]):
                if function not in self.functions:
                    self.fault("a function is not in the access matrix", where, function)
                    continue
                allowed = self.functions[function].get("scope", {})
                refused = [role for role, scope in scopes.items() if scope != "none" and allowed.get(role) == "none"]
                if refused:
                    self.look("a role on the screen may not use its function", where, f"{function}: {', '.join(refused)}")
                narrower = [role for role, scope in scopes.items() if scope == "all" and allowed.get(role) == "own"]
                wider = [role for role, scope in scopes.items() if scope == "own" and allowed.get(role) == "all"]
                if narrower or wider:
                    self.look("the screen and its function differ on whose records", where, f"{function}: {', '.join(narrower + wider)}")
                built = sorted(n for n, t in self.tickets.items() if re.search(rf"\b{function}\b", t))
                if first and not built:
                    self.fault("no ticket builds a function", where, function)
                elif first and built and built[0] > first and not PART_LATER.search(part):
                    self.fault("a function is built by a later ticket and the screen does not say so", where, f"{function}: ticket {built[0]}, screen {first}")
        if page:
            return
        for e in elements:
            element = bare(e[0])
            silent = element + "_" not in handled and "`enabled` false" not in e[1]
            if silent and kinds[element] in ACTS | CHOICES:
                rule = "nothing says what happens when it is used"
                if element.split("_")[0] + "_<" in handled or re.search(r"sample|preview", element + e[2], re.I):
                    continue
                (self.look if kinds[element] == "AvatarMenu" else self.fault)(rule, where, f"{element} ({kinds[element]})")
            elif silent and kinds[element] in ("Switch", "FileLoader", "RadioGroupPanel"):
                self.look("a choice has no action of its own", where, f"{element} ({kinds[element]})")

    def layout(self, where, name, about, part, s, texts, kinds, elements, page):
        for r in rows(s.get(3, "")):
            if len(r) < 3 or page:
                continue
            table = bare(r[1])
            if re.fullmatch(r"[a-z_]+", table) and table not in self.tables:
                self.fault("a table is not in the schema", where, table)
            for column in re.findall(r"`([a-z_0-9]+)`", r[2].split("(")[0].split("never")[0]) if table in self.tables else ():
                if not re.search(rf"\b{column}\b", self.tables[table]):
                    self.fault("a column is not in the schema", where, f"{table}.{column}")
        for key in texts:
            m = re.match(r".*\.(?:title|label)$", key)
            stem = key.rsplit(".", 1)[0].split(".")[-1]
            if key.endswith(".card.title") and "Heading" not in kinds.values():
                self.fault("a panel title is not an element", where, key)
            if m and key.endswith(".switch.label") and not re.search(r"`Switch`[^|]*`Text`|`Text`", " ".join(e[1] for e in elements)):
                self.fault("a switch label is not an element", where, key)
        cards = [bare(e[0]) for e in elements if re.match(r"`Card`(?! \(plain)", e[1])]
        titles = [k for k in kinds if kinds[k] == "Heading"]
        if cards and len(titles) < len(cards):
            self.look("more panels than headings", where, f"{len(cards)} panels, {len(titles)} headings")
        if page:
            if any(k.startswith("help.process") for k in texts) and not re.search(r"help", " ".join(kinds), re.I):
                self.fault("a help video is listed and nothing on the page opens it", where, "no help link")
        else:
            matrix = self.form_scopes.get(name)
            if matrix is None:
                self.fault("a form is not in the access matrix", where, name)
            else:
                held = matrix.get("scope", matrix)
                differ = [r[0] for r in rows(s[6]) if len(r) > 1 and held.get(r[0]) != r[1]]
                if differ:
                    self.fault("the screen and the access matrix differ", where, ", ".join(differ))
            if re.match(r"layouts\.", name) and "help_menu" not in kinds and "HelpMenu" not in " ".join(e[1] for e in elements):
                self.fault("a layout has no help menu", where, "every page needs help")
        shown, listed = {k for k in texts if k.startswith("help.process")}, {bare(r[0]) for r in rows(s[8])}
        if shown != listed:
            self.fault("the help videos and their texts differ", where, ", ".join(sorted(shown ^ listed)))
        for r in rows(s.get(5, "")):
            if len(r) > 1 and r[0] in ("Heading", "Body text") and bare(r[1]) not in texts:
                self.fault("an empty screen has no text", where, bare(r[1]))
            if len(r) > 1 and r[0] == "Primary action" and bare(r[1]) not in kinds and bare(r[1]) not in ("—", "none", "None"):
                self.look("the empty screen's button is not an element", where, bare(r[1])[:80])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project")
    parser.add_argument("run")
    parser.add_argument("--feature", action="append", default=[], help="its three figures, for example 031")
    parser.add_argument("--at", metavar="MOMENT")
    args = parser.parse_args()
    try:
        check = Check(args.project, args.run, args.feature, args.at)
    except Exception as problem:
        print(f"check-screens: COULD NOT RUN, so nothing is passed: {type(problem).__name__}: {problem}")
        sys.exit(2)
    faults = 0
    for (level, rule), where in sorted(check.found.items()):
        print(f"\n{level}  {rule}: {len(where)}")
        for line in where:
            print("   " + line)
        faults += len(where) if level == "FAULT" else 0
    print(f"\n{check.forms} forms tested, {faults} fault(s).")
    sys.exit(1 if faults else 0)


if __name__ == "__main__":
    main()
