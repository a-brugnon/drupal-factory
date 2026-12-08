#!/usr/bin/env python3
"""Measured per-agent usage of one orchestrator session, from its transcripts.

Usage: usage-from-transcripts.py <session-id> [<project-transcript-dir>]

Reads the main session transcript and every subagent transcript under
<session-id>/subagents/, and prints a Markdown table: start (UTC), wall time,
tokens (input + cache creation + output; cache reads are listed apart),
tool calls, Bash time and PHPUnit time per agent, then the totals.

The default transcript directory is derived from the repository root the way
Claude Code names it (~/.claude/projects/<path with / replaced by ->).
Hand-logged usage rows drift (missing values, wrong durations), so the
close-out table comes from here.
"""

import glob
import json
import os
import subprocess
import sys
from datetime import datetime


def parse_ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def default_dir():
    root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return os.path.expanduser("~/.claude/projects/" + root.replace("/", "-"))


def measure(path):
    first = last = None
    tokens = cache_read = calls = 0
    bash = phpunit = 0.0
    pending = {}
    with open(path) as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not entry.get("timestamp"):
                continue
            stamp = parse_ts(entry["timestamp"])
            first = first or stamp
            last = stamp
            message = entry.get("message") or {}
            if entry.get("type") == "assistant":
                usage = message.get("usage") or {}
                tokens += sum(usage.get(k) or 0 for k in (
                    "input_tokens", "cache_creation_input_tokens", "output_tokens"))
                cache_read += usage.get("cache_read_input_tokens") or 0
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if block.get("type") == "tool_use":
                    calls += 1
                    if block.get("name") == "Bash":
                        pending[block["id"]] = (stamp, block["input"].get("command", ""))
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                    started, command = pending.pop(block["tool_use_id"])
                    seconds = (stamp - started).total_seconds()
                    bash += seconds
                    if "phpunit" in command:
                        phpunit += seconds
    if first is None:
        return None
    return {
        "start": first, "wall": (last - first).total_seconds(), "tokens": tokens,
        "cache_read": cache_read, "calls": calls, "bash": bash, "phpunit": phpunit,
    }


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    session = sys.argv[1]
    base = sys.argv[2] if len(sys.argv) > 2 else default_dir()
    rows = []
    main_row = measure(os.path.join(base, session + ".jsonl"))
    if main_row:
        rows.append(("orchestrator (main session)", main_row))
    for path in glob.glob(os.path.join(base, session, "subagents", "*.jsonl")):
        meta_path = path[:-len(".jsonl")] + ".meta.json"
        description = os.path.basename(path)
        if os.path.exists(meta_path):
            with open(meta_path) as handle:
                description = json.load(handle).get("description", description)
        row = measure(path)
        if row:
            rows.append((description, row))
    rows.sort(key=lambda item: item[1]["start"])

    print("| Agent | Start (UTC) | Wall | Tokens | Cache read | Tool calls | Bash | PHPUnit |")
    print("|---|---|---|---|---|---|---|---|")
    for name, row in rows:
        print("| {} | {} | {:.1f} min | {:,} | {:,} | {} | {:.1f} min | {:.1f} min |".format(
            name.replace("|", "/"), row["start"].strftime("%m-%d %H:%M"), row["wall"] / 60,
            row["tokens"], row["cache_read"], row["calls"], row["bash"] / 60, row["phpunit"] / 60))
    subagents = [row for name, row in rows if not name.startswith("orchestrator")]
    print()
    print("Subagents: {}, tokens {:,}, cache read {:,}, PHPUnit {:.0f} min (summed; agents overlap)".format(
        len(subagents), sum(r["tokens"] for r in subagents),
        sum(r["cache_read"] for r in subagents), sum(r["phpunit"] for r in subagents) / 60))


if __name__ == "__main__":
    main()
