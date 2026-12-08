#!/usr/bin/env python3
"""Minimal run log of the drupal-factory orchestrators: one journal per ticket (or epic batch).

Subcommands:
  hook               Called by the plugin hooks (hooks/hooks.json) with the hook input on stdin.
                     Appends one line to the active run's journal; does nothing when no run is
                     active. Never fails, never prints.
  start <ID>         Opens the run <ID> (a ticket ID, or the epic ID of a batch) and makes it the
                     active one. Re-running start on the active ID resumes it.
  end <ID>           Closes the active run <ID> and writes its SUMMARY.md.
  status             Prints the active run, if any.

start/end/status are called through run-log.sh, which loads the project profile and exports
REPO_ROOT, STATE_DIR and FACTORY_ROOT.

Layout (local, never committed):
  <repo>/.claude/drupal-factory/active-run.json      marker of the active run (read by the hook)
  <repo>/<STATE_DIR>/runs/<ID>/journal.jsonl         one JSON object per captured event
  <repo>/<STATE_DIR>/runs/<ID>/SUMMARY.md            written by end

The journal holds tool names, file paths, truncated and redacted commands and prompt excerpts,
never tool outputs (only their size).

Exit codes of start/end: 0 ok, 2 usage error, 3 refused (another run active, no such active run,
or a run that captured no event).
"""

import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

MARKER_REL = os.path.join(".claude", "drupal-factory", "active-run.json")
CMD_MAX = 300
PROMPT_MAX = 200
SECRET_RE = re.compile(
    r"(?i)((?:token|password|passwd|secret|api[_-]?key|authorization)[A-Z_]*\s*[=:]\s*)"
    r"(\"[^\"]*\"|'[^']*'|\S+)"
)
BEARER_RE = re.compile(r"(?i)(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact(text, limit):
    text = BEARER_RE.sub(r"\1 ***", text)
    text = SECRET_RE.sub(r"\1***", text)
    return text if len(text) <= limit else text[:limit] + "…"


# --- hook ---------------------------------------------------------------------------------


def find_marker(start):
    path = os.path.abspath(start or os.getcwd())
    while True:
        candidate = os.path.join(path, MARKER_REL)
        if os.path.isfile(candidate):
            return path, candidate
        if os.path.exists(os.path.join(path, ".git")):
            return None, None
        parent = os.path.dirname(path)
        if parent == path:
            return None, None
        path = parent


def rel(path, root):
    if isinstance(path, str) and path.startswith(root + os.sep):
        return path[len(root) + 1:]
    return path


def summarize_input(tool, tool_input, root):
    if not isinstance(tool_input, dict):
        return {}
    if tool == "Bash":
        return {"command": redact(str(tool_input.get("command", "")), CMD_MAX)}
    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        return {"file": rel(tool_input.get("file_path") or tool_input.get("notebook_path"), root)}
    if tool in ("Grep", "Glob"):
        return {"pattern": tool_input.get("pattern"), "path": rel(tool_input.get("path"), root)}
    if tool in ("Agent", "Task"):
        return {
            "subagent_type": tool_input.get("subagent_type") or "general-purpose",
            "description": tool_input.get("description"),
        }
    if tool == "Skill":
        return {"skill": tool_input.get("skill"), "args": redact(str(tool_input.get("args") or ""), CMD_MAX)}
    if tool == "WebFetch":
        return {"url": tool_input.get("url")}
    return {"keys": sorted(tool_input.keys())[:10]}


def is_error(response):
    if isinstance(response, dict):
        return bool(response.get("is_error") or response.get("error") or response.get("interrupted"))
    return False


def hook():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    root, marker = find_marker(data.get("cwd"))
    if not marker:
        return
    try:
        with open(marker, encoding="utf-8") as fh:
            run = json.load(fh)
        journal = run["journal"]
    except Exception:
        return
    event = data.get("hook_event_name", "")
    entry = {
        "ts": now(),
        "event": event,
        "session": data.get("session_id"),
        "agent": data.get("agent_type") or "main",
    }
    if data.get("agent_id"):
        entry["agent_id"] = data["agent_id"]
    if event == "PostToolUse":
        tool = data.get("tool_name", "")
        response = data.get("tool_response")
        entry["tool"] = tool
        entry.update(summarize_input(tool, data.get("tool_input"), root))
        try:
            entry["output_chars"] = len(json.dumps(response, ensure_ascii=False))
        except Exception:
            pass
        if is_error(response):
            entry["error"] = True
    elif event == "UserPromptSubmit":
        prompt = str(data.get("prompt", ""))
        if prompt.lstrip().startswith("<task-notification>"):
            entry["notification"] = True
        entry["prompt_chars"] = len(prompt)
        entry["prompt"] = redact(prompt, PROMPT_MAX)
    elif event == "SessionStart":
        entry["source"] = data.get("source")
    elif event == "PreCompact":
        entry["trigger"] = data.get("trigger")
    elif event == "SessionEnd":
        entry["reason"] = data.get("reason")
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    fd = os.open(journal, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


# --- start / end / status ------------------------------------------------------------------


def context():
    repo = os.environ.get("REPO_ROOT")
    state = os.environ.get("STATE_DIR")
    if not repo or not state:
        sys.exit("ERROR: run through run-log.sh (REPO_ROOT/STATE_DIR not set).")
    runs = state if os.path.isabs(state) else os.path.join(repo, state)
    return repo, os.path.join(runs, "runs"), os.path.join(repo, MARKER_REL)


def read_marker(marker):
    try:
        with open(marker, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None


def append(journal, entry):
    with open(journal, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def start(run_id):
    repo, runs, marker = context()
    active = read_marker(marker)
    if active and active["id"] != run_id:
        print(f"REFUSED: run {active['id']} is still active (started {active['started']}). "
              f"Close it with `run-log.sh end {active['id']}` first, or ask the user.")
        return 3
    run_dir = os.path.join(runs, run_id)
    os.makedirs(run_dir, exist_ok=True)
    journal = os.path.join(run_dir, "journal.jsonl")
    if active:
        append(journal, {"ts": now(), "event": "run_resumed", "agent": "main"})
        print(f"Run {run_id} already active; resumed. Journal: {rel(journal, repo)}")
        return 0
    reopened = os.path.exists(os.path.join(run_dir, "SUMMARY.md"))
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    with open(marker, "w", encoding="utf-8") as fh:
        json.dump({"id": run_id, "started": now(), "journal": journal}, fh)
    append(journal, {"ts": now(), "event": "run_reopened" if reopened else "run_started", "agent": "main"})
    print(f"Run {run_id} {'reopened' if reopened else 'started'}. Journal: {rel(journal, repo)}")
    return 0


def load(journal):
    events = []
    with open(journal, encoding="utf-8") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
    return events


def duration(first, last):
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    seconds = int((datetime.strptime(last, fmt) - datetime.strptime(first, fmt)).total_seconds())
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return out


def summary(run_id, events, repo):
    events = [e for e in events if not e.get("event", "").startswith("run_")]
    tools = [e for e in events if e.get("event") == "PostToolUse"]
    sessions = sorted({e["session"] for e in events if e.get("session")})
    per_agent = defaultdict(Counter)
    for e in tools:
        per_agent[e.get("agent", "main")]["calls"] += 1
        per_agent[e.get("agent", "main")]["errors"] += 1 if e.get("error") else 0
    launched = Counter(e.get("subagent_type") for e in tools if e.get("tool") in ("Agent", "Task"))
    edited = sorted({e["file"] for e in tools if e.get("tool") in ("Edit", "Write", "MultiEdit", "NotebookEdit") and e.get("file")})
    reads = Counter(e["file"] for e in tools if e.get("tool") == "Read" and e.get("file"))
    errors = [e for e in tools if e.get("error")]
    lines = [
        f"# Run {run_id}",
        "",
        f"- Period: {events[0]['ts']} → {events[-1]['ts']} ({duration(events[0]['ts'], events[-1]['ts'])})",
        f"- Sessions: {', '.join(sessions) or 'none'}",
        f"- Captured events: {len(events)}; tool calls: {len(tools)}; failed tool calls: {len(errors)}",
        f"- User prompts: {sum(1 for e in events if e.get('event') == 'UserPromptSubmit' and not e.get('notification'))}; "
        f"compactions: {sum(1 for e in events if e.get('event') == 'PreCompact')}",
        "",
        "## Tool calls per agent",
        "",
        *table(["Agent", "Tool calls", "Failed"],
               [(a, c["calls"], c["errors"]) for a, c in sorted(per_agent.items(), key=lambda i: -i[1]["calls"])]),
        "",
        "## Tool calls per tool",
        "",
        *table(["Tool", "Calls"], Counter(e.get("tool") for e in tools).most_common()),
        "",
        "## Subagents launched",
        "",
        *(table(["Subagent type", "Launches"], launched.most_common()) if launched else ["None."]),
        "",
        "## Files read more than once",
        "",
        *(table(["File", "Reads"], [(f, n) for f, n in reads.most_common(15) if n > 1]) if any(n > 1 for n in reads.values()) else ["None."]),
        "",
        f"## Files written ({len(edited)})",
        "",
        *([f"- `{f}`" for f in edited] or ["None."]),
        "",
        "## Failed tool calls",
        "",
        *([f"- {e['ts']} {e.get('agent')} {e.get('tool')}: `{e.get('command') or e.get('file') or ''}`" for e in errors[:30]] or ["None."]),
        "",
        "## Measured usage (from the session transcripts)",
        "",
    ]
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage-from-transcripts.py")
    for session in sessions:
        result = subprocess.run([sys.executable, "-I", script, session], cwd=repo, capture_output=True, text=True)
        lines.append(f"### Session {session}")
        lines.append("")
        lines.append(result.stdout.strip() if result.returncode == 0 and result.stdout.strip()
                     else "Not measured: " + ((result.stderr or result.stdout).strip().splitlines() or ["no output"])[-1][:300])
        lines.append("")
    return "\n".join(lines)


def end(run_id):
    repo, runs, marker = context()
    active = read_marker(marker)
    if not active or active["id"] != run_id:
        print(f"REFUSED: no active run {run_id}" + (f" (active run: {active['id']})." if active else "."))
        return 3
    journal = active["journal"]
    events = load(journal) if os.path.exists(journal) else []
    captured = [e for e in events if not e.get("event", "").startswith("run_")]
    append(journal, {"ts": now(), "event": "run_ended", "agent": "main"})
    os.remove(marker)
    if not captured:
        print(f"Run {run_id} closed, but REFUSED a summary: the journal captured no event, so the plugin "
              f"hooks did not run (plugin not enabled in this session, or python3 missing).")
        return 3
    path = os.path.join(os.path.dirname(journal), "SUMMARY.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(summary(run_id, captured, repo) + "\n")
    print(f"Run {run_id} closed: {len(captured)} events. Summary: {rel(path, repo)}")
    return 0


def status():
    repo, _, marker = context()
    active = read_marker(marker)
    if not active:
        print("No active run.")
        return 0
    journal = active["journal"]
    count = sum(1 for _ in open(journal, encoding="utf-8")) if os.path.exists(journal) else 0
    print(f"Active run {active['id']} since {active['started']}: {count} events in {rel(journal, repo)}")
    return 0


def main():
    args = sys.argv[1:]
    if args[:1] == ["hook"]:
        try:
            hook()
        except Exception:
            pass
        return 0
    if args[:1] == ["status"]:
        return status()
    if len(args) == 2 and args[0] in ("start", "end"):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", args[1]):
            print(f"ERROR: invalid run ID {args[1]!r}")
            return 2
        return start(args[1]) if args[0] == "start" else end(args[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
