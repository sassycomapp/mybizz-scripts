#!/usr/bin/env python3
"""The settings part of install-pdlf-lock.sh: python3 install-pdlf-lock.py HOME. It adds what is missing and changes nothing else.

~/.claude/settings.json                     pdlf-task.py may run without a question and outside the sandbox, as pdlf-sql.sh
                                            does; it, check-task.py, the lock and the release are never changed by an agent
Projects-<name>/.claude/settings.local.json  the project's sessions may write in project-library-global"""
import datetime, glob, json, os, shutil, sys

SCRIPTS, GLOBAL = "/mnt/c/mybizz/scripts", "/mnt/c/dev/project-library-global"
RUN = f"python3 {SCRIPTS}/pdlf-task.py"
GUARDED = ("pdlf-task.py", "check-task.py", "pdlf-lock.sql", "pdlf-release.sh", "install-pdlf-lock.sh", "install-pdlf-lock.py")


def add(items, value):
    if value not in items:
        items.append(value)


def drop(items, value):
    while value in items:
        items.remove(value)


def change(path, edit, kept):
    with open(path, encoding="utf-8") as f:
        old = f.read()
    data = json.loads(old)
    edit(data)
    new = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if json.loads(old) == data:
        print(f"   already right: {path}")
        return
    os.makedirs(kept, exist_ok=True)
    shutil.copy2(path, os.path.join(kept, path.strip("/").replace("/", "_")))
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(path + ".new", path)
    print(f"   done: {path}")


def user(data):
    add(data["permissions"]["allow"], f"Bash({RUN}:*)")
    add(data["sandbox"]["excludedCommands"], f"{RUN} *")
    for name in GUARDED:
        add(data["permissions"]["deny"], f"Edit(/{SCRIPTS}/{name})")
        add(data["sandbox"]["filesystem"]["denyWrite"], f"{SCRIPTS}/{name}")


def workspace(data):
    drop(data["permissions"]["deny"], f"Edit(/{GLOBAL}/**)")
    drop(data["sandbox"]["filesystem"]["denyWrite"], GLOBAL)
    add(data["permissions"]["additionalDirectories"], GLOBAL)
    add(data["sandbox"]["filesystem"]["allowWrite"], GLOBAL)


def main():
    home = sys.argv[1]
    kept = f"{home}/backups/claude-settings-{datetime.datetime.now():%Y-%m-%d-%H%M%S}"
    change(f"{home}/.claude/settings.json", user, kept)
    for path in sorted(glob.glob(f"{home}/claude-workspace/Projects-*/.claude/settings.local.json")):
        with open(path, encoding="utf-8") as f:
            if "/mnt/c/dev/dev-mb-" in "".join(json.load(f).get("permissions", {}).get("additionalDirectories", [])):
                change(path, workspace, kept)


if __name__ == "__main__":
    main()
