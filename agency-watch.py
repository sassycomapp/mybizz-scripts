#!/usr/bin/env python3
"""What every agent of a session did, from Claude Code's own record. Read-only.

  python3 /mnt/c/mybizz/scripts/agency-watch.py [SESSION]     without SESSION: the session that runs the command

One line for each agent: who started it, how long it ran, how long it has been silent, how many replies it gave, the
characters its tools brought it, its model and its last action. The last line counts all agents together.
Exit code 0: done. 2: there is no such record."""
import datetime, glob, json, os, re, sys

RECORDS = os.environ.get("MB_SESSION_RECORDS") or os.path.expanduser("~/.claude/projects")


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def read(path):
    first = last = None
    replies, brought, action, model = set(), {}, "", ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:                               # a line that is still being written
                continue
            if entry.get("timestamp"):
                first, last = first or entry["timestamp"], entry["timestamp"]
            message = entry.get("message") or {}
            if entry.get("type") == "assistant":
                replies.add(message.get("id"))
                model = message.get("model") or model
            for block in message.get("content") if isinstance(message.get("content"), list) else []:
                if block.get("type") == "tool_result":
                    said = block.get("content")
                    # the record holds the results of actions sent together twice; each counts once
                    brought[block.get("tool_use_id")] = len(said) if isinstance(said, str) else sum(len(b.get("text", "")) for b in said or [] if isinstance(b, dict))
                elif block.get("type") == "tool_use":
                    given = block.get("input") or {}
                    action = block.get("name", "") + ": " + " ".join(str(given.get(k)) for k in (
                        "description", "file_path", "command", "skill", "to") if given.get(k))[:90].replace("\n", " ")
                elif block.get("type") == "text" and entry.get("type") == "assistant" and block.get("text", "").strip():
                    action = "said: " + block["text"].strip()[:90].replace("\n", " ")
    return first, last, len(replies), sum(brought.values()), action, model


def main():
    session = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    found = glob.glob(f"{RECORDS}/*/{session}.jsonl") if re.fullmatch(r"[\w-]+", session) else []
    if len(found) != 1:
        print(f"CANNOT RUN: no record of session '{session}'")
        return 2
    now, names, rows = datetime.datetime.now(datetime.timezone.utc), {}, []
    for path in glob.glob(found[0][:-len(".jsonl")] + "/subagents/**/agent-*.jsonl", recursive=True):
        about, key = {}, os.path.basename(path)[len("agent-"):-len(".jsonl")]
        try:
            with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
                about = json.load(f)
        except (OSError, ValueError):
            pass
        names[key] = about.get("agentType") or "?"
        rows.append((key, about, read(path)))
    rows = sorted((r for r in rows if r[2][0]), key=lambda r: r[2][0])
    print("agent | started by | id | work | ran min | silent min | replies | characters | model | last action")
    total = 0
    for key, about, (first, last, replies, brought, action, model) in rows:
        total += brought
        print(" | ".join([names[key], names.get(about.get("parentAgentId"), "the session"), key, str(about.get("description", ""))[:50],
                          "%.0f" % ((moment(last) - moment(first)).total_seconds() / 60), "%.0f" % ((now - moment(last)).total_seconds() / 60),
                          str(replies), f"{brought:,}", model.replace("claude-", ""), action]))
    print(f"{len(rows)} agents, {total:,} characters brought by their tools")
    return 0


if __name__ == "__main__":
    sys.exit(main())
