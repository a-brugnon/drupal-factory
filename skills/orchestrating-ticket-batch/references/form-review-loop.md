# Form review loop

Applies only to tickets of a batch that are "edit-form display review" tickets, and only when the project
provides a back-office reviewer agent (`FORM_REVIEW_AGENT` in the profile, `drupal-factory:drupal-backoffice-contributor`
by default; the project's CLAUDE.md may name another). When `FORM_REVIEW_AGENT` is empty, skip the whole
loop: the ticket follows the batch process unchanged and the review is listed as a `User` check in the
digest. Other tickets follow the batch process unchanged.

Below, "the contributor" is that reviewer agent and "the designer" is `FORM_DESIGN_AGENT`
(`drupal-factory:drupal-backoffice-designer` by default; empty = no design step, the developer reads the
contributor report directly).

Goal: a contributor understands the edit page of a content type without any user documentation. Three
specialised agents share the work: the developer improves the page, the novice contributor agent judges
it in the real back office, and the designer turns each contributor report into the brief of the next
developer pass. The loop stops at the first `OK`, after 5 rounds at most.

## Detection

A ticket enters the loop when its title and its description both say "edit-form display review". When
they disagree, do not guess: run the ticket through the normal process and list it in the digest as
"loop detection unclear".

## Scenario

The orchestrator writes, once per ticket, a 3-6 line plain-language scenario from the ticket's
functional wording only (for example "publish a new program with its admission conditions and a
photo"). It never contains field machine names, config, file paths or code, and it is reused in every
round.

## Round

One round is one `drupal-developer` pass followed by one contributor pass. From round 2, a designer pass
runs first (it needs the previous contributor report): designer, developer, contributor. Round 1 has no
designer pass: the developer starts from the ticket and the knowledge base.

Before round 1, the ticket's code and config slices are verified (`epic-waves.md` Phase 3). Then:
- create the local test data the scenario needs (taxonomy terms, referenced entities) and list it in
  the report; mention it to the user in the digest;
- create or reuse a test account with the editorial role that can edit the ticket's bundle (the role
  named by the project's documentation);
- the contributor drives a browser MCP server (e.g. Playwright) declared in the project's `.mcp.json`
  (checked by `preflight.sh`), never the user's own browser. The browser keeps its cookies between
  agents, so the contributor brief always starts with the browser steps of "Contributor brief" below.
  Use plain `http://` URLs when the local HTTPS certificate is not trusted by the browser;
- before **every** contributor pass (the re-check included), generate a fresh one-time login URL with
  the Drupal runtime's `drush uli --name=<account> --uri=<LOCAL_SITE_URL> <edit page path>`, because a
  link works once; pass it in the brief and never repeat it elsewhere.

Designer brief, from round 2: the ticket's scenario, the plugin's `good-practices/` directory (it holds
`back-office-gin-navigation.md`), the **absolute** path of the previous contributor
report, the form-display configuration files of the ticket's bundle, the project's CLAUDE.md and the
knowledge base's form-display file when it exists, and the **absolute** path of the design brief,
`<state-dir>/reviews/<ticket>.form-design-r<n>.md` (a path that does not exist yet; `-retry<k>` on a
rerun). Nothing else: no code, no diff. The designer reads, decides and writes its brief only; it never
edits config or code and never touches field groups or tabs.

Developer brief, each round:
- from round 2 with a designer, implement the `change` rows of the design brief, in the order given, and
  do not implement the rows it rejected or deferred; without a designer, work from the contributor report
  as below;
- improve the edit page of the ticket's content type, reading the knowledge base's form-display file
  first when the project has one, using any lever that makes the page clearer: widgets, help texts,
  field order, several fields on one line, colour treatments, creating a referenced entity inline, a
  custom form plugin, JS/CSS, a custom widget. The existing project rules stand (for example no
  `hook_form_alter`, the translation ADR);
- **never touch field groups or tabs** (create, move, rename, regroup, remove, change settings);
- fix every `MISUNDERSTANDING` of the previous report; apply the `SUGGESTION`s that respect the project
  rules and are reasonable to implement; list the others as "rejected or out of scope" with the reason;
- commit each pass under the ticket's prefix and run no drush: the loop wave's live step applies every
  developer pass at once (see "Loop wave"), so the contributor judges the real current page;
- do not edit shared docs or the knowledge base during the rounds: once the loop ends, the same
  developer updates the content-model doc and the module docs of the final state in one pass
  (shared docs stay with the final docs wave owner of `epic-waves.md` Phase 2).

Contributor brief, each round: the scenario, the login URL, the edit page URL, and the **absolute** path
of the report, `<state-dir>/reviews/<ticket>.form-review-r<n>.md` (the re-check uses
`<state-dir>/reviews/<ticket>.form-review-recheck.md`). Every pass gets a path that does not exist yet:
a rerun after an `ENVIRONMENT FAILURE` adds `-retry<k>` (the contributor has no Read tool, so it cannot
overwrite an existing file). Nothing else: no code, config, docs or diff, except these browser steps,
quoted verbatim in every brief:
1. open the site's logout URL and follow its confirm button if one shows, then open `LOGIN_PATH` and
   check it shows the login form;
2. resize the window to 1440x900 before opening the edit page (narrow pages collapse the sidebar);
3. for a select shown as an enhanced dropdown, click the visible dropdown and its option, never
   `browser_select_option` on the hidden select (it leaves the visible caption stale: a false finding);
4. save screenshots with a bare file name, never a path (paths outside the browser's output
   directory are refused).

## Loop wave

A loop wave groups every loop ticket ready at that point (last code wave verified, previous round
reported):
1. **Design** (round 2 onwards, when a designer is set): one designer per ticket, all in one message
   (read-only, no shared state). A brief that says `CHANGES: 0` while the contributor reported a
   `MISUNDERSTANDING` is sent back once to the same designer; if it repeats, the developer works from the
   contributor report directly.
2. **Write**: one `drupal-developer` per ticket, all in one message, developer brief above (no drush).
   Two loop tickets on the same bundle or the same form-display file go to one agent.
3. **Live step**: one agent runs `drush cr`, `cim` when config changed, a clean `config:status`, the
   test data of the tickets entering round 1 (with a sample image file when a scenario uploads a
   photo; its absolute path goes in the contributor brief), and one fresh `drush uli` per contributor
   pass. When
   `cim` fails, it reverts the wave's config one ticket at a time to find the culprit (`epic-waves.md`
   `config-write` rule) and hands that ticket back to its developer.
4. **Contributor passes**, one after another (shared browser), one per ticket.
5. Tickets still `NOT-OK` join the next loop wave for their next round; the round count stays per ticket.

Rules:
- Contributor passes are serial and never run alongside a code wave, a wave verifier or a test agent
  (shared database and browser).
- A round counts even when no fix applies, but not when the contributor reports
  `ENVIRONMENT FAILURE` (page unreachable, login failed): fix the environment and rerun the pass without
  counting it; two such failures in a row are a High-risk stop.
- A pass with only `SUGGESTION`s and no `MISUNDERSTANDING` is `OK`.
- A misunderstanding that only regrouping fields could fix is recorded as "not fixable under the
  field-group freeze", reported in the digest, and does not block `OK`.

## Exit

- Stop at the first `VERDICT: OK`.
- At round 5 without `OK`: keep the last state (no rollback, no history rewrite), run the review chain
  anyway, mark the ticket "to arbitrate", and let the batch continue. This is not a High-risk stop.

## Re-check after code review

After `drupal-code-reviewer` and its fix round, the orchestrator reads the fix diff. If it touches
form-display config, widget settings, JS/CSS, field labels or descriptions, or their translations, one
extra contributor pass runs on the final state; it is not a round. A PHP-internal refactor (naming,
dependency injection, typing) does not trigger it. A new misunderstanding from that pass goes back to
one developer fix, without a new round count, then the review chain resumes.

## Reporting

- After every pass, append to the ticket's `tickets/<ticket>.md` one line: round number, verdict,
  counts, report path; set the ticket's `INDEX.md` status to "to arbitrate" when it ends without `OK`
  (add the status if the file has none). After a `/compact`, the round count is resumed from these
  lines, never from memory.
- Each contributor report is `reviews/<ticket>.form-review-r<n>.md`; the hand-back is one line
  (`VERDICT: <OK|NOT-OK> — <n> misunderstandings, <m> suggestions — <path>`), per rule I-1.
- The last developer report carries the list of rejected or out-of-scope suggestions; with a designer, the
  last design brief carries them (`reviews/<ticket>.form-design-r<n>.md`, hand-back one line
  `CHANGES: <n> — <rejected> rejected — <path>`).
- The end-of-batch digest lists, per ticket: rounds used, final verdict, "to arbitrate" tickets with the
  remaining misunderstandings, the rejected suggestions, the "not fixable under the field-group
  freeze" items, the test data, and the tickets flagged by detection.
- Once, at the end of the batch, the orchestrator appends the generic lessons of the loop to the
  knowledge base's form-display file and `decision-log.md` when the project has them (one owner, no
  conflict between tickets on the epic branch).
