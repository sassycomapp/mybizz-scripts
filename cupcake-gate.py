#!/usr/bin/env python3
"""The gate between Claude Code and Cupcake.

Claude Code runs it before every tool call (hooks.PreToolUse in ~/.claude/settings.json) and hands
it the call as JSON on stdin. The gate works out the facts of the call (who acts; what would be
written, read, started and contacted), adds them to the call under the key "mybizz", and has Cupcake
judge the call against the rules in ~/.config/cupcake/policies/claude/.

Its answer to Claude Code:
  Cupcake refuses  -> the refusal, with the rule's own message
  Cupcake allows   -> nothing, so that Claude Code's own permission rules and cards still apply
  anything else    -> a refusal (exit code 2). Without a clear answer from Cupcake no work goes on

Cupcake compiles all rules anew for every judgement, which takes the processors about two seconds. So only a few
judgements run at once and the others wait their turn, for as long as Claude Code waits for the gate (its "timeout"
in settings.json).

cupcake-gate.py --facts   prints the call with its facts and does not call Cupcake
"""
import collections
import fcntl
import fnmatch
import glob
import json
import os
import random
import re
import subprocess
import sys
import time

HOME = "/home/dev-p"
CUPCAKE = HOME + "/.cupcake/bin/cupcake"
FALLBACK = HOME + "/.config/cupcake/fallback/.cupcake"
RULES = HOME + "/.config/cupcake/policies/claude/"
SETTINGS = HOME + "/.claude/settings.json"
DEV = "/mnt/c/dev"
SECONDS = 45          # for one judgement, once its turn has come
AT_ONCE = 3           # judgements that run at the same time
QUEUE = "/tmp/mybizz-cupcake-gate"    # the turns, and the agents about to start. The sandbox closes it to commands
AGENTS_PER_SESSION = 8     # outside a project workspace; inside one there is no number
AGENTS = ("librarian", "qc")
WORKSPACES = {"projects-cs": "dev-mb-3-cs", "projects-fda": "dev-mb-1-fda", "projects-subs": "dev-mb-2-subs",
              "projects-ecom": "dev-mb-4-ecom", "projects-mgmt": "dev-mb-5-mgmt"}
SHELLS = {"bash", "sh", "zsh", "dash"}
SCRIPTERS = {"python", "python3", "node", "perl", "ruby", "bun", "deno"}
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time", "fi", "done", "}"}
WRAPPERS = {"env", "timeout", "nohup", "nice", "command", "exec", "xargs", "setsid", "stdbuf", "sudo", "doas", "builtin"}
DATABASE = {"pdlf-sql.sh", "psql", "psql.exe", "sqlite3", "gbrain"}
CONTAINERS = {"docker", "docker-compose", "podman"}
UNBOXED = {"pdlf-sql.sh", "pdlf-commit.sh", "pdlf-task.py", "ts_local.sh", "gbrain", "powershell.exe", "pwsh.exe", "cmd.exe", "wsl.exe"}
# What may be a secret; the rule cup-no-secret-access decides. A search does not go into the folders of SKIPPED
SECRET_LIKE = re.compile(r"/(\.env[^/]*|\.pgpass|\.netrc|\.git-credentials|\.credentials\.json|id_rsa|id_ed25519|[^/]+\.(pem|key)|\.secrets"
                         r"|\.mybizz-test-secrets|appdata/roaming/postgresql|\.gbrain/config\.json)$", re.I)
SKIPPED = {".git", "node_modules", "venv", ".venv", "site-packages", "__pycache__"}
# For the rule tests only: two secrets files that do not exist. The second one is hidden by the sandbox
PRETENDED = ("/mnt/c/dev/dev-mb-9-test/.env", "/mnt/c/dev/dev-mb-8-test/.env")
NOT_OPENED = {"ls", "stat", "test", "[", "[[", "find", "chmod", "chown", "rm", "rmdir", "touch", "mkdir", "echo",
              "printf", "git", "cd", "export", "wc", "du", "df", "file", "basename", "dirname", "realpath", "readlink",
              "which", "type", "kill", "pkill", "pgrep", "sleep", "gh", "ln", "unlink", "truncate", "claude", "gbrain"}
LOOKING = {"search", "query", "ask", "get", "list", "think", "recall", "remember", "stats", "sources", "doctor"}
PATTERN_FIRST = {"grep", "egrep", "fgrep", "rg", "sed", "awk", "gawk", "jq", "perl"}


# ---------------------------------------------------------------- reading a shell command

def heredocs(text):
    """Take the heredoc bodies out of a command; return the command and the bodies in order."""
    lines, kept, bodies, i = text.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(re.sub(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1", " <<HEREDOC ", line))
        for m in re.finditer(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1", line):
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != m.group(2):
                body.append(lines[i])
                i += 1
            bodies.append("\n".join(body))
        i += 1
    return "\n".join(kept), bodies


def inner(text, start, close):
    """The text of $( ... ) or a backtick that opens before start; and where it ends."""
    depth, i, quote = 1, start, None
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"" and close == ")":
            quote = c
        elif c == "(" and close == ")":
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def split(text, windows=False):
    """Split a command into parts: ("word", text), ("op", text) and ("inner", command)."""
    parts, word, i, n, open_word = [], [], 0, len(text), False

    def flush():
        nonlocal word, open_word
        if open_word:
            parts.append(("word", "".join(word)))
        word, open_word = [], False

    while i < n:
        c = text[i]
        if c == "\\" and not windows:
            if i + 1 < n and text[i + 1] != "\n":
                word.append(text[i + 1])
                open_word = True
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            end = n if end < 0 else end
            word.append(text[i + 1:end])
            open_word, i = True, end + 1
        elif c == '"':
            i, open_word = i + 1, True
            while i < n and text[i] != '"':
                if text[i] == "\\" and not windows and i + 1 < n and text[i + 1] in '"\\$`\n':
                    word.append(text[i + 1])
                    i += 2
                elif text.startswith("$(", i) and not text.startswith("$((", i):
                    body, i = inner(text, i + 2, ")")
                    parts.append(("inner", body))
                    word.append("$()")
                elif text[i] == "`" and not windows:
                    body, i = inner(text, i + 1, "`")
                    parts.append(("inner", body))
                    word.append("$()")
                else:
                    word.append(text[i])
                    i += 1
            i += 1
        elif text.startswith("$((", i):
            end = text.find("))", i)
            end = n if end < 0 else end + 2
            word.append("$(())")
            open_word, i = True, end
        elif text.startswith("$(", i) or text.startswith("<(", i) or text.startswith(">(", i):
            body, i = inner(text, i + 2, ")")
            parts.append(("inner", body))
            word.append("$()")
            open_word = True
        elif c == "`" and not windows:
            body, i = inner(text, i + 1, "`")
            parts.append(("inner", body))
            word.append("$()")
            open_word = True
        elif c == "#" and not open_word:
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif c in " \t\r":
            flush()
            i += 1
        elif c in ";|\n()" or c == "&":
            m = re.match(r"&>>?|>&|\|\||&&|\|&|;;|[;|&\n()]", text[i:])
            if m.group().startswith("&>"):
                flush()
                parts.append(("op", ">"))
            else:
                flush()
                parts.append(("op", "sep"))
            i += len(m.group())
        elif c in "<>":
            if open_word and "".join(word).isdigit():
                word, open_word = [], False
            flush()
            m = re.match(r">&\d|>&-|<&\d|<<<|<<HEREDOC|>>|>\||<>|>&|<|>", text[i:])
            op = m.group()
            i += len(op)
            if re.match(r"[<>]&[\d-]", op):
                continue
            parts.append(("op", {">>": ">>", "<": "<", "<<<": "<<<", "<<HEREDOC": "<<"}.get(op, ">")))
        else:
            word.append(c)
            open_word = True
            i += 1
    flush()
    return parts


def braces(word):
    """The words that {a,b} stands for."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    return [w for part in m.group(1).split(",") for w in braces(word[:m.start()] + part + word[m.end():])][:50] if m else [word]


def fits(name, pattern):
    """Whether a wildcard stands for a name, as the shell sees it: * and ? do not stand for a leading dot."""
    return fnmatch.fnmatchcase(name, pattern) and (name[:1] != "." or pattern[:1] == ".")


def chosen(prog, args):
    """Which files a search opens, by the names its options give: a test of one file name."""
    wanted, left = [], []
    for i, a in enumerate(args):
        m = re.match(r"^--(include|exclude|glob|iglob|type)(?:=(.*))?$|^-([gt])(.*)$", a, re.S)
        if not m or (m.group(3) and prog not in ("rg", "ugrep")):
            continue
        value = m.group(2) or m.group(4) or (args[i + 1] if i + 1 < len(args) else "")
        kind = m.group(1) or {"g": "glob", "t": "type"}[m.group(3)]
        value = "*." + value if kind == "type" else value.split("/")[-1] if not value.startswith("!") else "!" + value[1:].split("/")[-1]
        (left if kind == "exclude" or value.startswith("!") else wanted).extend(braces(value.lstrip("!")))
    dots = prog != "rg" or any(a in ("--hidden", "--unrestricted", "-.") or re.match(r"^-[a-z]*(\.|uu)", a) for a in args)
    return lambda name: ((not wanted or any(fnmatch.fnmatchcase(name, w) for w in wanted))
                         and not any(fnmatch.fnmatchcase(name, w) for w in left) and (dots or name[:1] != "."))


# ---------------------------------------------------------------- the facts of one call

class Facts:
    def __init__(self, cwd):
        self.cwd = cwd or "/"
        self.vars = {"HOME": HOME, "USER": "dev-p", "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        self.writes, self.reads, self.commands, self.hosts, self.sql, self.searches, self.listings = [], [], [], [], [], [], []
        self.through, self.listed = [], []                       # folders searched through whole; places whose names are shown
        self.found, self.test, self.names = [], False, False      # what may be a secret behind a wildcard or a search

    def expand(self, text):
        def value(m):
            return self.vars.get(m.group(1) or m.group(2), m.group(0))
        return re.sub(r"\$(?:\{(\w+)\}|(\w+))", value, text)

    def named(self, path):
        path = path.strip().strip("\"'")
        m = re.match(r"^\\\\wsl(?:\.localhost|\$)\\[^\\]+(.*)$", path, re.I)
        if m:
            path = m.group(1).replace("\\", "/")
        m = re.match(r"^([A-Za-z]):(?:[\\/]|$)(.*)$", path, re.S)
        if m:
            path = "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
        if path == "~" or path.startswith("~/"):
            path = HOME + path[1:]
        if not path.startswith(("/", "$")):
            path = os.path.join(self.cwd, path)
        return os.path.normpath(path)

    def place(self, path):
        name = self.named(path)
        real = name
        if "$" not in name and "\0" not in name:
            real = os.path.realpath(name)
        return {"path": real.lower(), "named": name.lower(), "known": "$" not in name}

    def write(self, path, how, sure=True):
        if path and not re.match(r"^/dev/(null|stdout|stderr|tty|fd/\d+)$", path) and path not in ("-", "$()"):
            place = self.place(path)
            if how == "delete":
                place["repo"] = os.path.exists(os.path.join(place["path"], ".git"))
            self.writes.append(dict(place, how=how, sure=sure))

    def read(self, path):
        if path and path not in ("-", "$()") and "\n" not in path and len(path) < 1000:
            for one in braces(path):
                self.reads.append(self.place(one))
                if re.search(r"[*?\[]", one) and not self.names:
                    self.wildcard(self.named(one))

    def wildcard(self, pattern):
        """The files that a wildcard stands for, for one second at the most."""
        end, here, parts = time.time() + 1, ["/"], pattern.strip("/").split("/")
        if self.test:
            self.found += [p for p in PRETENDED if len(p.split("/")) == len(parts) + 1 and all(map(fits, p.split("/")[1:], parts))]
            return
        for part in parts:
            there = []
            for folder in here:
                if not re.search(r"[*?\[]", part):
                    there.append(os.path.join(folder, part))
                elif time.time() < end:
                    try:
                        there += [os.path.join(folder, n) for n in os.listdir(folder) if fits(n, part)]
                    except OSError:
                        pass
            here = there
        self.found += [p for p in here if SECRET_LIKE.search(p)]

    def look(self, folder, opens=lambda name: True):
        """Goes through a folder that a command would open whole, the nearest folders first, for one second at the most."""
        top, end = self.named(folder), time.time() + 1
        if self.test:
            self.found += [p for p in PRETENDED if p.startswith(top.rstrip("/") + "/") and opens(os.path.basename(p))]
            return
        left = collections.deque([top] if "$" not in top else [])
        while left and time.time() < end:
            try:
                with os.scandir(left.popleft()) as entries:
                    for e in entries:
                        if SECRET_LIKE.search(e.path):
                            if opens(e.name) or e.is_dir():
                                self.found.append(e.path)
                        elif e.name not in SKIPPED and e.is_dir(follow_symlinks=False):
                            left.append(e.path)
            except OSError:
                pass

    def search(self, folder, names=False, deep=True):
        """A search through a folder: of its texts, or of the names of its files only. Not deep: of the files directly in it."""
        parts = str(folder or ".").replace("\\", "/").split("/")
        plain = parts[:next((i for i, p in enumerate(parts) if re.search(r"[*?\[{]", p)), len(parts))]    # up to the first wildcard
        name = "/".join(plain) or ("/" if parts[0] == "" else ".")
        if names or not os.path.isfile(self.named(name)):                   # one named file is read, not searched through
            (self.listings if names else self.searches).append(self.place(name)["path"])
            while len(parts) > 1 and parts[-1] in ("", "*", "**"):
                parts.pop()
            if deep and not names and not re.search(r"[*?\[{].*\.|\..*[*?\[{]", parts[-1]):      # x/*.md names files, x/* also folders
                self.through.append(self.place("/".join(parts) or "/")["path"])

    # ---- shell

    def shell(self, text, depth=0, windows=False):
        if depth > 6:
            return
        text, bodies = heredocs(text)
        words, group = [], {"argv": [], "in": None}
        want = None

        def close():
            nonlocal group
            if group["argv"]:
                if group["in"] is None and group.get("file") and any(os.path.basename(a) in DATABASE for a in group["argv"]):
                    group["in"] = self.content(group["file"])
                self.command(group["argv"], group["in"], depth, windows)
            group = {"argv": [], "in": None}

        for kind, value in split(text, windows):
            if kind == "inner":
                self.shell(value, depth + 1, windows)
            elif kind == "op":
                want = None
                if value == "sep":
                    close()
                elif value == "<<":
                    group["in"] = bodies.pop(0) if bodies else ""
                else:
                    want = value
            else:
                value = self.expand(value)
                if want in (">", ">>"):
                    self.write(value, "empty" if want == ">" and not [a for a in group["argv"] if a != ":"] else "write")
                elif want == "<":
                    self.read(value)
                    group["file"] = value
                elif want == "<<<":
                    group["in"] = value
                else:
                    group["argv"].append(value)
                want = None
        close()

    def command(self, argv, stdin, depth, windows):
        env = []
        while argv:
            m = re.match(r"^([A-Za-z_]\w*)=(.*)$", argv[0], re.S)
            if m:
                env.append(m.group(1))
                self.vars[m.group(1)] = m.group(2)
                argv = argv[1:]
            elif argv[0] in KEYWORDS:
                argv = argv[1:]
            else:
                break
        if not argv:
            if env:
                self.commands.append({"prog": "", "sub": "", "args": [], "line": "", "env": env, "runner": ""})
            return
        if argv[0] in ("for", "case", "select", "function"):
            if argv[0] == "for" and len(argv) > 1:
                self.vars.pop(argv[1], None)
            return
        prog = re.split(r"[\\/]", argv[0])[-1].lower()
        args, runner, where = argv[1:], "", argv[0]

        if prog in WRAPPERS:
            if prog in ("sudo", "doas"):
                self.commands.append({"prog": prog, "sub": "", "args": args, "line": " ".join(argv), "env": env, "runner": ""})
            rest = args
            while rest and (rest[0].startswith("-") or re.match(r"^[\d.]+[smhd]?$", rest[0])):
                rest = rest[2:] if rest[0] in ("-n", "-I", "-P", "-u", "-k", "-s", "-L", "-d") and len(rest) > 1 else rest[1:]
            if rest:
                self.command([e + "=" for e in env] + rest if prog != "env" else rest, stdin, depth, windows)
            elif prog == "env":
                self.commands.append({"prog": "env", "sub": "", "args": [], "line": "env", "env": env, "runner": ""})
            return
        if prog == "eval":
            return self.shell(" ".join(args), depth + 1, windows)
        if prog in ("wsl.exe", "wsl"):
            self.commands.append({"prog": "wsl.exe", "sub": "", "args": args, "line": " ".join(argv), "env": env, "runner": "", "exe": True})
            rest = args
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-d", "-u", "--cd") else rest[1:]
            return self.command(rest, stdin, depth + 1, False) if rest else None
        if prog in ("cmd.exe", "cmd", "powershell.exe", "powershell", "pwsh.exe", "pwsh"):
            self.commands.append({"prog": prog if prog.endswith(".exe") else prog + ".exe", "sub": "", "args": args,
                                  "line": " ".join(argv), "env": env, "runner": "", "exe": True})
            body = " ".join(a for a in args if not re.match(r"^[-/]\w+$", a)) + "\n" + (stdin or "")
            self.windows(body)
            return self.shell(body, depth + 1, True)

        if prog in SHELLS:
            if "-c" in args or any(re.match(r"^-[a-z]*c$", a) for a in args):
                at = next(i for i, a in enumerate(args) if re.match(r"^-[a-z]*c$", a))
                if at + 1 < len(args):
                    return self.shell(args[at + 1], depth + 1, windows)
            files = [a for a in args if not a.startswith("-")]
            if files and "-n" in args[:args.index(files[0])]:
                return self.read(files[0])                       # a check of the spelling runs nothing
            if not files or "-s" in args:
                if stdin is None:                                # its command comes from a pipe or a file
                    self.commands.append({"prog": prog, "sub": "", "args": args, "line": " ".join(argv), "env": env, "runner": ""})
                return self.shell(stdin or "", depth + 1, windows)
            at = args.index(files[0])
            runner, where, prog, args = prog, files[0], os.path.basename(files[0]).lower(), args[at + 1:]
        elif re.match(r"^(python|node|perl|ruby|bun|deno)[\d.]*$", prog):
            language, prog = re.match(r"^[a-z]+", prog).group(), re.sub(r"[\d.]+$", "", prog)
            code = None
            at = next((i for i, a in enumerate(args) if re.match(r"^-[a-zA-Z]*[ce]$", a) or a in ("--eval", "-m")), None)
            files = [a for a in args if not a.startswith("-")]
            if at is not None and args[at] == "-m" and at + 1 < len(args):
                runner, prog, args = language, args[at + 1].lower(), args[at + 2:]
            elif at is not None and at + 1 < len(args) and language != "bun":
                code = args[at + 1]
            elif stdin and (not files or "-" in args):
                code = stdin
            elif files and language != "bun":
                at = args.index(files[0])
                runner, where, prog, args = language, files[0], os.path.basename(files[0]).lower(), args[at + 1:]
            if code is not None:
                self.commands.append({"prog": language, "sub": "", "args": [], "line": language + " (script)", "env": env, "runner": ""})
                if language == "perl" and any(re.match(r"^-\w*i", a) for a in args):
                    for a in [a for a in args if not a.startswith("-") and a != code]:
                        self.write(a, "write")
                return self.script(code, depth)

        prog = re.sub(r"^pip3?(\.\d+)*$", "pip", prog)
        plain = [a for a in args if not a.startswith("-")]
        sub, rest = plain[0] if plain else "", args
        if prog == "git":
            i = 0
            while i < len(args) and args[i].startswith("-"):
                i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
            sub, rest = (args[i] if i < len(args) else ""), args[i + 1:]
        entry = {"prog": prog, "sub": sub.lower(), "args": rest if prog == "git" else args, "line": " ".join([prog] + args)[:4000],
                 "env": env, "runner": runner, "file": self.place(where)["path"] if "/" in where or runner else ""}
        if prog == "git":
            entry.update(self.git(args[:i], entry["sub"], rest))
        if prog.endswith(".exe"):
            entry["exe"] = True
        self.commands.append(entry)
        self.effects(prog, args, plain, stdin, depth)

    def git(self, options, sub, rest):
        """What Git would remove or show, and the files that a checkout names."""
        base = self.cwd
        for j, a in enumerate(options[:-1]):
            if a == "-C":
                base = os.path.normpath(os.path.join(base, self.named(options[j + 1]) if options[j + 1][:1] == "~" else options[j + 1]))
        there = lambda a: os.path.join(base, a)
        cut = rest.index("--") if "--" in rest else len(rest)
        plain = [a for a in rest if a != "--" and not a.startswith("-")]
        if sub == "checkout":
            return {"paths": [a for j, a in enumerate(rest) if a in plain and (not j or rest[j - 1] not in ("-b", "-B", "--orphan"))
                              and (re.match(r"\.{0,2}/|:|.*[*?\[]", a) or os.path.exists(there(a)))]}
        if sub in ("rm", "mv") and not {"--cached", "-n", "--dry-run"} & set(rest):
            for a in plain[:-1] if sub == "mv" else plain:
                self.write(there(a), "delete")
            if sub == "mv" and len(plain) > 1:
                self.write(there(plain[-1]), "mv")
        names = any(a.split("=")[0] in ("--stat", "--name-only", "--name-status", "--numstat", "--shortstat", "--no-patch", "--quiet")
                    for a in rest)
        patch = any(a in ("-p", "-u", "--patch") for a in rest)
        if sub == "grep" or (sub == "cat-file" and not {"-t", "-s", "-e"} & set(rest)) \
                or (sub in ("show", "diff") and (patch or not names)) or (sub == "log" and patch):
            root = base
            while root != "/" and not os.path.exists(os.path.join(root, ".git")):
                root = os.path.dirname(root)
            skip = sub == "grep" and not {"-e", "-f"} & set(rest)        # the first word is what is looked for
            found = []
            for j, a in enumerate(rest):
                if a == "--" or a.startswith("-"):
                    continue
                if skip:
                    skip = False
                elif j > cut:
                    found.append(there(a))
                elif ":" in a and not a.startswith(":"):
                    name = a.split(":", 1)[1]
                    found.append(os.path.join(base if name.startswith("./") or root == "/" else root, name))
                elif os.path.exists(there(a)):
                    found.append(there(a))
            for path in found or [base]:
                self.read(path)
                if sub == "grep" or not found:                   # without a path, Git shows the whole folder
                    self.search(path)
        return {}

    def effects(self, prog, args, plain, stdin, depth):
        """What one command would write, read and contact."""
        if prog == "cd" and plain:
            self.cwd = self.named(plain[0])
        elif prog == "export":
            for a in plain:
                if "=" in a:
                    name, value = a.split("=", 1)
                    self.vars[name] = value
                    self.commands[-1]["env"] = self.commands[-1]["env"] + [name]
        elif prog == "tee":
            for a in plain:
                self.write(a, "write")
        elif prog in ("sed", "perl") and any(re.match(r"^-[a-zA-Z]*i|^--in-place", a) for a in args):
            told = [i + 1 for i, a in enumerate(args) if re.match(r"^-[a-zA-Z]*[ef]$", a) or a in ("--expression", "--file")]    # an instruction, no file
            files = [a for i, a in enumerate(args) if i not in told and not a.startswith("-")]
            for a in (files if told or any(re.match(r"^--(expression|file)=", a) for a in args) else files[1:]):
                self.write(a, "write")
        elif prog in ("cp", "mv", "install", "rsync", "ln", "scp"):
            into = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-t", "--target-directory")), None)
            sources = [p for p in plain if p != into] if into else plain[:-1]
            target = into or (plain[-1] if len(plain) > 1 else None)
            if target and not (prog in ("scp", "rsync") and re.match(r"^[\w.@-]+:", target) and not re.match(r"^[A-Za-z]:[\\/]", target)):
                folder = into or target.endswith("/") or ("$" not in target and os.path.isdir(self.named(target)))
                for s in sources or [""]:
                    self.write(os.path.join(target, os.path.basename(s.rstrip("/"))) if folder and s else target, prog)
                    if prog == "cp":
                        self.writes and self.writes[-1].update(source=self.place(s)["path"])
            for s in sources:
                if prog in ("rsync", "scp") or any(re.match(r"^-[a-zA-Z]*[rRa]|^--(recursive|archive)", a) for a in args):
                    self.look(s)
                if prog == "mv":
                    self.write(s, "delete")
                elif prog != "ln":
                    self.read(s)
        elif prog in ("rm", "rmdir", "unlink", "shred"):
            for a in plain:
                self.write(a, "delete")
        elif prog in ("touch", "mkdir", "chmod", "chown"):
            for a in (plain if prog in ("touch", "mkdir") else plain[1:]):
                self.write(a, prog)
        elif prog == "truncate":
            for a in plain:
                if not re.match(r"^[\d+-]+[KMG]?$", a):
                    self.write(a, "empty")
        elif prog == "dd":
            for a in args:
                if a.startswith("of="):
                    self.write(a[3:], "write")
                if a.startswith("if="):
                    self.read(a[3:])
        elif prog == "find":
            start = [a for a in args[:next((i for i, a in enumerate(args) if a.startswith("-")), len(args))]] or ["."]
            for a in start:
                self.search(a, names=not any(re.match(r"-(exec|ok)(dir)?$", w) for w in args))
            ran = [args[i + 1].split("/")[-1] for i, a in enumerate(args[:-1]) if re.match(r"-(exec|ok)(dir)?$", a)]
            if any(p not in NOT_OPENED for p in ran):
                told = [(args[i - 1] in ("-not", "!"), args[i + 1]) for i, a in enumerate(args[:-1]) if a in ("-name", "-iname")]
                for a in start:
                    self.look(a, chosen("grep", ["--%s=%s" % ("exclude" if no else "include", name) for no, name in told]))
            if "-delete" in args:
                for a in start:
                    self.write(a, "delete")
            for i, a in enumerate(args):
                if a in ("-exec", "-execdir", "-ok"):
                    end = next((j for j in range(i + 1, len(args)) if args[j] in (";", "+")), len(args))
                    names = [args[j + 1] for j, b in enumerate(args[:-1]) if b in ("-name", "-iname", "-path")] or ["*"]
                    for n in names:
                        self.command([b.replace("{}", os.path.join(start[0], n)) for b in args[i + 1:end]], None, depth + 1, False)
        elif prog in ("ls", "dir", "tree"):
            for a in plain or ["."]:
                self.listed += [self.place(one)["path"] for one in braces(a)]
        elif prog == "dropdb":
            self.sql.append("drop database x")
        elif prog in CONTAINERS:                                 # a database program inside a container
            at = next((i for i, a in enumerate(args) if a.split("/")[-1].lower() in DATABASE | SHELLS | {"dropdb"}), None)
            if at is not None:
                inside = Facts(self.cwd)
                inside.command(list(args[at:]), stdin, depth + 1, False)
                self.sql += inside.sql
        elif prog in ("tar", "unzip"):
            to = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-C", "-d", "--directory")), None)
            if (prog == "unzip" and not any(re.match(r"^-[a-zA-Z]*[lptvzZ]", a) for a in args)) or (prog == "tar" and any(re.match(r"^-?\w*x", a) for a in args[:1])):
                self.write(to or ".", "write")
        elif prog in ("curl", "wget", "nc", "ncat", "ssh"):
            self.contact(prog, args)
        elif prog == "scp":
            self.contact(prog, args)
        elif prog in ("source", "."):
            for a in plain[:1]:
                self.read(a)

        packs = {"tar": r"^-?[a-zA-Z]*c[a-zA-Z]*$|^--create$", "zip": r"^-[a-zA-Z]*r|^--recurse"}
        if prog in packs and any(re.match(packs[prog], a) for a in args[:1] + [a for a in args[1:] if a[:1] == "-"]):
            for a in plain:
                self.look(a)
        if prog in ("rg", "ugrep") or (prog in ("grep", "egrep", "fgrep") and any(re.match(r"^-[a-zA-Z]*[rR]|^--(dereference-)?recursive", a) for a in args)):
            for a in (plain if any(a in ("-e", "-f", "--regexp", "--file") for a in args) else plain[1:]) or ["."]:
                self.search(a)
                self.look(a, chosen(prog, args))
        elif prog in ("grep", "egrep", "fgrep"):
            for a in plain[1:]:
                if re.search(r"[*?\[]", a):
                    self.search(a, deep=False)

        if prog in DATABASE and not (prog == "gbrain" and self.commands[-1]["sub"] in LOOKING):
            text = " ".join(args) + "\n" + (stdin or "")
            for i, a in enumerate(args[:-1]):
                if a in ("-f", "--file"):
                    text += "\n" + self.content(args[i + 1])
            self.sql.append(re.sub(r"'(?:[^']|'')*'", "''", text[:200000]))     # words inside a value are not commands
        if prog not in NOT_OPENED and prog not in DATABASE and prog not in ("cp", "mv", "scp", "rsync", "install", "source", ".",
                                                                   "curl", "wget", "nc", "ncat", "ssh"):
            files = plain
            if prog in PATTERN_FIRST and not any(a in ("-e", "-f", "--regexp", "--file") for a in args):
                files = plain[1:]
            for a in files:
                self.read(a)

    def content(self, path):
        try:
            with open(self.named(path), encoding="utf-8", errors="replace") as f:
                return f.read(200000)
        except (OSError, ValueError):
            return ""

    def contact(self, prog, args):
        valued = {"-o", "-H", "-d", "-X", "-u", "-w", "-A", "-e", "-m", "-b", "-c", "-F", "-T", "-x", "-K", "-O" if prog == "wget" else "-o",
                  "-U", "-P", "-p", "-i", "-l", "-L" if prog == "ssh" else "-o", "--data", "--data-binary", "--data-raw",
                  "--data-urlencode", "--header", "--output", "--max-time", "--connect-timeout", "--request", "--user",
                  "--user-agent", "--write-out", "--form", "--upload-file", "--retry", "--cookie", "--resolve", "--url-query", "-r", "--range"}
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-o", "--output", "-O", "-P") and i + 1 < len(args) and not (prog == "curl" and a == "-O"):
                self.write(args[i + 1], "write")
            if a == "--url" and i + 1 < len(args):
                self.host(args[i + 1])
                i += 2
                continue
            sent = re.match(r"^(?:-d|--data(?:-binary|-urlencode)?=?)?@(.+)$", a)
            if sent:
                self.read(sent.group(1))
            if a in ("-T", "--upload-file") and i + 1 < len(args):
                self.read(args[i + 1])
            if a in valued:
                if i + 1 < len(args) and args[i + 1].startswith("@"):
                    self.read(args[i + 1][1:])
                i += 2
                continue
            if not a.startswith("-"):
                if prog in ("ssh", "nc", "ncat"):
                    self.host(a.split("@")[-1])
                    return
                if prog != "scp":
                    self.host(a)
                elif re.match(r"^[\w.@-]{2,}:", a):
                    self.host(a.split(":")[0].split("@")[-1])
            i += 1

    def host(self, url):
        m = re.match(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^/@\s]*@)?(\[[0-9a-f:]+\]|[^/:?#\s]+)", url, re.I)
        if m and "$" not in m.group(1) and "{" not in m.group(1):
            self.hosts.append(m.group(1).strip("[]").lower())

    # ---- a script inside a command

    def script(self, code, depth):
        if len(code) > 400000:
            code = code[:400000]
        known = {}
        for m in re.finditer(r"(?:^|[\n;]|\b(?:const|let|var)\s)\s*(\w+)\s*=\s*(?:Path\(|pathlib\.Path\()?[rbf]?(['\"])([^'\"\n]*)\2", code):
            known[m.group(1)] = m.group(3)
        literals = [m.group(2) for m in re.finditer(r"(['\"])((?:/|~/|\.{0,2}/|[A-Za-z]:[\\/])[^'\"\n]{1,300})\1", code)]

        def target(expr):
            expr = expr.strip()
            m = re.match(r"^(?:Path\(|pathlib\.Path\(|os\.path\.expanduser\()*[rb]?(['\"])([^'\"\n]*)\1", expr)
            if m and not re.match(r"^[^,)]*['\"]\s*(\+|%|/)", expr[m.end() - 1:]):
                return m.group(2)
            m = re.match(r"^(\w+)\s*(?:$|[,)])", expr)
            return known.get(m.group(1)) if m else None

        unresolved = False
        writes = [(m.group(1), "write") for m in re.finditer(r"\bopen\(([^()\n]*(?:\([^()\n]*\)[^()\n]*)*,\s*(?:mode\s*=\s*)?['\"][rbt]*[wax+][rwbt+]*['\"])", code)]
        writes += [(m.group(1), "write") for m in re.finditer(r"((?:Path\([^()\n]*\)|[\w.\[\]]+))\.write_(?:text|bytes)\(", code)]
        writes += [(m.group(1), "delete") for m in re.finditer(r"\b(?:os\.(?:remove|unlink|rmdir)|shutil\.rmtree|fs\.(?:unlink|rm)(?:Sync)?)\(([^()\n]*)\)", code)]
        writes += [(m.group(1), "write") for m in re.finditer(r"\b(?:fs\.)?(?:write|append)File(?:Sync)?\(([^,\n]*),", code)]
        for m in re.finditer(r"\b(?:shutil\.(?:copy2?|copyfile|copytree|move)|os\.(?:rename|replace|symlink|link))\(([^,\n]*),\s*([^,()\n]*)\)", code):
            writes.append((m.group(2), "write"))
            if re.search(r"move|rename|replace", m.group(0)[:20]):
                writes.append((m.group(1), "delete"))
        for expr, how in writes:
            path = target(expr) if not re.match(r"^\w+$", expr) else known.get(expr)
            if path:
                self.write(path, how)
            else:
                unresolved = True
        for path in literals:
            self.read(path)
            if unresolved:
                self.write(path, "write", sure=False)
        if re.search(r"urllib|requests|http\.client|fetch\(|https?\.(get|request)|socket", code):
            for m in re.finditer(r"['\"](https?://[^'\"\s]+)", code):
                self.host(m.group(1))
        if re.search(r"\bconnect\(|psycopg|sqlite3|pdlf-sql\.sh", code):
            self.sql.append(code)
        for m in re.finditer(r"\b(?:subprocess\.\w+|Popen|execFileSync|spawnSync|execSync|os\.system|os\.popen)\(\s*(\[[^\]]*\]|[rf]?(['\"]).*?\2)", code, re.S):
            words = [w.group(2) for w in re.finditer(r"(['\"])(.*?)\1", m.group(1), re.S)]
            if m.group(1).startswith("["):
                if words:
                    self.command(words, None, depth + 1, False)
            elif words:
                self.shell(words[0], depth + 1)

    def windows(self, text):
        """Windows' own commands for writing and reading a file."""
        paths = [m.group(0) for m in re.finditer(r"[A-Za-z]:[\\/][^'\"\n;|<>*?]*|\\\\wsl[^'\"\n;|<>*?]*", text)]
        if re.search(r"\b(remove-item|set-content|add-content|out-file|copy-item|move-item|new-item|rename-item|clear-content|del|erase|rd|rmdir|move|copy|ren|ri|sc|ni)\b", text, re.I):
            for p in paths:
                for one in re.split(r"\s+(?=-\w|[A-Za-z]:\\)", p):
                    self.write(one, "delete" if re.search(r"\b(remove-item|del|erase|rd|rmdir|ri)\b", text, re.I) else "write", sure=False)
        if re.search(r"\b(get-content|type|gc|cat|copy-item|copy|select-string|findstr)\b", text, re.I):
            for p in paths:
                self.read(p.split(" -")[0])


def receiver(call, given):
    """Which agent a message goes to, from Claude Code's own record of the session."""
    to, session = str(given.get("to") or given.get("recipient") or ""), str(call.get("session_id") or "")
    if to == "main":
        return "claude"
    if re.fullmatch(r"[\w-]+", to) and re.fullmatch(r"[\w-]+", session):
        for path in glob.glob("%s/.claude/projects/*/%s/subagents/**/agent-%s.meta.json" % (HOME, session, to), recursive=True):
            try:
                with open(path, encoding="utf-8") as f:
                    kind = str(json.load(f).get("agentType") or "").lower()
                return kind if kind in AGENTS else "subagent"
            except (OSError, ValueError, AttributeError):
                pass
    return "unknown"


def limits(call, project):
    """How many agents this session has started. In a project workspace there is no number."""
    session = str(call.get("session_id") or "")
    if project:
        return {}
    pretended = {"test": 0, "test-last-agent": AGENTS_PER_SESSION - 1, "test-limit-reached": AGENTS_PER_SESSION}
    if session in pretended:                                      # only for the rule tests; a real session has a long code
        return {"started": pretended[session], "agents": AGENTS_PER_SESSION}
    times = []
    if re.fullmatch(r"[\w-]+", session):
        times = [os.path.getmtime(p) for p in glob.glob("%s/.claude/projects/*/%s/subagents/**/*.meta.json" % (HOME, session), recursive=True)]
    # Agents allowed a moment ago, of which Claude Code has no record yet: several can be started in one message
    recent = [t for t in promised(session) if t > time.time() - 120]
    waiting = max(0, len(recent) - sum(t >= min(recent) for t in times)) if recent else 0
    return {"started": len(times) + waiting, "agents": AGENTS_PER_SESSION}


def promised(session):
    try:
        with open("%s/starts-%s" % (QUEUE, session), encoding="utf-8") as f:
            return [float(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []


def under_way(call, project, place):
    """The folder of the step under way, and the files outside it that the step makes or changes: from the newest list that
    pdlf-task.py start wrote, one path on each line. Without a list the folder is empty."""
    pretended = {"test": (DEV + "/dev-mb-1-fda/mb-1-fda-project-library/pdlf-outputs/c23",
                          [DEV + "/dev-mb-1-fda/mb-1-fda-project-library/docs-local/handed-over.md"]), "test-no-step": ("", [])}
    if call.get("session_id") in pretended:                       # only for the rule tests
        return pretended[call["session_id"]]
    lists = glob.glob("%s/%s/*-project-library/pdlf-outputs/*/qc/*-work.txt" % (DEV, project))
    if not lists:
        return "", []
    newest = max(lists, key=os.path.getmtime)
    with open(newest, encoding="utf-8", errors="replace") as f:
        handed = sorted({place(line)["path"] for line in f.read().split("\n") if line.startswith("/")})
    return place(os.path.dirname(os.path.dirname(newest)))["path"], handed


def settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def closed(call, f):
    """Whether the sandbox or a refused reading in Claude Code's settings already keeps a place from this call."""
    data = {"sandbox": {"enabled": True, "filesystem": {"denyRead": [PRETENDED[1]]}}} if f.test else settings()
    places = [m.group(1).lower() for m in (re.match(r"^Read\(/(/[^*]+?)(?:/\*\*)?\)$", r) for r in data.get("permissions", {}).get("deny", [])) if m]
    box = data.get("sandbox", {})
    if call.get("tool_name") == "Bash" and box.get("enabled") and not (call.get("tool_input") or {}).get("dangerouslyDisableSandbox") \
            and not any(c["prog"] in UNBOXED for c in f.commands):
        places += [p.lower() for p in box.get("filesystem", {}).get("denyRead", [])]
    return lambda path: any(path == p or path.startswith(p + "/") for p in places)


def facts_of(call):
    given = call.get("tool_input")
    given = given if isinstance(given, dict) else {}
    tool, cwd = call.get("tool_name") or "", call.get("cwd") or "/"
    f, edits = Facts(cwd), []
    f.test, f.names = str(call.get("session_id") or "").startswith("test"), tool == "Glob"      # Glob opens no file
    if tool == "Bash":
        f.shell(str(given.get("command") or ""))
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = str(given.get("file_path") or given.get("notebook_path") or "")
        f.write(path, tool)
        if tool == "Write":
            edits.append({"old": f.content(path), "new": str(given.get("content") or "")})
        elif tool == "NotebookEdit":
            edits.append({"old": "", "new": str(given.get("new_source") or "")})
        now = f.content(path) if tool != "Write" else ""
        for e in given.get("edits") or ([given] if tool == "Edit" else []):
            old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
            at = now.find(old) if old else -1
            if at >= 0:                                          # whole lines, so that a rule sees which setting changes
                first = now.rfind("\n", 0, at) + 1
                last = now.find("\n", at + len(old))
                last = len(now) if last < 0 else last
                old, new = now[first:last], now[first:at] + new + now[at + len(old):last]
            edits.append({"old": old, "new": new})
    elif tool in ("Read", "Grep", "Glob"):
        for key in ("file_path", "path", "glob", "pattern" if tool == "Glob" else "path"):
            if given.get(key):
                f.read(str(given[key]))
        if tool != "Read":
            pattern = str(given.get("pattern") or "") if tool == "Glob" else ""
            whole = pattern if re.match(r"^(/|~|[A-Za-z]:)", pattern) else os.path.join(str(given.get("path") or cwd), pattern)
            f.search(whole, names=tool == "Glob")
            if tool == "Glob":
                f.listed.append(f.place(whole)["path"])
            if tool == "Grep":
                f.look(str(given.get("path") or cwd), chosen("grep", ["--%s=%s" % (k, given[k]) for k in ("glob", "type") if given.get(k)]))

    kind = str(call.get("agent_type") or "").lower()
    if kind in AGENTS:
        actor = kind
    else:
        actor = ""
    opened = os.environ.get("CLAUDE_PROJECT_DIR") or cwd          # the folder the session was opened in
    start = f.place(opened)["path"]
    m = re.match(r"^/mnt/c/dev/(dev-mb-\d-[a-z]+)(?:/|$)", start)
    project = m.group(1) if m else next((p for w, p in WORKSPACES.items()
                                         if re.match(r"^/home/dev-p/claude-workspace/" + w + r"(/|$)", f.named(opened).lower())), "")
    if not actor:                                                 # the session itself has no kind and no code
        actor = "subagent" if kind or call.get("agent_id") else "claude" if project else "developer"
    step, handed = under_way(call, project, f.place) if project and actor != "librarian" else ("", [])
    kept = closed(call, f) if f.found else None
    found = sorted({p.lower() for p in f.found if not kept(p.lower())}) if kept else []
    keeper = bool(re.match(r"^/home/dev-p/claude-workspace/projects-cupcake(/|$)", f.named(opened).lower()))   # the only session that drafts rules
    return {"actor": actor, "agent_type": kind, "project": project, "rulekeeper": keeper,
            "step": step, "handed": handed, "writes": f.writes, "reads": f.reads,
            "commands": f.commands, "hosts": f.hosts, "sql": f.sql, "edits": edits, "searches": f.searches, "listings": f.listings,
            "through": f.through, "listed": f.listed,
            "found": found,
            "to": receiver(call, given) if tool == "SendMessage" else "",
            "limits": limits(call, project) if tool in ("Agent", "Task") else {}}


# ---------------------------------------------------------------- the answer

def refuse(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    sys.exit(0)


def stop(why):
    print("CUPCAKE GAVE NO ANSWER, so this action is refused and work stops: " + why +
          " Do not work around this. Tell the developer to run the recovery in cupcake-reference.", file=sys.stderr)
    sys.exit(2)


def patience():
    """How long this gate may take: what Claude Code waits for it, less a margin. After that Claude Code would go on without it."""
    waits = [h.get("timeout") for e in settings().get("hooks", {}).get("PreToolUse", []) for h in e.get("hooks", [])
             if "cupcake-gate.py" in str(h.get("command"))]
    return min([w for w in waits if isinstance(w, (int, float))] or [60]) - 8


def turn(names, end):
    """Takes the first of these places in the queue that comes free, and holds it until the gate ends. None: none came free."""
    try:
        os.makedirs(QUEUE, mode=0o700, exist_ok=True)
        files = [open(os.path.join(QUEUE, n), "a+", encoding="utf-8") for n in names]
    except OSError:
        return True                                              # no queue: Cupcake judges all the same
    while True:
        for f in files:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except OSError:
                pass
        if time.time() > end:
            return None
        time.sleep(random.uniform(0.03, 0.09))


def busy():
    print("NOT JUDGED, so this action is refused: too many actions were waiting to be judged. Nothing is broken and no rule was "
          "applied. Send the action again, with fewer at the same time.", file=sys.stderr)
    sys.exit(2)


def main():
    end = time.time() + patience()
    try:
        call = json.load(sys.stdin)
        if call.get("hook_event_name") != "PreToolUse":
            sys.exit(0)
        starts, session = None, str(call.get("session_id") or "")
        if call.get("tool_name") in ("Agent", "Task") and re.fullmatch(r"[\w-]+", session) and not session.startswith("test"):
            starts = turn(["starts-" + session], end)            # one start of a session after another, so that each is counted
            if starts is None:
                busy()
        call["mybizz"] = facts_of(call)
        for key in ("session_id", "transcript_path", "cwd"):
            call[key] = str(call.get(key) or "")
        call["tool_input"] = call.get("tool_input") or {}
    except SystemExit:
        raise
    except BaseException as fault:
        stop("the gate could not read the call (%s: %s)." % (type(fault).__name__, fault))
    if "--facts" in sys.argv:
        print(json.dumps(call))
        return
    try:                                                         # Cupcake says nothing about a rule that is missing
        listed = open(RULES + "rules.list", encoding="utf-8").read().split()
        missing = [r for r in listed if not os.path.isfile(RULES + r)]
    except OSError:
        listed, missing = [], ["rules.list"]
    if missing or not listed:
        stop("rules are missing: %s." % ", ".join(missing or ["all"]))
    mine = turn(["turn-%d" % n for n in range(AT_ONCE)], end - 5)
    if mine is None:
        busy()
    try:
        done = subprocess.run([CUPCAKE, "eval", "--harness", "claude", "--policy-dir", FALLBACK], input=json.dumps(call),
                              capture_output=True, text=True, timeout=min(SECONDS, max(1, end - time.time())),
                              env=dict(os.environ, PATH="/usr/local/bin:/usr/bin:/bin", GOGC="400"))
        answer = json.loads(done.stdout.strip().split("\n")[-1])["hookSpecificOutput"] if done.returncode == 0 else {}
    except subprocess.TimeoutExpired:
        stop("no answer in time.")
    except BaseException as fault:
        stop("%s: %s." % (type(fault).__name__, str(fault)[:200]))
    decision = answer.get("permissionDecision")
    if decision == "deny":
        refuse(answer.get("permissionDecisionReason") or "Refused by Cupcake.")
    if decision != "allow":
        stop("exit code %s. %s" % (done.returncode, done.stderr.strip()[-300:]))
    if starts not in (None, True):                               # this agent now starts
        starts.write("%f\n" % time.time())
        starts.flush()


if __name__ == "__main__":
    main()
