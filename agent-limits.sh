#!/usr/bin/env bash
# The limit on agents. Only the developer runs this; every agent and session is refused it.
#   bash /mnt/c/mybizz/scripts/agent-limits.sh             shows the limit in force
#   bash /mnt/c/mybizz/scripts/agent-limits.sh 12          allows 12 agents in one session, for the next 5 hours
#   bash /mnt/c/mybizz/scripts/agent-limits.sh 12 opus     the same, and allows Opus for agents
#   bash /mnt/c/mybizz/scripts/agent-limits.sh standard    back to the standard: 5 agents, no Opus
# After 5 hours the standard returns by itself.
set -euo pipefail
python3 - "/mnt/c/mybizz/scripts/agent-limits.json" "$@" <<'P'
import json, sys, time
path, args = sys.argv[1], sys.argv[2:]
if args:
    if args == ["standard"]:
        data = {"agents": 5, "opus": False, "until": 0}
    elif args[0].isdigit() and 1 <= int(args[0]) <= 60 and args[1:] in ([], ["opus"]):
        data = {"agents": int(args[0]), "opus": args[1:] == ["opus"], "until": int(time.time()) + 5 * 3600}
    else:
        sys.exit("Use a number from 1 to 60, with or without the word opus; or: standard")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
data = json.load(open(path, encoding="utf-8"))
if data["until"] < time.time():
    print("In force: 5 agents in one session, no Opus (the standard)")
else:
    print("In force until %s: %d agents in one session, Opus %s" % (time.strftime("%H:%M", time.localtime(data["until"])), data["agents"], "allowed" if data["opus"] else "refused"))
P
