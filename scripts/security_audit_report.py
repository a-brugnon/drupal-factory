#!/usr/bin/env python3
"""Renders the security audit report (report.json) as ONE static, standalone HTML page.

No server, no script, no external resource: the page carries its own CSS and a Content-Security-Policy that forbids
anything else. Every value is HTML-escaped. Shareable as a file (like test-report.html).

Reading order: summary banner (what to do now), overview table of the actions, then one card per action (plain-language
verdict, short reasons, composite box); heavy material (advisories by severity, proofs, full analysis) is folded.
Only native HTML/CSS interactions (details, anchors): no script.
"""
import html
import sys

LEVEL_CLASS = {"now": "now", "tomorrow": "tomorrow", "next-week": "week", "not-urgent": "calm"}
SEV_CLASS = {"critical": "sev-critical", "high": "sev-high", "moderate": "sev-moderate", "low": "sev-low", "unknown": "sev-unknown"}
# Text symbols next to the colour: severity and level never rely on colour alone.
LEVEL_ICON = {"now": "■", "tomorrow": "▲", "next-week": "●", "not-urgent": "○"}
SEV_ICON = {"critical": "◆", "high": "▲", "moderate": "●", "low": "▽", "unknown": "?"}
SEV_ORDER = ["critical", "high", "moderate", "low", "unknown"]
CLASS_LABEL = {"rce": "remote code execution", "xss": "script injection (XSS)", "ssti": "template injection",
               "ssrf": "server-side request forgery", "path-traversal": "access to unintended files", "access-bypass": "access bypass",
               "dos": "denial of service", "injection": "injection", "other": "other"}
REACH_LABEL = {"anonymous": "an anonymous visitor", "authenticated": "a logged-in user", "admin": "an administrator"}
RISK_LABEL = {"low": "low", "medium": "medium", "high": "high"}

CSS = """
:root{color-scheme:light dark;--bg:#f4f5f8;--card:#fff;--fg:#1a2030;--mute:#4f5a6e;--line:#d5dae4;--chip:#eceff5;--link:#0b57b0;
--now:#dc3c3d;--tomorrow:#f18a59;--week:#fbb315;--calm:#0aac23;--ok:#006c10}
@media (prefers-color-scheme:dark){:root{--bg:#121316;--card:#191919;--fg:#ececf0;--mute:#a7adbb;--line:#33363f;--chip:#262932;--link:#8ab4f8;--ok:#53c556}}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 64px}h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.15rem;margin:32px 0 10px}h3{font-size:1rem;margin:0}
.meta{color:var(--mute);font-size:.85rem}.hint{color:var(--mute);font-size:.85rem}code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9em;word-break:break-all}
a{color:var(--link)}
/* level + severity markers: symbol + word + colour */
.mk{display:inline-flex;gap:5px;align-items:center;white-space:nowrap;font-weight:600}.mk i{font-style:normal;font-size:.9em;line-height:1}
.now i{color:var(--now)}.tomorrow i{color:var(--tomorrow)}.week i{color:var(--week)}.calm i{color:var(--calm)}
.sev-critical i{color:var(--now)}.sev-high i{color:var(--tomorrow)}.sev-moderate i{color:var(--week)}.sev-low i{color:var(--calm)}.sev-unknown i{color:var(--mute)}
/* banner */
.banner{background:var(--card);border:1px solid var(--line);border-left:8px solid var(--calm);border-radius:10px;padding:14px 18px;margin:16px 0}
.banner.now{border-left-color:var(--now)}.banner.tomorrow{border-left-color:var(--tomorrow)}
.banner h2{margin:0 0 8px;font-size:1.15rem}.banner ul{list-style:none;margin:0;padding:0}.banner li{margin:10px 0;padding-top:10px;border-top:1px solid var(--line)}.banner li:first-child{border:0;padding:0}
.todo{font-weight:600}.why{color:var(--mute);display:block}
.cmd{background:var(--chip);border:1px solid var(--line);border-radius:6px;padding:3px 8px;font:.85rem ui-monospace,Menlo,Consolas,monospace;display:inline-block;margin:4px 0;word-break:break-all}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}
.tile{background:var(--card);border:1px solid var(--line);border-top:5px solid var(--line);border-radius:8px;padding:8px 14px}
.tile b{font-size:1.7rem;display:block;line-height:1.2}.tile.now{border-top-color:var(--now)}.tile.tomorrow{border-top-color:var(--tomorrow)}.tile.week{border-top-color:var(--week)}.tile.calm{border-top-color:var(--calm)}
.tile .mk{white-space:normal}.tile.zero{opacity:.7}.tile small{display:block;color:var(--mute)}
.sevbar{display:flex;flex-wrap:wrap;gap:6px 16px;margin:4px 0 0}
.warn{background:var(--card);border:1px solid var(--tomorrow);border-radius:8px;padding:8px 14px;margin:8px 0;font-size:.9rem}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.88rem}
th{font-size:.78rem;text-transform:uppercase;letter-spacing:.03em;color:var(--mute)}td,th{border-bottom:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:top}
.ov td:first-child,.ov th:first-child{padding-left:0}.num{text-align:right}
.adv td:nth-child(1),.adv td:nth-child(5){white-space:nowrap}.pkg{font-weight:700;font-family:ui-monospace,Menlo,Consolas,monospace}
/* action card */
article.action{background:var(--card);border:1px solid var(--line);border-left:6px solid var(--line);border-radius:10px;padding:14px 18px;margin:14px 0;scroll-margin-top:12px}
article.action.now{border-left-color:var(--now)}article.action.tomorrow{border-left-color:var(--tomorrow)}article.action.week{border-left-color:var(--week)}article.action.calm{border-left-color:var(--calm)}
.head{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:baseline}.head h3{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:1.05rem}
.versions{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9rem}
.verdict{font-size:1.02rem;margin:10px 0 6px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.chip{display:inline-block;background:var(--chip);border-radius:999px;padding:1px 10px;font-size:.78rem;border:1px solid var(--line)}
.chip.strong{font-weight:700;border-color:var(--fg)}
ul.pts{margin:6px 0 6px 20px;padding:0;max-width:75ch}ul.pts li{margin:3px 0}
.composite{border:2px dashed var(--tomorrow);border-radius:8px;padding:8px 14px;margin:10px 0;background:var(--chip)}
.composite b.t{display:block}.composite ul{margin:4px 0 4px 18px;padding:0}
details{margin:8px 0}summary{cursor:pointer;color:var(--fg);font-size:.9rem;font-weight:600;padding:3px 0}summary:hover{text-decoration:underline}
details>.in{padding:4px 0 4px 14px;border-left:2px solid var(--line)}
.ev{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.78rem;word-break:break-word;color:var(--mute)}
details.group>summary{font-weight:600}.ptsl{margin:4px 0 4px 18px;padding:0;max-width:90ch}.ptsl li{margin:4px 0}
.sig{margin-top:8px}
footer{margin-top:40px;color:var(--mute);font-size:.8rem}
@media (max-width:700px){
 main{padding:16px 10px 48px}article.action,.banner{padding:12px 12px}
 .ov thead{display:none}.ov,.ov tbody,.ov tr,.ov td{display:block;width:100%}.ov tr{border:1px solid var(--line);border-radius:8px;padding:6px 10px;margin:8px 0;background:var(--card)}
 .ov td{border:0;padding:2px 0;text-align:left}.ov td[data-l]::before{content:attr(data-l) ": ";color:var(--mute);font-size:.8rem}.num{text-align:left}
}
@media print{body{background:#fff;color:#000}details>*{display:block}details{break-inside:avoid}article.action,.banner{break-inside:avoid}.tw{overflow:visible}}
"""


def e(x):
    return html.escape("" if x is None else str(x), quote=True)


def chip(text, cls=""):
    return f'<span class="chip {cls}">{e(text)}</span>'


def mark(cls, icon, text):
    return f'<span class="mk {cls}"><i aria-hidden="true">{e(icon)}</i>{e(text)}</span>'


def sev_mark(sev, sev_labels):
    return mark(SEV_CLASS[sev], SEV_ICON[sev], sev_labels[sev])


def level_mark(lv, labels):
    return mark(LEVEL_CLASS[lv], LEVEL_ICON[lv], labels[lv])


def versions_line(a):
    inst = a["installed"]
    vals = list(inst.values())
    cur = vals[0] if len(set(vals)) == 1 else "; ".join(f"{e(r)} {e(v)}" for r, v in inst.items())
    return f'{e(cur) if len(set(vals)) == 1 else cur} &rarr; <b>{e(a["target"] or "no known fix")}</b>'


def scope_text(a):
    kind = "development only" if a["dev"] else "production"
    where = {"both": "prod and current branch", "prod": "prod only", "current": "current branch only"}.get(a["scope"], a["scope"])
    return kind, where


def sev_counts(a):
    c = {}
    for adv in a["advisories"]:
        c[adv["severity"]] = c.get(adv["severity"], 0) + 1
    return c


def checks_by_id(a):
    return {c["id"]: c for c in a["verdict"].get("critical_checks") or []}


def reach_phrase(a):
    cs = a["verdict"].get("critical_checks") or []
    if not cs:
        return None
    ok = [c for c in cs if c["status"] == "verified"]
    who = sorted({REACH_LABEL.get(c["reachable_by"], str(c["reachable_by"])) for c in ok})
    if ok:
        s = f"{len(ok)} critical advisory(ies) reachable by " + " or ".join(who) + " (verified in the code and the configuration)"
        if len(ok) < len(cs):
            s += f"; {len(cs) - len(ok)} unverifiable"
        return s
    return f"{len(cs)} critical advisory(ies) whose reachability could not be verified"


def plain_verdict(a, grid):
    """One plain-language sentence, computed from the data (no LLM)."""
    sev = grid["severity_labels"]
    kinds = [CLASS_LABEL.get(c, c) for c in a["classes"] if c != "other"]
    n = a["advisory_count"]
    s = f"{n} published flaw(s), maximum severity {sev[a['severity_max']].lower()}"
    if kinds:
        s += f" ({', '.join(kinds[:4])}{'…' if len(kinds) > 4 else ''})"
    s += ". "
    r = reach_phrase(a)
    if a["dev"]:
        s += "Development package: it does not reach production if the deployment excludes dev packages. "
    elif r:
        s += r[0].upper() + r[1:] + ". "
    else:
        s += "Package shipped to production. "
    if a.get("unblock_with"):
        s += "The fix also requires updating " + ", ".join(u["package"] for u in a["unblock_with"]) + " in the same operation."
    elif a["target"]:
        s += f"A fix exists: version {a['target']}."
    else:
        s += "No known fix for now."
    return s


def short_points(a, grid):
    sev = grid["severity_labels"]
    t = a["triage"]
    pts = []
    cnt = sev_counts(a)
    pts.append(f"{a['advisory_count']} advisories, by severity: " + ", ".join(f"{sev[k].lower()} {cnt[k]}" for k in SEV_ORDER if k in cnt) + ".")
    if not reach_phrase(a):
        pts.append("Reachability not analysed: the targeted analysis only covers critical advisories.")
    kind, where = scope_text(a)
    pts.append(f"Package: {kind} ({where}).")
    ec = a["verdict"].get("exposure_ceiling")
    if ec:
        pts.append(f"Capped at \"{grid['labels'][ec['max_level']]}\": {ec['text']}"
                   + (f" (level before the ceiling: {grid['labels'][a['verdict']['uncapped_level']]})" if a["verdict"].get("uncapped_level") else ""))
    if t["known_exploited"]:
        pts.append("Active exploitation known.")
    risk = RISK_LABEL.get(t["fix_risk"], t["fix_risk"])
    pts.append(f"Update risk: {risk}" + (" (" + "; ".join(t["fix_risk_reasons"]) + ")" if t["fix_risk_reasons"] else "") + ".")
    if a["jump"] == "major":
        pts.append("Major version jump: test before deploying.")
    if t["fix_flags"]["fix_blocked"] or a.get("unresolved_blockers"):
        pts.append("Fix blocked by a version constraint (see below).")
    if any(t["patches"].values()) or t["collateral_patches"]:
        pts.append("Local patches present: to re-check after the update.")
    return pts[:6]


def one_line(a, grid):
    """Banner line: why, in one short sentence."""
    kinds = [CLASS_LABEL.get(c, c) for c in a["classes"] if c != "other"]
    r = reach_phrase(a)
    why = f"{a['advisory_count']} advisories, severity {grid['severity_labels'][a['severity_max']].lower()}"
    if kinds:
        why += " (" + ", ".join(kinds[:3]) + ")"
    if r and not a["dev"]:
        why += "; reachable by " + " or ".join(sorted({REACH_LABEL.get(c["reachable_by"], str(c["reachable_by"])) for c in a["verdict"]["critical_checks"] if c["status"] == "verified"}) or ["?"])
    return why


def update_target(a):
    return f"{a['package']} {a['target']}" if a["target"] else a["package"]


def render_composite(a):
    ups = a.get("unblock_with") or []
    bl = "".join(f"<li><b>{e(b['by'])}</b>{' ' + e(b['version']) if b.get('version') else ''} requires <code>{e(b['constraint'])}</code> of {e(a['package'])}.</li>"
                 for b in a.get("blocked_by") or [])
    tail = ""
    if ups:
        parts = "".join(
            f"<li><b>{e(u['package'])}</b> {e(u['installed'])} &rarr; {e(u['version'])} ({e(u['jump'])} jump"
            f"{', depth ' + str(u['depth']) if u['depth'] > 1 else ''}): unblocks {e(u['unblocks'])}</li>" for u in ups)
        ok = {True: "confirmed by the simulation of the whole set", False: "simulation inconclusive", None: "simulation unavailable"}[ups[0]["validated_by_dry_run"]]
        chips = "".join(chip(u["package"] + " " + u["installed"] + " → " + u["version"], "strong") for u in ups)
        return (f'<div class="composite"><b class="t">To update together</b>'
                f'<div class="hint">Updated with:</div><div class="chips">{chip(a["package"] + " " + (a["installed"].get("current") or next(iter(a["installed"].values()))) + " → " + str(a["target"]), "strong")}{chips}</div>'
                f"<p>Why: the parent package blocks the fixed version, so a single <code>composer update</code> must move them together.</p><ul>{bl}{parts}</ul>"
                f"<p class='hint'>Composite action: a single ticket. Result: {e(ok)}.</p></div>")
    for x in a.get("unresolved_blockers") or []:
        tail += f"<li><b>Blocked</b>: {e(x['by'])} requires <code>{e(x['constraint'])}</code>; {e(x['reason'])}.</li>"
    if bl or tail:
        return f'<div class="composite"><b class="t">Constraint to lift</b><ul>{bl}{tail}</ul></div>'
    return ""


COLLATERAL_LABEL = {"installed": "added", "upgraded": "updated", "downgraded": "downgraded", "removed": "removed"}


def render_collateral(a):
    """What the simulation moves besides the action's own packages (added, removed, upgraded): folded, open when something is
    added, removed or jumps a major version. Also says which versions the simulation pinned."""
    cl = a.get("collateral") or []
    pins = a.get("pins") or {}
    pf = a.get("pin_failed") or []
    if not cl and not pf:
        return ""  # nothing moves besides the fix: no box (the pinned versions are in the command)
    rows = "".join(
        f"<tr><td>{e(c['package'])}</td><td>{e(COLLATERAL_LABEL.get(c['type'], c['type']))}</td><td>{e(c.get('from') or '—')}</td><td>{e(c.get('to') or '—')}</td>"
        f"<td>{'<b>major</b>' if c.get('major') else e(c.get('jump') or '—')}</td><td>{e(', '.join(c.get('branches') or []))}</td></tr>" for c in cl)
    table = (f'<div class="tw"><table class="adv"><thead><tr><th>Package</th><th>Effect</th><th>Before</th><th>After</th><th>Jump</th><th>Branches</th></tr></thead>'
             f"<tbody>{rows}</tbody></table></div>") if cl else "<p class='hint'>No other package is added, removed or updated.</p>"
    hint = ""
    if pins:
        hint += ("<p class='hint'>Versions pinned by the simulation (temporary constraint, composer.json untouched): "
                 + ", ".join(f"<code>{e(k)} {e(v)}</code>" for k, v in sorted(pins.items())) + ": the lowest fixed version, not the latest published.</p>")
    for x in pf:
        hint += (f"<p class='hint'><b>The pinned resolution failed</b> on {e(x['branch'])}: the unpinned simulation is shown "
                 f"({e((x.get('error') or '').splitlines()[0][:160] if x.get('error') else '')}).</p>")
    loud = any(c["type"] != "upgraded" or c.get("major") for c in cl)
    return (f'<details class="collateral"{" open" if loud else ""}><summary>Collateral effects of the update ({len(cl)})</summary>'
            f'<div class="in">{table}{hint}</div></details>')


def render_advisories(a, grid):
    sev = grid["severity_labels"]
    chk = checks_by_id(a)
    out = []
    for s in SEV_ORDER:
        group = [x for x in a["advisories"] if x["severity"] == s]
        if not group:
            continue
        rows = []
        for adv in group:
            c = chk.get(adv["id"])
            kinds = ", ".join(CLASS_LABEL.get(k, k) for k in adv.get("classes") or []) or "other"
            link = f'<a href="{e(adv["link"])}" rel="noopener noreferrer">{e(adv["id"])}</a>' if adv.get("link") else e(adv["id"])
            reach = e(REACH_LABEL.get(c["reachable_by"], c["reachable_by"])) if c else "—"
            stat = ("verified" if c["status"] == "verified" else "unverifiable") if c else "not analysed"
            rows.append(f"<tr><td>{link}</td><td>{e(kinds)}</td><td>{reach}</td><td>{e(stat)}</td>"
                        f"<td>{e(adv.get('cve') or '')}</td><td>{e(', '.join(adv['branches']))}</td></tr>")
        opened = " open" if s in ("critical", "high") else ""
        out.append(f'<details class="group"{opened}><summary>{sev_mark(s, sev)} ({len(group)})</summary><div class="tw"><table class="adv"><thead><tr><th>Advisory</th><th>Flaw type</th>'
                   f"<th>Reachable by</th><th>Status</th><th>CVE</th><th>Branches</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></details>")
    return "".join(out)


def render_proofs(a):
    v = a["verdict"]
    parts = ""
    if v.get("critical_checks"):
        rows = "".join(
            f"<li><b>{e(c['id'])}</b>: {e('verified' if c['status'] == 'verified' else 'unverifiable')}, reachable by {e(c['reachable_by'])}"
            f"{': ' + e(c['why']) if c.get('why') else ''}<br><span class='ev'>{e('; '.join(str(x) for x in c['evidence']))}</span></li>"
            for c in v["critical_checks"])
        parts += (f"<details><summary>Reachability of the critical advisories: proofs ({len(v['critical_checks'])})</summary>"
                  f"<div class='in'><ul class='ptsl'>{rows}</ul></div></details>")
    if v["evidence"]:
        evid = "".join(f"<li class='ev'><b>{e(x['kind'])}</b> {e(x['detail'])}</li>" for x in v["evidence"])
        parts += f"<details><summary>Other evidence (files, lines, commands) ({len(v['evidence'])})</summary><div class='in'><ul class='ptsl'>{evid}</ul></div></details>"
    if v["reasons"]:
        reasons = "".join(f"<li>{e(r)}</li>" for r in v["reasons"])
        parts += f"<details><summary>Full verdict analysis ({len(v['reasons'])} points)</summary><div class='in'><ul class='ptsl'>{reasons}</ul></div></details>"
    return parts


def render_action(a, grid):
    v = a["verdict"]
    labels = grid["labels"]
    lv = v["level"]
    kind, where = scope_text(a)
    chips = [chip("dev" if a["dev"] else "prod", "strong"), chip(where)]
    if a["before_merge"]:
        chips.append(chip("to fix before merge", "strong"))
    if a["jump"] == "major":
        chips.append(chip("major jump"))
    if any(c["type"] in ("installed", "removed", "downgraded") or c.get("major") for c in a.get("collateral") or []):
        chips.append(chip("collateral: addition/removal/major jump", "strong"))
    if a["triage"]["watched"]:
        chips.append(chip("watched"))
    if v["provisional"]:
        chips.append(chip("provisional: targeted analysis to do", "strong"))
    if v.get("stale"):
        chips.append(chip("verdict stale", "strong"))
    chips.append(chip("verdict: " + v["source"]))
    sig = v["signature"]
    pts = "".join(f"<li>{e(p)}</li>" for p in short_points(a, grid))
    return f"""<article class="action {LEVEL_CLASS[lv]}" id="{e(a['slug'])}">
<div class="head"><h3>{e(a['package'])}</h3><span class="versions">{versions_line(a)}</span>{sev_mark(a['severity_max'], grid['severity_labels'])}</div>
<p class="verdict">{e(plain_verdict(a, grid))}</p>
<div class="chips">{''.join(chips)}</div>
<ul class="pts">{pts}</ul>
{render_composite(a)}
{render_collateral(a)}
<div>Command: <span class="cmd">{e(a['command'])}</span></div>
<details><summary>The {a['advisory_count']} advisories, by severity</summary><div class="in">{render_advisories(a, grid)}</div></details>
{render_proofs(a)}
<div class="meta sig">Signed verdict: <code>{e(sig['digest'])}</code> on {e(sig['generated_at'])}, grid <code>{e(sig['grid_sha'])}</code>,
lock {e(', '.join(f'{r} {h[:12]}' for r, h in sig['lock_sha'].items()))}</div>
</article>"""


def render_overview(live, grid):
    labels, sev = grid["labels"], grid["severity_labels"]
    rows = []
    for a in live:
        kind, where = scope_text(a)
        risk = RISK_LABEL.get(a["triage"]["fix_risk"], a["triage"]["fix_risk"])
        notes = []
        if a.get("unblock_with"):
            notes.append("composite: with " + ", ".join(u["package"] for u in a["unblock_with"]))
        if a["jump"] == "major":
            notes.append("major jump")
        if a["before_merge"]:
            notes.append("before merge")
        if a["verdict"]["provisional"]:
            notes.append("provisional")
        rows.append(
            f'<tr><td data-l="Level">{level_mark(a["verdict"]["level"], labels)}</td>'
            f'<td data-l="Package"><a class="pkg" href="#{e(a["slug"])}">{e(a["package"])}</a></td>'
            f'<td data-l="Version">{versions_line(a)}</td>'
            f'<td class="num" data-l="Advisories">{a["advisory_count"]}</td>'
            f'<td data-l="Max severity">{sev_mark(a["severity_max"], sev)}</td>'
            f'<td data-l="Branches">{e(", ".join(a["branches"]))}</td>'
            f'<td data-l="Prod / dev">{"dev" if a["dev"] else "prod"}</td>'
            f'<td data-l="Fix risk">{e(risk)}{("; " + e("; ".join(notes))) if notes else ""}</td></tr>')
    return ('<div class="tw"><table class="ov"><thead><tr><th>Level</th><th>Package</th><th>Version</th><th class="num">Advisories</th><th>Max severity</th>'
            f'<th>Branches</th><th>Prod / dev</th><th>Fix risk</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def render_banner(live, grid, s):
    labels = grid["labels"]
    urgent = [a for a in live if a["verdict"]["level"] in ("now", "tomorrow")]
    if urgent:
        top = "now" if any(a["verdict"]["level"] == "now" for a in urgent) else "tomorrow"
        items = "".join(
            f'<li><span class="todo">{level_mark(a["verdict"]["level"], labels)}: update <a href="#{e(a["slug"])}">{e(update_target(a))}</a></span>'
            f'<span class="why">{e(one_line(a, grid))}</span><span class="cmd">{e(a["command"])}</span></li>' for a in urgent)
        return f'<div class="banner {top}"><h2>To do first ({len(urgent)})</h2><ul>{items}</ul></div>'
    return ('<div class="banner"><h2>Nothing to do first</h2>'
            f'<span class="why">No action at level \"{e(labels["now"])}\" or \"{e(labels["tomorrow"])}\". '
            'The updates below follow the usual pace.</span></div>')


def render(report, grid):
    labels, levels = grid["labels"], list(reversed(grid["levels"]))
    hints = {
        "now": "Known exploit, or critical flaw proven reachable: handle without waiting.",
        "tomorrow": "Important, but not to patch the same evening (Drupal fixes ship in the evening, French time).",
        "next-week": "To schedule in the coming week.",
        "not-urgent": "Low or no exposure: take it with the next routine update.",
    }
    sev_l = grid["severity_labels"]
    s = report["summary"]
    live = [a for a in report["actions"] if not a["ignored"]]
    live.sort(key=lambda a: (-grid["levels"].index(a["verdict"]["level"]), SEV_ORDER.index(a["severity_max"]), a["package"]))
    tiles = "".join(
        f'<div class="tile {LEVEL_CLASS[lv]}{" zero" if not s["by_level"].get(lv, 0) else ""}"><b>{s["by_level"].get(lv, 0)}</b>{level_mark(lv, labels)}</div>' for lv in levels)
    tiles += f'<div class="tile"><b>{s["actions"]}</b>actions<small>for {s["advisories"]} advisories</small></div>'
    sevtot = {}
    for a in live:
        for k, n in sev_counts(a).items():
            sevtot[k] = sevtot.get(k, 0) + n
    sevbar = "".join(f"<span>{sev_mark(k, sev_l)} <b>{sevtot[k]}</b></span>" for k in SEV_ORDER if k in sevtot)
    br = "".join(
        f"<li><b>{e(r)}</b>: <code>{e(b['name'])}</code> @ <code>{e(b['rev'][:12])}</code>, composer.lock sha256 <code>{e(b['lock_sha256'][:16])}</code></li>"
        for r, b in report["branches"].items())
    warn = "".join(f'<div class="warn">{e(w)}</div>' for w in report["warnings"])
    notes = "".join(f"<li>{e(n)}</li>" for n in report["notes"])
    secs = []
    for lv in levels:
        items = [a for a in live if a["verdict"]["level"] == lv]
        if not items:
            continue
        body = "".join(render_action(a, grid) for a in items)
        secs.append(f'<section class="level {LEVEL_CLASS[lv]}"><h2>{level_mark(lv, labels)} ({len(items)}) <span class="hint">{e(hints[lv])}</span></h2>{body}</section>')
    ign = [a for a in report["actions"] if a["ignored"]]
    if ign:
        rows = "".join(f"<tr><td class='pkg'>{e(a['package'])}</td><td>{a['advisory_count']} advisories</td><td>{e(a['ignored'])}</td></tr>" for a in ign)
        secs.append(f'<section class="level calm"><h2>Ignored by the profile ({len(ign)}) <span class="hint">Reason mandatory in SECURITY_IGNORE_PACKAGES, outside the exit code.</span></h2><div class="tw"><table><tbody>{rows}</tbody></table></div></section>')
    csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Module security audit{(' : ' + e(report['project'])) if report['project'] else ''}</title>
<style>{CSS}</style></head>
<body><main>
<h1>Security update audit</h1>
<div class="meta">{(e(report['project']) + " &middot; ") if report['project'] else ""}verdict established on {e(report['generated_at'])} (UTC) &middot; read only &middot; to redo if a composer.lock changes or new advisories are published</div>
{render_banner(live, grid, s)}
{warn}
<div class="tiles">{tiles}</div>
<div class="sevbar" aria-label="Advisories by severity">{sevbar}</div>
<h2>Overview of the actions</h2>
{render_overview(live, grid) if live else '<p class="hint">No action.</p>'}
<p class="hint">An action = one update (one <code>composer update</code>). \"Now / Tomorrow / Next week / Not urgent\" are priority hints, not deadlines.
\"Current branch only\" = to fix before merge. Severity \"Unknown\": the source does not publish one. \"dev\": development package, shown because a deployment without <code>--no-dev</code> would ship it.</p>
{''.join(secs)}
<details><summary>Audited branches, generation notes and fingerprints</summary><div class="in"><ul class="ptsl">{br}</ul><ul class="ptsl">{notes}</ul>
<p class="meta">Report hash <code>{e(report['report_hash'])}</code> &middot; exit code {s['exit_code']}</p></div></details>
<footer>drupal-factory, module-security-audit command &middot; grid <code>{e(report['plugin']['grid_sha'])}</code> ({e(report['plugin']['grid'])}) &middot; standalone static page, no external resource, no script.</footer>
</main></body></html>
"""


if __name__ == "__main__":
    import json
    rep = json.load(open(sys.argv[1]))
    g = json.load(open(sys.argv[2]))
    print(render(rep, g))
