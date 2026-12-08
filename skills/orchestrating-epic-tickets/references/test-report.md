# Test report ("what to test")

Written at the end of the ticket (or the batch), before the digest: the deliverable the user reads
next. It tells the user exactly what to check by hand, in what order, with what data, and where each
check comes from. It replaces the `User`-checks list of the digest. Always produced, whatever
`DASHBOARD` says.

Output: `<STATE_DIR>/runs/<RUN-ID>/test-report.md` (RUN-ID as in `dashboard.md`). Start from
`<plugin-root>/templates/test-report.md` and keep its sections and numbering. Write it in the language
the user speaks to you; the structure does not change.

## Sources (never invent a check no source supports)

Build it from files that already exist, without spawning an agent: `tickets/<id>.md` (Jira
acceptance criteria), the OpenSpec change (`tasks.md` `User`-tagged checks, spec delta scenarios),
`design.md` ("Decisions taken by default", "Decisions taken on initiative"), the review reports, the
usage and state files, the MR, and the deviations and unfixed findings already collected for the
digest. Every check carries its source: `Jira criterion N`, `spec scenario "<name>"`,
`decision <ref>`, or `not run: <why>`.

## Content

1. **Before you test**: branch, MR link, merge and deploy order, environment steps (config import,
   locale import, cache rebuild, in the order they must run), the test data to create (taken from the
   test-data slice of the plan), known reds from before the run (never investigated).
2. **Checks to run**: one `###` block per ticket, `- [ ]` items, each: what to do (URL, back-office
   path, drush or API call), `Expected:`, `Source:`. Put the setup steps first. Do not repeat a check
   already proven by an executed command; list a `Claude` check here only when it still needs a live
   environment that was not available (`not run`).
3. **Decisions to confirm**: every initiative decision, in full (point, choice, alternative, risk,
   how to reverse), Medium risk first. Each is something the user may overrule.
4. **Not verified**: what could not be checked and why (no live environment, tool absent, baseline
   red), most risky first.
5. **Blocked or failed tickets**: reason and what is needed. `none` when there is none.

Cross-ticket checks (one end-to-end check proving a dependency between two tickets) go in section 2
under their own `###` heading.

## Publish

`bash <plugin-root>/scripts/dashboard.sh report <RUN-ID>` renders `test-report.html` next to the
source (standalone page, ticks kept in the viewer's browser only). When the dashboard is running, the
same report is served at `/report?run=<RUN-ID>` and linked from the page. Put the path (and that
link when the dashboard runs) in the digest, nothing else about the checks.
