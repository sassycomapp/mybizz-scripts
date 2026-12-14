#!/usr/bin/env python3
"""Refile a project's existing documents into the folders of the project template, in place (PDLF Step 11, route B).

    python3 /mnt/c/mybizz/scripts/migrate-project-context.py <slug> --check   changes nothing; reports problems
    python3 /mnt/c/mybizz/scripts/migrate-project-context.py <slug> --run     checks again, then moves and repairs

Run by the developer, never by an agent. Everything happens inside one repository, {slug}-project-library.
The refile map is {slug}-project-library/wip/context-migration-map.md. Each row of its table is
    | `current path` | `new path` |
with both paths relative to the project library. Only files that move have a row; every other file stays.

Every file is moved with `git mv`, so its history follows it. Every document keeps its doc-id, so the
mb-doc-check commit hook recognises each move and rewrites the links to it at the next commit-all.
A new path may hold a placeholder of the template (at most 40 lines); the placeholder is replaced.
The repository must be fully committed before --run, so every file stays recoverable from Git.
"""
import os, re, subprocess, sys, datetime

PLACEHOLDER_MAX_LINES = 40
LINK = re.compile(r"\[\[\[[^\]]*\]\]\]\([^)]*\)|\[\[[^\]]*\]\]")
ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*$")


def stem(p):
    return os.path.splitext(os.path.basename(p))[0]


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)


def read_map(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = ROW.match(line.strip())
            if m:
                rows.append((m.group(1).strip(), m.group(2).strip()))
    return rows


def check(lib, map_path):
    problems = []
    if not os.path.isdir(os.path.join(lib, ".git")):
        return [f"not a Git repository: {lib}"]
    if git(lib, "status", "--porcelain").stdout.strip():
        problems.append(f"has uncommitted changes (run commit-all first): {lib}")
    if not os.path.isfile(map_path):
        return problems + [f"refile map missing: {map_path}"]
    rows = read_map(map_path)
    if not rows:
        return problems + ["the refile map has no rows"]
    tracked = set(git(lib, "ls-files").stdout.splitlines())
    sources = [s for s, _ in rows]
    targets = [d for _, d in rows]
    for p in sorted({s for s in sources if sources.count(s) > 1}):
        problems.append(f"file mapped more than once: {p}")
    for p in sorted({d for d in targets if targets.count(d) > 1}):
        problems.append(f"new path used more than once: {p}")
    for src, dst in rows:
        if src not in tracked:
            problems.append(f"mapped file not tracked in the library: {src}")
        if src == dst:
            problems.append(f"file mapped to itself: {src}")
        if dst in sources:
            problems.append(f"new path is also a file that moves: {dst}")
        t = os.path.join(lib, dst)
        if os.path.isdir(t):
            problems.append(f"new path is a folder: {dst}")
        elif os.path.isfile(t):
            with open(t, "rb") as f:
                lines = f.read().count(b"\n")
            if lines > PLACEHOLDER_MAX_LINES:
                problems.append(f"new path holds a document, not a placeholder ({lines} lines): {dst}")
    return problems


def replacements(slug, rows):
    lib_id = f"{slug}-project-library"
    pairs = []
    for src, dst in rows:
        for sep in ("/", "\\"):
            pairs.append((re.escape(lib_id + sep + src.replace("/", sep)), lib_id + sep + dst.replace("/", sep)))
    for src, dst in rows:
        for sep in ("/", "\\"):
            pairs.append((r"(?<![A-Za-z0-9_./\\-])" + re.escape(src.replace("/", sep)), dst.replace("/", sep)))
    for src, dst in rows:
        if src.endswith(".md") and stem(src) != stem(dst):
            pairs.append((r"(?<![A-Za-z0-9_/\\-])" + re.escape(stem(src)) + r"(?![A-Za-z0-9_-]|\.md)", stem(dst)))
    return [(re.compile(a), (lambda m, s=b: s)) for a, b in pairs]


def repair_text(text, pairs):
    out, pos, n = [], 0, 0
    for m in list(LINK.finditer(text)) + [None]:
        seg = text[pos:m.start()] if m else text[pos:]
        for rx, new in pairs:
            seg, k = rx.subn(new, seg)
            n += k
        out.append(seg)
        if m:
            out.append(m.group(0))
            pos = m.end()
    return "".join(out), n


def set_title(text, new_stem):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            head = re.sub(r'^title:.*$', f'title: "{new_stem}"', text[:end], count=1, flags=re.M)
            return head + text[end:]
    return text


def run(slug, lib, rows, map_rel, log):
    for src, dst in rows:
        t = os.path.join(lib, dst)
        if os.path.isfile(t):
            r = git(lib, "rm", "-q", "--", dst)
            if r.returncode:
                log(f"STOPPED: could not remove the placeholder {dst}: {r.stderr.strip()}")
                sys.exit(1)
            log(f"placeholder removed {dst}")
        os.makedirs(os.path.dirname(t) or lib, exist_ok=True)
        r = git(lib, "mv", "--", src, dst)
        if r.returncode:
            log(f"STOPPED: could not move {src}: {r.stderr.strip()}. Files moved so far are listed above; restore with: git -C {lib} reset --hard")
            sys.exit(1)
        log(f"moved    {src}  ->  {dst}")
    pairs = replacements(slug, rows)
    for out in git(lib, "ls-files", "*.md").stdout.splitlines():
        if out == map_rel:
            continue
        p = os.path.join(lib, out)
        with open(p, encoding="utf-8", newline="") as f:
            text = f.read()
        new, n = repair_text(text, pairs)
        moved_here = [s for s, d in rows if d == out]
        if moved_here and stem(moved_here[0]) != stem(out):
            new = set_title(new, stem(out))
        if new != text:
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(new)
            log(f"repaired {out} ({n} mentions)")


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in ("--check", "--run") or not re.fullmatch(r"[a-z0-9-]+", sys.argv[1]):
        print(__doc__)
        sys.exit(2)
    slug, mode = sys.argv[1], sys.argv[2]
    lib = f"/mnt/c/dev/dev-{slug}/{slug}-project-library"
    map_path = f"{lib}/wip/context-migration-map.md"
    log_path = os.path.expanduser(f"~/backups/refile-{slug}-project-library-log.txt")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    lines = [f"{datetime.datetime.now():%Y-%m-%d %H:%M} {slug} {mode}"]

    def log(msg):
        print(msg)
        lines.append(msg)

    problems = check(lib, map_path)
    for p in problems:
        log(f"PROBLEM: {p}")
    rows = read_map(map_path) if os.path.isfile(map_path) else []
    if problems:
        log(f"{len(problems)} problem(s). Nothing was changed.")
    elif mode == "--check":
        log(f"Check passed: {len(rows)} files to move. Nothing was changed.")
    else:
        run(slug, lib, rows, "wip/context-migration-map.md", log)
        log("Done. Next: run commit-all.")
    with open(log_path, "w") as f:
        f.write("\n".join(lines) + "\n")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
