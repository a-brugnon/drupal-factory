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

LEVEL_CLASS = {"maintenant": "now", "demain": "tomorrow", "semaine-prochaine": "week", "rien-a-faire-urgent": "calm"}
SEV_CLASS = {"critical": "sev-critical", "high": "sev-high", "moderate": "sev-moderate", "low": "sev-low", "unknown": "sev-unknown"}
# Text symbols next to the colour: severity and level never rely on colour alone.
LEVEL_ICON = {"maintenant": "■", "demain": "▲", "semaine-prochaine": "●", "rien-a-faire-urgent": "○"}
SEV_ICON = {"critical": "◆", "high": "▲", "moderate": "●", "low": "▽", "unknown": "?"}
SEV_ORDER = ["critical", "high", "moderate", "low", "unknown"]
CLASS_FR = {"rce": "exécution de code à distance", "xss": "injection de script (XSS)", "ssti": "injection de gabarit",
            "ssrf": "requête forgée côté serveur", "path-traversal": "accès à des fichiers non prévus", "access-bypass": "contournement d'accès",
            "dos": "déni de service", "injection": "injection", "other": "autre"}
REACH_FR = {"anonymous": "un visiteur anonyme", "authenticated": "un utilisateur connecté", "admin": "un administrateur"}
RISK_FR = {"low": "faible", "medium": "moyen", "high": "élevé"}
JUMP_FR = {"correctif": "correctif", "mineur": "mineur", "majeur": "majeur"}

CSS = """
:root{color-scheme:light dark;--bg:#f4f5f8;--card:#fff;--fg:#1a2030;--mute:#4f5a6e;--line:#d5dae4;--chip:#eceff5;--link:#0b57b0;
--now:#dc3c3d;--tomorrow:#f18a59;--week:#fbb315;--calm:#0aac23;--ok:#006c10}
@media (prefers-color-scheme:dark){:root{--bg:#121316;--card:#191919;--fg:#ececf0;--mute:#a7adbb;--line:#33363f;--chip:#262932;--link:#8ab4f8;--ok:#53c556}}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 64px}h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.15rem;margin:32px 0 10px}h3{font-size:1rem;margin:0}
.meta{color:var(--mute);font-size:.85rem}.hint{color:var(--mute);font-size:.85rem}code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9em;word-break:break-all}
a{color:var(--link)}
/* level + severity markers : symbol + word + colour */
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
 .ov td{border:0;padding:2px 0;text-align:left}.ov td[data-l]::before{content:attr(data-l) " : ";color:var(--mute);font-size:.8rem}.num{text-align:left}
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
    cur = vals[0] if len(set(vals)) == 1 else " ; ".join(f"{e(r)} {e(v)}" for r, v in inst.items())
    return f'{e(cur) if len(set(vals)) == 1 else cur} &rarr; <b>{e(a["target"] or "aucun correctif connu")}</b>'


def scope_text(a):
    kind = "développement seulement" if a["dev"] else "production"
    where = {"both": "prod et branche courante", "prod": "prod seulement", "current": "branche courante seulement"}.get(a["scope"], a["scope"])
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
    who = sorted({REACH_FR.get(c["reachable_by"], str(c["reachable_by"])) for c in ok})
    if ok:
        s = f"{len(ok)} avis critique(s) atteignable(s) par " + " ou ".join(who) + " (vérifié dans le code et la configuration)"
        if len(ok) < len(cs):
            s += f" ; {len(cs) - len(ok)} non vérifiable(s)"
        return s
    return f"{len(cs)} avis critique(s) dont l'atteignabilité n'a pas pu être vérifiée"


def plain_verdict(a, grid):
    """One plain-language sentence, computed from the data (no LLM)."""
    sev = grid["severity_labels_fr"]
    kinds = [CLASS_FR.get(c, c) for c in a["classes"] if c != "other"]
    n = a["advisory_count"]
    s = f"{n} faille(s) publiée(s), gravité maximale {sev[a['severity_max']].lower()}"
    if kinds:
        s += f" ({', '.join(kinds[:4])}{'…' if len(kinds) > 4 else ''})"
    s += ". "
    r = reach_phrase(a)
    if a["dev"]:
        s += "Paquet de développement : il n'arrive pas en production si le déploiement exclut les paquets de dev. "
    elif r:
        s += r[0].upper() + r[1:] + ". "
    else:
        s += "Paquet embarqué en production. "
    if a.get("unblock_with"):
        s += "Le correctif exige de mettre à jour aussi " + ", ".join(u["package"] for u in a["unblock_with"]) + " dans la même opération."
    elif a["target"]:
        s += f"Un correctif existe : version {a['target']}."
    else:
        s += "Aucun correctif connu pour l'instant."
    return s


def short_points(a, grid):
    sev = grid["severity_labels_fr"]
    t = a["triage"]
    pts = []
    cnt = sev_counts(a)
    pts.append(f"{a['advisory_count']} avis, répartition par gravité : " + ", ".join(f"{sev[k].lower()} {cnt[k]}" for k in SEV_ORDER if k in cnt) + ".")
    if not reach_phrase(a):
        pts.append("Atteignabilité non analysée : l'analyse ciblée ne porte que sur les avis critiques.")
    kind, where = scope_text(a)
    pts.append(f"Paquet de {kind} ({where}).")
    ec = a["verdict"].get("exposure_ceiling")
    if ec:
        pts.append(f"Plafonné à « {grid['labels_fr'][ec['max_level']]} » : {ec['text']}"
                   + (f" (niveau avant plafond : {grid['labels_fr'][a['verdict']['uncapped_level']]})" if a["verdict"].get("uncapped_level") else ""))
    if t["known_exploited"]:
        pts.append("Exploitation active connue.")
    risk = RISK_FR.get(t["fix_risk"], t["fix_risk"])
    pts.append(f"Risque de la mise à jour : {risk}" + (" (" + " ; ".join(t["fix_risk_reasons"]) + ")" if t["fix_risk_reasons"] else "") + ".")
    if a["jump"] == "majeur":
        pts.append("Saut de version majeur : tester avant de déployer.")
    if t["fix_flags"]["fix_blocked"] or a.get("unresolved_blockers"):
        pts.append("Correctif bloqué par une contrainte de version (voir ci-dessous).")
    if any(t["patches"].values()) or t["collateral_patches"]:
        pts.append("Patchs locaux présents : à revérifier après la mise à jour.")
    return pts[:6]


def one_line(a, grid):
    """Banner line: why, in one short sentence."""
    kinds = [CLASS_FR.get(c, c) for c in a["classes"] if c != "other"]
    r = reach_phrase(a)
    why = f"{a['advisory_count']} avis, gravité {grid['severity_labels_fr'][a['severity_max']].lower()}"
    if kinds:
        why += " (" + ", ".join(kinds[:3]) + ")"
    if r and not a["dev"]:
        why += " ; atteignable par " + " ou ".join(sorted({REACH_FR.get(c["reachable_by"], str(c["reachable_by"])) for c in a["verdict"]["critical_checks"] if c["status"] == "verified"}) or ["?"])
    return why


def update_target(a):
    return f"{a['package']} {a['target']}" if a["target"] else a["package"]


def render_composite(a):
    ups = a.get("unblock_with") or []
    bl = "".join(f"<li><b>{e(b['by'])}</b>{' ' + e(b['version']) if b.get('version') else ''} impose <code>{e(b['constraint'])}</code> à {e(a['package'])}.</li>"
                 for b in a.get("blocked_by") or [])
    tail = ""
    if ups:
        parts = "".join(
            f"<li><b>{e(u['package'])}</b> {e(u['installed'])} &rarr; {e(u['version'])} (saut {e(u['jump'])}"
            f"{', profondeur ' + str(u['depth']) if u['depth'] > 1 else ''}) : débloque {e(u['unblocks'])}</li>" for u in ups)
        ok = {True: "confirmé par la simulation de l'ensemble", False: "simulation non concluante", None: "simulation indisponible"}[ups[0]["validated_by_dry_run"]]
        chips = "".join(chip(u["package"] + " " + u["installed"] + " → " + u["version"], "strong") for u in ups)
        return (f'<div class="composite"><b class="t">À mettre à jour ensemble</b>'
                f'<div class="hint">Mis à jour avec :</div><div class="chips">{chip(a["package"] + " " + (a["installed"].get("current") or next(iter(a["installed"].values()))) + " → " + str(a["target"]), "strong")}{chips}</div>'
                f"<p>Pourquoi : le paquet parent bloque la version corrigée, un seul <code>composer update</code> doit donc les faire avancer ensemble.</p><ul>{bl}{parts}</ul>"
                f"<p class='hint'>Action composite : un seul ticket. Résultat : {e(ok)}.</p></div>")
    for x in a.get("unresolved_blockers") or []:
        tail += f"<li><b>Bloqué</b> : {e(x['by'])} impose <code>{e(x['constraint'])}</code> ; {e(x['reason'])}.</li>"
    if bl or tail:
        return f'<div class="composite"><b class="t">Contrainte à lever</b><ul>{bl}{tail}</ul></div>'
    return ""


COLLATERAL_FR = {"installed": "ajouté", "upgraded": "mis à jour", "downgraded": "rétrogradé", "removed": "retiré"}


def render_collateral(a):
    """What the simulation moves besides the action's own packages (added, removed, upgraded): folded, open when something is
    added, removed or jumps a major version. Also says which versions the simulation pinned."""
    cl = a.get("collateral") or []
    pins = a.get("pins") or {}
    pf = a.get("pin_failed") or []
    if not cl and not pf:
        return ""  # nothing moves besides the fix: no box (the pinned versions are in the command)
    rows = "".join(
        f"<tr><td>{e(c['package'])}</td><td>{e(COLLATERAL_FR.get(c['type'], c['type']))}</td><td>{e(c.get('from') or '—')}</td><td>{e(c.get('to') or '—')}</td>"
        f"<td>{'<b>majeur</b>' if c.get('major') else e(c.get('jump') or '—')}</td><td>{e(', '.join(c.get('branches') or []))}</td></tr>" for c in cl)
    table = (f'<div class="tw"><table class="adv"><thead><tr><th>Paquet</th><th>Effet</th><th>Avant</th><th>Après</th><th>Saut</th><th>Branches</th></tr></thead>'
             f"<tbody>{rows}</tbody></table></div>") if cl else "<p class='hint'>Aucun autre paquet n'est ajouté, retiré ou mis à jour.</p>"
    hint = ""
    if pins:
        hint += ("<p class='hint'>Versions épinglées par la simulation (contrainte temporaire, composer.json intact) : "
                 + ", ".join(f"<code>{e(k)} {e(v)}</code>" for k, v in sorted(pins.items())) + " : la plus basse version corrective, pas la dernière publiée.</p>")
    for x in pf:
        hint += (f"<p class='hint'><b>La résolution épinglée a échoué</b> sur {e(x['branch'])} : la simulation sans épingle est affichée "
                 f"({e((x.get('error') or '').splitlines()[0][:160] if x.get('error') else '')}).</p>")
    loud = any(c["type"] != "upgraded" or c.get("major") for c in cl)
    return (f'<details class="collateral"{" open" if loud else ""}><summary>Effets collatéraux de la mise à jour ({len(cl)})</summary>'
            f'<div class="in">{table}{hint}</div></details>')


def render_advisories(a, grid):
    sev = grid["severity_labels_fr"]
    chk = checks_by_id(a)
    out = []
    for s in SEV_ORDER:
        group = [x for x in a["advisories"] if x["severity"] == s]
        if not group:
            continue
        rows = []
        for adv in group:
            c = chk.get(adv["id"])
            kinds = ", ".join(CLASS_FR.get(k, k) for k in adv.get("classes") or []) or "autre"
            link = f'<a href="{e(adv["link"])}" rel="noopener noreferrer">{e(adv["id"])}</a>' if adv.get("link") else e(adv["id"])
            reach = e(REACH_FR.get(c["reachable_by"], c["reachable_by"])) if c else "—"
            stat = ("vérifié" if c["status"] == "verified" else "non vérifiable") if c else "non analysé"
            rows.append(f"<tr><td>{link}</td><td>{e(kinds)}</td><td>{reach}</td><td>{e(stat)}</td>"
                        f"<td>{e(adv.get('cve') or '')}</td><td>{e(', '.join(adv['branches']))}</td></tr>")
        opened = " open" if s in ("critical", "high") else ""
        out.append(f'<details class="group"{opened}><summary>{sev_mark(s, sev)} ({len(group)})</summary><div class="tw"><table class="adv"><thead><tr><th>Avis</th><th>Type de faille</th>'
                   f"<th>Atteignable par</th><th>Statut</th><th>CVE</th><th>Branches</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></details>")
    return "".join(out)


def render_proofs(a):
    v = a["verdict"]
    parts = ""
    if v.get("critical_checks"):
        rows = "".join(
            f"<li><b>{e(c['id'])}</b> : {e('vérifié' if c['status'] == 'verified' else 'non vérifiable')}, atteignable par {e(c['reachable_by'])}"
            f"{' : ' + e(c['why']) if c.get('why') else ''}<br><span class='ev'>{e(' ; '.join(str(x) for x in c['evidence']))}</span></li>"
            for c in v["critical_checks"])
        parts += (f"<details><summary>Atteignabilité des avis critiques : preuves ({len(v['critical_checks'])})</summary>"
                  f"<div class='in'><ul class='ptsl'>{rows}</ul></div></details>")
    if v["evidence"]:
        evid = "".join(f"<li class='ev'><b>{e(x['kind'])}</b> {e(x['detail'])}</li>" for x in v["evidence"])
        parts += f"<details><summary>Autres preuves (fichiers, lignes, commandes) ({len(v['evidence'])})</summary><div class='in'><ul class='ptsl'>{evid}</ul></div></details>"
    if v["reasons"]:
        reasons = "".join(f"<li>{e(r)}</li>" for r in v["reasons"])
        parts += f"<details><summary>Analyse complète du verdict ({len(v['reasons'])} points)</summary><div class='in'><ul class='ptsl'>{reasons}</ul></div></details>"
    return parts


def render_action(a, grid):
    v = a["verdict"]
    labels = grid["labels_fr"]
    lv = v["level"]
    kind, where = scope_text(a)
    chips = [chip("dev" if a["dev"] else "prod", "strong"), chip(where)]
    if a["before_merge"]:
        chips.append(chip("à corriger avant merge", "strong"))
    if a["jump"] == "majeur":
        chips.append(chip("saut majeur"))
    if any(c["type"] in ("installed", "removed", "downgraded") or c.get("major") for c in a.get("collateral") or []):
        chips.append(chip("collatéral : ajout/retrait/saut majeur", "strong"))
    if a["triage"]["watched"]:
        chips.append(chip("surveillé"))
    if v["provisional"]:
        chips.append(chip("provisoire : analyse ciblée à faire", "strong"))
    if v.get("stale"):
        chips.append(chip("verdict périmé", "strong"))
    chips.append(chip("verdict : " + v["source"]))
    sig = v["signature"]
    pts = "".join(f"<li>{e(p)}</li>" for p in short_points(a, grid))
    return f"""<article class="action {LEVEL_CLASS[lv]}" id="{e(a['slug'])}">
<div class="head"><h3>{e(a['package'])}</h3><span class="versions">{versions_line(a)}</span>{sev_mark(a['severity_max'], grid['severity_labels_fr'])}</div>
<p class="verdict">{e(plain_verdict(a, grid))}</p>
<div class="chips">{''.join(chips)}</div>
<ul class="pts">{pts}</ul>
{render_composite(a)}
{render_collateral(a)}
<div>Commande : <span class="cmd">{e(a['command'])}</span></div>
<details><summary>Les {a['advisory_count']} avis, par gravité</summary><div class="in">{render_advisories(a, grid)}</div></details>
{render_proofs(a)}
<div class="meta sig">Verdict signé : <code>{e(sig['digest'])}</code> le {e(sig['generated_at'])}, grille <code>{e(sig['grid_sha'])}</code>,
lock {e(', '.join(f'{r} {h[:12]}' for r, h in sig['lock_sha'].items()))}</div>
</article>"""


def render_overview(live, grid):
    labels, sev = grid["labels_fr"], grid["severity_labels_fr"]
    rows = []
    for a in live:
        kind, where = scope_text(a)
        risk = RISK_FR.get(a["triage"]["fix_risk"], a["triage"]["fix_risk"])
        notes = []
        if a.get("unblock_with"):
            notes.append("composite : avec " + ", ".join(u["package"] for u in a["unblock_with"]))
        if a["jump"] == "majeur":
            notes.append("saut majeur")
        if a["before_merge"]:
            notes.append("avant merge")
        if a["verdict"]["provisional"]:
            notes.append("provisoire")
        rows.append(
            f'<tr><td data-l="Niveau">{level_mark(a["verdict"]["level"], labels)}</td>'
            f'<td data-l="Paquet"><a class="pkg" href="#{e(a["slug"])}">{e(a["package"])}</a></td>'
            f'<td data-l="Version">{versions_line(a)}</td>'
            f'<td class="num" data-l="Avis">{a["advisory_count"]}</td>'
            f'<td data-l="Gravité max">{sev_mark(a["severity_max"], sev)}</td>'
            f'<td data-l="Branches">{e(", ".join(a["branches"]))}</td>'
            f'<td data-l="Prod / dev">{"dev" if a["dev"] else "prod"}</td>'
            f'<td data-l="Risque du correctif">{e(risk)}{(" ; " + e(" ; ".join(notes))) if notes else ""}</td></tr>')
    return ('<div class="tw"><table class="ov"><thead><tr><th>Niveau</th><th>Paquet</th><th>Version</th><th class="num">Avis</th><th>Gravité max</th>'
            f'<th>Branches</th><th>Prod / dev</th><th>Risque du correctif</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def render_banner(live, grid, s):
    labels = grid["labels_fr"]
    urgent = [a for a in live if a["verdict"]["level"] in ("maintenant", "demain")]
    if urgent:
        top = "now" if any(a["verdict"]["level"] == "maintenant" for a in urgent) else "tomorrow"
        items = "".join(
            f'<li><span class="todo">{level_mark(a["verdict"]["level"], labels)} : mettre à jour <a href="#{e(a["slug"])}">{e(update_target(a))}</a></span>'
            f'<span class="why">{e(one_line(a, grid))}</span><span class="cmd">{e(a["command"])}</span></li>' for a in urgent)
        return f'<div class="banner {top}"><h2>À faire en priorité ({len(urgent)})</h2><ul>{items}</ul></div>'
    return ('<div class="banner"><h2>Rien à faire en priorité</h2>'
            f'<span class="why">Aucune action au niveau « {e(labels["maintenant"])} » ni « {e(labels["demain"])} ». '
            'Les mises à jour ci-dessous se prennent avec le rythme courant.</span></div>')


def render(report, grid):
    labels, levels = grid["labels_fr"], list(reversed(grid["levels"]))
    hints = {
        "maintenant": "Exploit connu, ou faille critique prouvée atteignable : à traiter sans attendre.",
        "demain": "Important, mais pas à patcher le soir même (les correctifs Drupal sortent le soir, heure française).",
        "semaine-prochaine": "À planifier dans la semaine qui vient.",
        "rien-a-faire-urgent": "Exposition faible ou nulle : à prendre avec la prochaine mise à jour courante.",
    }
    sev_l = grid["severity_labels_fr"]
    s = report["summary"]
    live = [a for a in report["actions"] if not a["ignored"]]
    live.sort(key=lambda a: (-grid["levels"].index(a["verdict"]["level"]), SEV_ORDER.index(a["severity_max"]), a["package"]))
    tiles = "".join(
        f'<div class="tile {LEVEL_CLASS[lv]}{" zero" if not s["by_level"].get(lv, 0) else ""}"><b>{s["by_level"].get(lv, 0)}</b>{level_mark(lv, labels)}</div>' for lv in levels)
    tiles += f'<div class="tile"><b>{s["actions"]}</b>actions<small>pour {s["advisories"]} avis</small></div>'
    sevtot = {}
    for a in live:
        for k, n in sev_counts(a).items():
            sevtot[k] = sevtot.get(k, 0) + n
    sevbar = "".join(f"<span>{sev_mark(k, sev_l)} <b>{sevtot[k]}</b></span>" for k in SEV_ORDER if k in sevtot)
    br = "".join(
        f"<li><b>{e(r)}</b> : <code>{e(b['name'])}</code> @ <code>{e(b['rev'][:12])}</code>, composer.lock sha256 <code>{e(b['lock_sha256'][:16])}</code></li>"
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
        rows = "".join(f"<tr><td class='pkg'>{e(a['package'])}</td><td>{a['advisory_count']} avis</td><td>{e(a['ignored'])}</td></tr>" for a in ign)
        secs.append(f'<section class="level calm"><h2>Ignorés par le profil ({len(ign)}) <span class="hint">Raison obligatoire dans SECURITY_IGNORE_PACKAGES, hors code retour.</span></h2><div class="tw"><table><tbody>{rows}</tbody></table></div></section>')
    csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Audit de sécurité des modules{(' : ' + e(report['project'])) if report['project'] else ''}</title>
<style>{CSS}</style></head>
<body><main>
<h1>Audit de sécurité des mises à jour</h1>
<div class="meta">{e(report['project'])} &middot; verdict établi le {e(report['generated_at'])} (UTC) &middot; lecture seule &middot; à refaire si un composer.lock change ou si de nouveaux avis sortent</div>
{render_banner(live, grid, s)}
{warn}
<div class="tiles">{tiles}</div>
<div class="sevbar" aria-label="Avis par gravité">{sevbar}</div>
<h2>Vue d'ensemble des actions</h2>
{render_overview(live, grid) if live else '<p class="hint">Aucune action.</p>'}
<p class="hint">Une action = une mise à jour (un <code>composer update</code>). « Maintenant / Demain / Semaine prochaine / Rien d'urgent » sont des indications de priorité, pas des échéances.
« Branche courante seulement » = à corriger avant merge. Gravité « Inconnue » : la source n'en publie pas. « dev » : paquet de développement, affiché car un déploiement sans <code>--no-dev</code> l'embarquerait.</p>
{''.join(secs)}
<details><summary>Branches auditées, notes de génération et empreintes</summary><div class="in"><ul class="ptsl">{br}</ul><ul class="ptsl">{notes}</ul>
<p class="meta">Hash du rapport <code>{e(report['report_hash'])}</code> &middot; code retour {s['exit_code']}</p></div></details>
<footer>drupal-factory, commande module-security-audit &middot; grille <code>{e(report['plugin']['grid_sha'])}</code> ({e(report['plugin']['grid'])}) &middot; page statique autonome, aucune ressource externe, aucun script.</footer>
</main></body></html>
"""


if __name__ == "__main__":
    import json
    rep = json.load(open(sys.argv[1]))
    g = json.load(open(sys.argv[2]))
    print(render(rep, g))
