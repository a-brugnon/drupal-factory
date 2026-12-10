#!/usr/bin/env python3
"""Renders the security audit report (report.json) as ONE static, standalone HTML page.

No server, no script, no external resource: the page carries its own CSS and a Content-Security-Policy that forbids
anything else. Every value is HTML-escaped. Shareable as a file (like test-report.html).
"""
import html
import sys

LEVEL_CLASS = {"maintenant": "now", "demain": "tomorrow", "semaine-prochaine": "week", "rien-a-faire-urgent": "calm"}
SEV_CLASS = {"critical": "sev-critical", "high": "sev-high", "moderate": "sev-moderate", "low": "sev-low", "unknown": "sev-unknown"}

CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--fg:#1c2330;--mute:#5b6577;--line:#d9dee7;--now:#b3261e;--tomorrow:#c25a00;--week:#8a6d00;--calm:#2e6b3f;--chip:#eef1f6}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--fg:#e6e9ef;--mute:#9aa4b5;--line:#2c3442;--now:#ff7b72;--tomorrow:#ffa657;--week:#e3b341;--calm:#56d364;--chip:#262d3a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.1rem;margin:0}
.meta{color:var(--mute);font-size:.85rem}.meta code{word-break:break-all}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:18px 0}
.tile{background:var(--card);border:1px solid var(--line);border-left-width:6px;border-radius:8px;padding:10px 14px}
.tile b{font-size:1.6rem;display:block}.tile.now{border-left-color:var(--now)}.tile.tomorrow{border-left-color:var(--tomorrow)}.tile.week{border-left-color:var(--week)}.tile.calm{border-left-color:var(--calm)}
.warn{background:var(--card);border:1px solid var(--tomorrow);border-radius:8px;padding:8px 14px;margin:8px 0;font-size:.9rem}
section.level{margin:28px 0}section.level>header{display:flex;gap:10px;align-items:baseline;border-bottom:3px solid var(--line);padding-bottom:6px;margin-bottom:10px}
section.now>header{border-color:var(--now)}section.tomorrow>header{border-color:var(--tomorrow)}section.week>header{border-color:var(--week)}section.calm>header{border-color:var(--calm)}
.hint{color:var(--mute);font-size:.85rem}
article.action{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:10px 0}
.head{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.pkg{font-weight:700;font-size:1.05rem;font-family:ui-monospace,Menlo,Consolas,monospace}
.versions{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9rem}
.chip{display:inline-block;background:var(--chip);border-radius:999px;padding:1px 9px;font-size:.78rem;border:1px solid var(--line)}
.chip.dev{border-color:var(--week);color:var(--week);font-weight:700}.chip.merge{border-color:var(--now);color:var(--now);font-weight:700}
.chip.sev-critical{color:var(--now);border-color:var(--now);font-weight:700}.chip.sev-high{color:var(--tomorrow);border-color:var(--tomorrow);font-weight:700}
.chip.warn{border-color:var(--tomorrow);color:var(--tomorrow)}
details{margin:6px 0}summary{cursor:pointer;color:var(--mute);font-size:.9rem}summary:hover{color:var(--fg)}
ul{margin:6px 0 6px 20px;padding:0}li{margin:2px 0}.ev{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.8rem;word-break:break-word}
.cmd{background:var(--chip);border-radius:6px;padding:4px 8px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.85rem;display:inline-block;margin:4px 0}
table{border-collapse:collapse;width:100%;font-size:.85rem}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
a{color:inherit}footer{margin-top:40px;color:var(--mute);font-size:.8rem}
@media print{details>*{display:block}details{break-inside:avoid}body{background:#fff}}
"""


def e(x):
    return html.escape("" if x is None else str(x), quote=True)


def chip(text, cls=""):
    return f'<span class="chip {cls}">{e(text)}</span>'


def versions_line(a):
    parts = []
    for role, inst in a["installed"].items():
        parts.append(f"{e(role)} {e(inst)}")
    return " ; ".join(parts) + f' &rarr; <b>{e(a["target"] or "aucun correctif connu")}</b>'


def render_action(a, grid):
    v = a["verdict"]
    sev = grid["severity_labels_fr"]
    badges = [chip("dev", "dev") if a["dev"] else chip("prod")]
    if a["dev"]:
        badges[0] = chip("dev", "dev")
    scope = {"both": "prod + branche courante", "prod": "prod seulement", "current": "branche courante seulement"}
    badges.append(chip(scope.get(a["scope"], a["scope"])) if a["scope"] in scope else chip(a["scope"]))
    if a["before_merge"]:
        badges.append(chip("à corriger avant merge", "merge"))
    badges.append(chip("gravité " + sev[a["severity_max"]], SEV_CLASS[a["severity_max"]]))
    if a["jump"] == "majeur":
        badges.append(chip("saut majeur", "warn"))
    if any(a["triage"]["patches"].values()) or a["triage"]["collateral_patches"]:
        badges.append(chip("patchs locaux", "warn"))
    if a["triage"]["fix_flags"]["fix_blocked"]:
        badges.append(chip("correctif bloqué" if a["target"] else "pas de correctif", "warn"))
    elif a.get("unblock_with"):
        badges.append(chip("action composite : parent + paquet", "warn"))
    if a["triage"]["watched"]:
        badges.append(chip("surveillé"))
    if v["provisional"]:
        badges.append(chip("provisoire : analyse ciblée à faire", "warn"))
    if v.get("stale"):
        badges.append(chip("verdict périmé", "warn"))
    badges.append(chip("verdict : " + v["source"]))

    adv_rows = []
    for adv in a["advisories"]:
        link = f'<a href="{e(adv["link"])}" rel="noopener noreferrer">{e(adv["link"])}</a>' if adv.get("link") else ""
        adv_rows.append(
            f"<tr><td>{e(adv['id'])}</td><td>{e(adv['title'])}</td><td>{e(sev[adv['severity']])}"
            f"<br><span class='hint'>({e(adv['severity_from'])})</span></td><td>{e(adv.get('cve') or '')}</td>"
            f"<td>{e(', '.join(adv['branches']))}</td><td>{link}</td></tr>")
    reasons = "".join(f"<li>{e(r)}</li>" for r in v["reasons"])
    evid = "".join(f"<li class='ev'><b>{e(x['kind'])}</b> {e(x['detail'])}</li>" for x in v["evidence"])
    sig = v["signature"]
    checks = ""
    if v.get("critical_checks"):
        rows = "".join(
            f"<tr><td>{e(c['id'])}</td><td>{e(c['title'])}</td><td>{e('vérifié' if c['status'] == 'verified' else 'non vérifiable')}</td>"
            f"<td>{e(c['reachable_by'])}</td><td>{e(c.get('why') or '')}{'<br>' if c.get('why') else ''}<span class='ev'>{e(' ; '.join(str(x) for x in c['evidence']))}</span></td></tr>"
            for c in v["critical_checks"])
        checks = (f"<details open><summary>Atteignabilité des avis critiques ({len(v['critical_checks'])})</summary><table><thead><tr><th>Avis</th><th>Titre</th>"
                  f"<th>Statut</th><th>Atteignable par</th><th>Preuve</th></tr></thead><tbody>{rows}</tbody></table></details>")
    unblock = ""
    if a.get("blocked_by") or a.get("unresolved_blockers"):
        bl = "".join(f"<li>{e(b['by'])}{' ' + e(b['version']) if b.get('version') else ''} impose <code>{e(b['constraint'])}</code></li>" for b in a["blocked_by"])
        ups = a.get("unblock_with") or []
        parts = []
        for u in ups:
            parts.append(f"<li><b>{e(u['package'])}</b> {e(u['installed'])} &rarr; {e(u['version'])} (<code>{e(u['constraint'])}</code>, saut {e(u['jump'])}"
                         f"{', profondeur ' + str(u['depth']) if u['depth'] > 1 else ''}) débloque {e(u['unblocks'])}</li>")
        if ups:
            ok = {True: "confirmé par la simulation de l'ensemble", False: "simulation non concluante", None: "simulation indisponible"}[ups[0]["validated_by_dry_run"]]
            tail = f"<p>Action composite, débloquée par la mise à jour conjointe de :</p><ul>{''.join(parts)}</ul><p>{e(ok)}.</p>"
        else:
            tail = ""
        for x in a.get("unresolved_blockers") or []:
            tail += f"<p><b>Bloqué</b> : {e(x['by'])} impose <code>{e(x['constraint'])}</code> ; {e(x['reason'])}.</p>"
        unblock = f"<details open><summary>Contrainte à lever{' (action composite)' if ups else ''}</summary><ul>{bl}</ul>{tail}</details>"
    return f"""<article class="action" id="{e(a['slug'])}">
<div class="head"><span class="pkg">{e(a['package'])}</span><span class="versions">{versions_line(a)}</span></div>
{('<div class="head"><span class="hint">Mis à jour avec :</span>' + ''.join(chip(u['package'] + ' ' + u['installed'] + ' → ' + u['version'], 'warn') for u in a['unblock_with']) + '</div>') if a.get('unblock_with') else ''}
<div class="head">{''.join(badges)}</div>
<div class="cmd">{e(a['command'])}</div>
{unblock}{checks}
<details><summary>{a['advisory_count']} avis</summary>
<table><thead><tr><th>Identifiant</th><th>Titre</th><th>Gravité</th><th>CVE</th><th>Branches</th><th>Lien</th></tr></thead><tbody>{''.join(adv_rows)}</tbody></table></details>
<details open><summary>Raisons du verdict ({len(v['reasons'])})</summary><ul>{reasons}</ul></details>
<details><summary>Preuves ({len(v['evidence'])})</summary><ul>{evid}</ul></details>
<div class="meta">Verdict signé : <code>{e(sig['digest'])}</code> le {e(sig['generated_at'])}, grille <code>{e(sig['grid_sha'])}</code>,
lock {e(', '.join(f'{r} {h[:12]}' for r, h in sig['lock_sha'].items()))}</div>
</article>"""


def render(report, grid):
    labels, levels = grid["labels_fr"], list(reversed(grid["levels"]))
    hints = {
        "maintenant": "Exploit connu, ou faille critique prouvée atteignable : à traiter sans attendre.",
        "demain": "Important, mais pas à patcher le soir même (les correctifs Drupal sortent le soir, heure française).",
        "semaine-prochaine": "À planifier dans la semaine qui vient.",
        "rien-a-faire-urgent": "Exposition faible ou nulle : à prendre avec la prochaine mise à jour courante.",
    }
    s = report["summary"]
    live = [a for a in report["actions"] if not a["ignored"]]
    tiles = "".join(
        f'<div class="tile {LEVEL_CLASS[lv]}"><b>{s["by_level"].get(lv, 0)}</b>{e(labels[lv])}</div>' for lv in levels)
    tiles += f'<div class="tile"><b>{s["actions"]}</b>actions pour {s["advisories"]} avis</div>'
    br = "".join(
        f"<li><b>{e(r)}</b> : <code>{e(b['name'])}</code> @ <code>{e(b['rev'][:12])}</code>, composer.lock sha256 <code>{e(b['lock_sha256'][:16])}</code></li>"
        for r, b in report["branches"].items())
    warn = "".join(f'<div class="warn">{e(w)}</div>' for w in report["warnings"])
    notes = "".join(f"<li>{e(n)}</li>" for n in report["notes"])
    secs = []
    for lv in levels:
        items = [a for a in live if a["verdict"]["level"] == lv]
        body = "".join(render_action(a, grid) for a in items) or '<p class="hint">Aucune action à ce niveau.</p>'
        secs.append(f'<section class="level {LEVEL_CLASS[lv]}"><header><h2>{e(labels[lv])} ({len(items)})</h2><span class="hint">{e(hints[lv])}</span></header>{body}</section>')
    ign = [a for a in report["actions"] if a["ignored"]]
    if ign:
        rows = "".join(f"<tr><td class='pkg'>{e(a['package'])}</td><td>{a['advisory_count']} avis</td><td>{e(a['ignored'])}</td></tr>" for a in ign)
        secs.append(f'<section class="level calm"><header><h2>Ignorés par le profil ({len(ign)})</h2><span class="hint">Raison obligatoire dans SECURITY_IGNORE_PACKAGES, hors code retour.</span></header><table><tbody>{rows}</tbody></table></section>')
    csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Audit de sécurité des modules{(' : ' + e(report['project'])) if report['project'] else ''}</title>
<style>{CSS}</style></head>
<body><main>
<h1>Audit de sécurité des mises à jour</h1>
<div class="meta">{e(report['project'])} &middot; généré le {e(report['generated_at'])} (UTC) &middot; lecture seule &middot; hash du rapport <code>{e(report['report_hash'])}</code> &middot; code retour {s['exit_code']}</div>
<div class="summary">{tiles}</div>
<ul class="meta">{br}</ul>
{warn}
<p class="hint">Une ligne = une action de mise à jour (un <code>composer update</code>). Les délais sont informatifs, pas des échéances.
Branche courante seulement = à corriger avant merge. Badge <i>dev</i> : paquet de développement, affiché quand même car un déploiement sans <code>--no-dev</code> l'embarquerait.</p>
{''.join(secs)}
<details><summary>Notes de génération</summary><ul>{notes}</ul></details>
<footer>drupal-factory, commande module-security-audit &middot; grille <code>{e(report['plugin']['grid_sha'])}</code> ({e(report['plugin']['grid'])}) &middot; page statique autonome, aucune ressource externe, aucun script.</footer>
</main></body></html>
"""


if __name__ == "__main__":
    import json
    rep = json.load(open(sys.argv[1]))
    g = json.load(open(sys.argv[2]))
    print(render(rep, g))
