#!/usr/bin/env bash
# Claude Code PreToolUse hook: every write to a file named CLAUDE.md or AGENTS.md asks David first,
# in every permission mode. Registered in ~/.claude/settings.json (hooks.PreToolUse, matcher
# "Edit|Write|MultiEdit|NotebookEdit"). Reads the tool call as JSON on stdin; prints a decision
# only for a protected file, and nothing otherwise (the normal permission rules then apply).
set -uo pipefail
python3 -c '
import json, os, sys
try:
    call = json.load(sys.stdin)
except Exception:
    sys.exit(0)
args = call.get("tool_input") or {}
path = args.get("file_path") or args.get("notebook_path") or ""
if os.path.basename(path) in ("CLAUDE.md", "AGENTS.md"):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": "CLAUDE.md and AGENTS.md change only with David'"'"'s approval."}}))
'
