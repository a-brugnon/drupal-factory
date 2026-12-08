#!/usr/bin/env python3
"""drupal-factory live dashboard: event emitter, local server and test report renderer.

  dashboard.py emit <run-id> [--ticket K] --status S [--phase P] [--agent A] [--slices 2/4]
                    [--level warn|error] [--url U] [--branch B] [message...]
  dashboard.py serve [--port N]
  dashboard.py report <run-id>        renders <run>/test-report.md to <run>/test-report.html

Events live in <STATE_DIR>/runs/<run-id>/events.jsonl, one JSON object per line. The server is
read-only, binds 127.0.0.1 and serves the files of the project it was started for.
Environment: REPO_ROOT, STATE_DIR (set by scripts/lib/profile.sh), FACTORY_ROOT.
"""
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STATUSES = ("queued", "planning", "awaiting-user", "implementing", "reviewing", "committed", "mr", "done", "blocked", "failed", "info")
RUN_ID = re.compile(r"^[A-Za-z0-9][\w.-]*$")
FIELDS = ("ticket", "phase", "agent", "slices", "level", "url", "branch")


def runs_dir():
    repo = Path(os.environ["REPO_ROOT"])
    state = Path(os.environ.get("STATE_DIR", ".claude/state/orchestrating-epic-tickets"))
    return (state if state.is_absolute() else repo / state) / "runs"


def now():
    moment = datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def emit(argv):
    if not argv or not RUN_ID.match(argv[0]):
        print("usage: emit-event.sh <run-id> [--ticket K] --status S [--phase P] [--agent A] [--slices N/M] [--level L] [--url U] [--branch B] [message]", file=sys.stderr)
        return 2
    event = {"ts": now(), "run": argv[0]}
    message = []
    rest = argv[1:]
    i = 0
    while i < len(rest):
        if rest[i] == "--status" and i + 1 < len(rest):
            event["status"] = rest[i + 1]
            i += 2
        elif rest[i].startswith("--") and rest[i][2:] in FIELDS and i + 1 < len(rest):
            event[rest[i][2:]] = rest[i + 1]
            i += 2
        elif rest[i].startswith("--"):
            print(f"emit-event: unknown option {rest[i]}", file=sys.stderr)
            return 2
        else:
            message.append(rest[i])
            i += 1
    if event.get("status") not in STATUSES:
        print(f"emit-event: --status must be one of {', '.join(STATUSES)}", file=sys.stderr)
        return 2
    if event.get("level") not in (None, "warn", "error"):
        print("emit-event: --level must be warn or error", file=sys.stderr)
        return 2
    if message:
        event["message"] = " ".join(message)[:400]
    try:
        run = runs_dir() / argv[0]
        run.mkdir(parents=True, exist_ok=True)
        fd = os.open(run / "events.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(event, ensure_ascii=False) + "\n").encode())
        finally:
            os.close(fd)
    except OSError as exc:
        print(f"emit-event: write failed ({exc}); continuing", file=sys.stderr)
    return 0


def inline(text):
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', text)
    return text


def render_markdown(source):
    """Restricted markdown: #/##/### headings, > lead, paragraphs, bullets, `- [ ]` checks with
    indented `Expected:` / `Source:` sub-bullets, pipe tables, **bold**, `code`, [text](https url)."""
    lines = source.splitlines()
    out = []
    state = {"section": False, "check": 0, "list": False}
    title = "Test report"
    i = 0

    def close_list():
        if state["list"]:
            out.append("</ul>")
            state["list"] = False

    def close_section():
        close_list()
        if state["section"]:
            out.append("</section>")
            state["section"] = False

    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            close_list()
            i += 1
            continue
        if line.startswith("# "):
            title = line[2:].strip()
            i += 1
            continue
        if line.startswith("## "):
            close_section()
            out.append(f'<section class="card"><h2>{inline(line[3:])} <span class="prog"></span></h2>')
            state["section"] = True
            i += 1
            continue
        if line.startswith("### "):
            close_list()
            out.append(f'<h3 class="tk">{inline(line[4:])}</h3>')
            i += 1
            continue
        if line.startswith("> "):
            close_list()
            out.append(f'<p class="lead">{inline(line[2:])}</p>')
            i += 1
            continue
        if line.startswith("|"):
            close_list()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            head, body = rows[0], rows[1:]
            out.append('<div class="tw"><table><thead><tr>' + "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr></thead><tbody>")
            for r in body:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
            out.append("</tbody></table></div>")
            continue
        check = re.match(r"^- \[( |x|X)\] (.+)$", line)
        if check:
            close_list()
            state["check"] += 1
            cid = f"c{state['check']}"
            details = []
            i += 1
            while i < len(lines) and re.match(r"^\s{2,}- ", lines[i]):
                details.append(lines[i].strip()[2:])
                i += 1
            parts = [f'<div class="chk"><input type="checkbox" id="{cid}"{" checked" if check.group(1) != " " else ""}>'
                     f'<label for="{cid}" class="do">{inline(check.group(2))}</label>']
            for d in details:
                low = d.lower()
                if low.startswith("expected:"):
                    parts.append(f'<div class="exp">{inline(d[9:].strip())}</div>')
                elif low.startswith("source:"):
                    tag = '<span class="tag notrun">not run</span>' if "not run" in low else ""
                    tag += '<span class="tag risk">to confirm</span>' if "decision" in low else ""
                    parts.append(f'<div class="src">{tag}{inline(d)}</div>')
                else:
                    parts.append(f'<div class="exp">{inline(d)}</div>')
            parts.append("</div>")
            out.append("".join(parts))
            continue
        bullet = re.match(r"^[-*] (.+)$", line)
        if bullet:
            if not state["list"]:
                out.append('<ul class="plain">')
                state["list"] = True
            out.append(f"<li>{inline(bullet.group(1))}</li>")
            i += 1
            continue
        close_list()
        out.append(f"<p>{inline(line)}</p>")
        i += 1
    close_section()
    return title, "\n".join(out)


def report_page(run_id, source):
    title, body = render_markdown(source)
    template = (Path(os.environ["FACTORY_ROOT"]) / "dashboard" / "report.html").read_text(encoding="utf-8")
    return (template.replace("{{TITLE}}", html.escape(title)).replace("{{BODY}}", body)
            .replace("{{KEY}}", html.escape(f"drupal-factory-report-{run_id}")))


def report(argv):
    if not argv or not RUN_ID.match(argv[0]):
        print("usage: dashboard.sh report <run-id>", file=sys.stderr)
        return 2
    run = runs_dir() / argv[0]
    source = run / "test-report.md"
    if not source.is_file():
        print(f"ERROR: {source} not found: write the test report first (references/test-report.md).", file=sys.stderr)
        return 3
    target = run / "test-report.html"
    target.write_text(report_page(argv[0], source.read_text(encoding="utf-8")), encoding="utf-8")
    print(target)
    return 0


class Handler(BaseHTTPRequestHandler):
    server_version = "drupal-factory-dashboard"

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def run_param(self, query):
        run = (query.get("run") or [""])[0]
        return run if RUN_ID.match(run) else None

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        base = runs_dir()
        if url.path == "/":
            page = (Path(os.environ["FACTORY_ROOT"]) / "dashboard" / "index.html").read_bytes()
            return self.send(200, page, "text/html; charset=utf-8")
        if url.path == "/api/runs":
            runs = []
            if base.is_dir():
                for d in base.iterdir():
                    events = d / "events.jsonl"
                    if events.is_file():
                        runs.append({"id": d.name, "mtime": events.stat().st_mtime, "report": (d / "test-report.md").is_file()})
            runs.sort(key=lambda r: -r["mtime"])
            return self.send(200, json.dumps(runs), "application/json")
        run = self.run_param(query)
        if url.path == "/report":
            source = base / run / "test-report.md" if run else None
            if not source or not source.is_file():
                return self.send(404, "no test report for this run", "text/plain")
            return self.send(200, report_page(run, source.read_text(encoding="utf-8")), "text/html; charset=utf-8")
        if url.path == "/stream" and run:
            return self.stream(base / run / "events.jsonl")
        self.send(404, "not found", "text/plain")

    def stream(self, path):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        offset = 0
        buffer = b""
        idle = 0
        try:
            while True:
                if path.is_file():
                    size = path.stat().st_size
                    if size < offset:
                        offset = 0
                        buffer = b""
                    if size > offset:
                        with open(path, "rb") as fh:
                            fh.seek(offset)
                            buffer += fh.read(size - offset)
                        offset = size
                        *lines, buffer = buffer.split(b"\n")
                        for line in lines:
                            if line.strip():
                                self.wfile.write(b"data: " + line + b"\n\n")
                        self.wfile.flush()
                        idle = 0
                time.sleep(0.5)
                idle += 1
                if idle % 40 == 0:
                    self.wfile.write(b": ka\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


def serve(argv):
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 4777
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main():
    commands = {"emit": emit, "serve": serve, "report": report}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print(__doc__, file=sys.stderr)
        return 2
    return commands[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
