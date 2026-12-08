# Epic-wide waves

The batch does not run one ticket after the other. Every ticket is planned at once, every slice of
every ticket goes into one epic-wide slice graph, and the graph runs in waves on one working tree,
one Drupal runtime and one **epic branch**, delivered by **one MR**. Planning is otherwise about 45% of
each ticket's critical path and every phase runs in sequence; this mode removes that sequence, not any
quality gate (plan audit, three review lenses, tests, targeted live proof all stay).

No worktree and no second runtime: the container mounts one directory and the site has one database, so
parallelism happens inside the shared tree, with the concurrent-wave rules of
`orchestrating-epic-tickets/references/implement.md` (pathspec commits, per-slice explore files, a
single `config-sync` slice per wave), extended below.

## Phase 0 — Start (once for the whole batch)

0. Pre-flight: `bash <plugin-root>/scripts/preflight.sh` (base skill scripts). It blocks only on
   an unusable environment (a session started on native Windows must be restarted inside WSL; no
   browser MCP server reachable when the form review loop is used); on macOS and native Linux it prints
   warnings and never stops. Relay any STOP line to the user and wait before step 1.
1. Ticket graph and order: base steps 1-2 unchanged (the epic's children from `jira.sh <EPIC-ID> children`, unresolved `Blocks`
   predecessors, repo over Jira status). The order now only feeds the dependency graph.
2. Branch: one branch named exactly the **epic ID**, from `MAIN_BRANCH`, or from the tip of an
   unresolved predecessor branch not yet in `MAIN_BRANCH`. Every ticket of the batch commits there, with
   its own commit prefix (the commit format of the project's CLAUDE.md, batch exception).
3. Jira, for every ticket of the batch: the in-progress status (`JIRA_STATUS_IN_PROGRESS`), assign,
   current sprint (`branch-start.md` items 2-4, per ticket).
4. Run log: one run for the whole batch, `bash <plugin-root>/scripts/run-log.sh start <EPIC-ID>`
   (only one run can be active, and the work of parallel tickets cannot be split per ticket).
   No per-ticket `start`.
5. Local sync: `bash <plugin-root>/scripts/ticket-start-sync.sh` once (same STOP on a dirty
   `CONFIG_SYNC_DIR`).
6. Write every ticket's `tickets/<id>.md` (raw Jira description verbatim) before any agent starts,
   then announce the batch: with `DASHBOARD` not `off`, start the dashboard
   (`bash <plugin-root>/scripts/dashboard.sh start`, URL given once), run id = `<EPIC-ID>`, and emit one
   `queued` event per ticket (title as message, `--branch <EPIC-ID>`); otherwise present the batch objective
   (one short block per ticket) to the user.

## Phase 1 — Plan every ticket in parallel

- Spawn one propose agent per ticket, all in a single message (base `propose.md`, batch overrides:
  no Phase A questions, decisions on initiative, and no Public surface section or validation stop whatever
  `PUBLIC_SURFACE_VALIDATION` says). Each plans its own OpenSpec change. Tell each the
  `tickets/<id>.md` paths of the tickets it depends on, so it plans against their **planned** output
  (their Jira scope and, once written, their `design.md` and `tasks.md` interfaces), never against code that
  does not exist yet.
- Each propose agent commits only its own change directory (`git commit -- openspec/changes/<change>/`).
- Then one `drupal-plan-auditor` per ticket, in parallel. The same propose agent (resumed) folds in
  every finding of its own audit, as in the base batch loop.
- **No baseline test pass** (the project's Git workflow rules): the whole suite is never run locally,
  neither on the base commit nor later. A red that pre-dates the batch is read from the pipeline of the
  base commit instead: the jobs already red under `allow_failure` are out of scope, never investigated
  and never fixed by the batch. List them in `INDEX.md` under "Baseline reds" once the first pipeline of
  the batch has run.
- **Explorers start as soon as a ticket's audit is folded in**, in parallel with the slice-graph
  agent: they read the plans, not the graph (waiting for the graph wastes about 10 minutes).
- Agents launch in groups of at most the concurrent subagent limit (20 by default, printed by
  `preflight.sh`); queue the rest and launch each as a slot frees. A refused launch is never retried
  blindly.
- No user stop. The user's feedback on the delivered code comes through the follow-up review ticket
  (Phase 6): a review ticket is preferred over design-time inertia.
- **Early decisions, asked without waiting**: once every audit is folded
  in, write `decisions-early.md` in the state directory: every "Decision taken on initiative" of risk
  Medium, every "High-risk" note, every slice put on HOLD, and every Jira deviation that changes
  visible behaviour, one numbered line each (ticket, point, choice taken, main alternative). Post it
  to the user as one message and start W1 at once: never wait for the answers. Each answer received
  is written into the ticket's `design.md`/`tasks.md` (`openspec-update-change`) before the wave
  holding the affected slices starts (drift check); a slice already written is fixed in the next wave
  under its ticket prefix. When the graph allows it, schedule slices that depend on an unanswered item
  in later waves. The digest lists only the items still unanswered. Reason: decisions known at plan
  time but asked only in the final digest cost rework agents and the late implementation of a held
  ticket.

## Phase 2 — Epic slice graph

The orchestrator writes `slice-graph.md` in the state directory: one row per slice of every ticket,
id `<TICKET>/S<n>`, with its **Code depends on** (inside its ticket, and across tickets: a slice that
needs a class, service, field or config another ticket's slice produces), **Files touched**, and
**Exclusive resources**. Waves are computed from it: a slice joins the first wave after every slice
it code-depends on. A wave is valid only if, on top of the base wave rules:

- **config slices come in two kinds**. The rule "one `config-sync` slice per wave" must set neither
  the wave count nor the dependencies: with many config slices it would mean as many waves, each
  holding 1-2 slices.
  - `config-write`: the slice only writes or edits YAML files under `CONFIG_SYNC_DIR` (and code,
    tests, docs) and runs no drush. Any number per wave, provided their config files are
    disjoint. The wave's verifier runs one `cim` for all of them, then `config:status` and the
    idempotent second `cim` as before; when that `cim` fails, it reverts the wave's config files one
    slice at a time (`git stash push -- <files>`) to find the culprit, and fixes it under that
    slice's ticket prefix.
  - `config-sync`: the slice must run drush during the write step (module install through
    `core.extension.yml`, a DB snapshot before retargeting a populated field, config produced by
    `config:export` rather than written by hand). At most one per wave, as before.
  - Tag each config slice in the graph; a slice whose plan does not say it needs drush is
    `config-write`;
- at most one `composer` slice;
- no two slices touch the same file. **Hot files** shared across tickets
  (`DOCS_MODULES_DIR/*.md`, `DOCS_ENDPOINTS_DIR/*`, a module's `.info.yml`, `.services.yml`, `.module`,
  `translations/*.po`, the knowledge base, config files of shared entities) are owned by
  one slice per wave;
- **a hot file edited by several tickets gets one owner slice, not one slice per ticket**: one agent
  applies every ticket's edits to that file in one wave, one commit per ticket
  (`<ticket prefix> type:message -- <file>`, staged with `git add -p` or written in ticket order), so
  each commit keeps its ticket ID. Several slices editing the same shared config file would otherwise
  take one wave each;
- **docs go to a final docs wave, one agent per file**: each ticket's docs edits to a shared doc
  (`DOCS_MODULES_DIR/*.md`, the content-model docs, `DOCS_ENDPOINTS_DIR/*.md`, the roles doc)
  are written once, after the last code/config wave and after the live proofs, by one agent owning
  that file, one commit per ticket. A doc only one ticket edits stays in that ticket's own slice.
  Reason: a module doc edited by many successive slices pins each of them to a later wave, and docs
  written before their config or proof need amendments. Docs written at the end describe the final
  state at the first attempt;
- at most 10 slices (beyond that, split the wave). Write agents last 1-3 minutes and mostly wait on the
  model, not the CPU, so a cap of 6 only adds waves.

Before each wave, run the batch drift check (SKILL.md) on the slices of that wave only: their plans
were written before their predecessors were coded.

## Phase 3 — Run each wave: write, barrier, verify

1. **Write**: spawn every slice of the wave in one message (`drupal-developer`, one per slice, the
   concurrent-wave briefing of `implement.md`). Slice agents write code, tests and config files and
   commit with pathspecs, but run **no** `phpunit-run.sh` and no `drush-run.sh`, except the wave's
   single `config-sync` slice, which runs its drush steps. Each agent may run `php -l` and PHPCS on
   its own files. Reason: a file another slice is still writing (a half-written `services.yml`)
   breaks container compilation for every Kernel test run at that moment.
2. **Barrier**: wait for every agent of the wave, merge the per-slice explore files, check
   `git status` for unclaimed files.
3. **Verify**: one `drupal-developer` verification agent for the wave: `drush cr`, `cim` when the
   wave changed config, clean `config:status`, then every test class the wave added or touched, in
   one `phpunit-run.sh --parallel` call per test directory, then the wave's `Claude`-tagged live
   checks and the `drush cr` + live smoke check after any wiring change. It fixes what fails within
   the wave's files and commits each fix under the owning ticket's prefix. Two failed rounds =
   High-risk stop (SKILL.md). Only one verification agent runs at a time (it owns the database).
   **Targeted tests, scoped by diff:** the test scope comes from
   `bash <plugin-root>/scripts/wave-test-scope.sh <wave-base>`: only its CLASSES block (every
   test class the wave added or touched) plus, by judgement, the classes whose subject changed in a way
   the diff cannot show (a service another module's test consumes, a module whose wiring the wave
   changed: pick the classes that exercise the changed wiring). The FULL-DIR block of the script is a
   hint for that judgement, never a run: no whole test directory is run. Run each class list as one
   `phpunit-run.sh --parallel --filter 'A::\|B::' <dir>` call per directory: the wrapper adds
   paratest's `--functional` (one worker per method), which cuts a many-method class from minutes to
   seconds. A red listed in "Baseline reds" is not investigated. Config gates (`cr`, `cim`, clean
   `config:status`, idempotent second `cim`), seeds and live checks are unchanged.
4. Record the wave in `INDEX.md` (wave table: slices, commits, verify result).

Live proof covers only what tests cannot (Recipe application, `cim`, real HTTP); the plan's
Verification table names which is which.

### Form review loop

For an "edit-form display review" ticket, once its last wave is verified, the designer/developer/contributor
loop of `form-review-loop.md` runs before Phase 4 (only when the project provides a back-office
reviewer agent). Loops run as **loop waves** between code waves: the developer passes of every ready
loop ticket are written in parallel, one live step applies them, then the contributor passes run one
after another (`form-review-loop.md`, "Loop wave"). A loop wave owns the database and the browser from
its live step to its last contributor pass: no code wave, wave verifier or test agent runs during that
time. Reason: running the loops fully serially is slow, while their developer passes touch disjoint
bundles. Its appends to the knowledge base are made once, at the end of the batch, by the orchestrator
(hot-file rule above).

## Phase 4 — Reviews, per ticket, all in parallel

**No full-suite pass during the reviews**: the verification agent does not run the whole suite while
the code reviewers run. A fix batch is verified on the scope of the fixes only (`wave-test-scope.sh`
CLASSES, `--filter`). The whole suite runs once, in the GitLab pipeline of the MR (Phase 5, step 3).

After the last wave and the citation hygiene gate (`implement.md`), review every ticket at the same
time; inside one ticket the batch order stays (code reviewer, then the two others, no stop). Brief
each with the ticket's own commits: `git log --format=%H --grep '^\[<TICKET>\]' <base>..HEAD`
(review those commits, with the cumulative epic diff available for context only). Fix policy and
re-review rounds as in SKILL.md; a fix commit keeps its ticket's prefix.

## Phase 5 — Close-out (once)

1. Archive each ticket's OpenSpec change (base `close-out.md` rules, delta spec sync), one commit
   per ticket, one ticket at a time (they may extend the same main spec).
2. Push the epic branch; open **one MR into the integration branch** (`INTEGRATION_BRANCH`, not
   `MAIN_BRANCH`) with
   `bash <plugin-root>/scripts/push-and-open-mr.sh <EPIC-ID> <INTEGRATION_BRANCH> <title> <description-file>`;
   the description lists every ticket with its scope and commits.
3. **Wait for the pipeline of the MR and fix what is red**: wait in the
   foreground with bounded sleeps (118 s at most per call, loop until the pipeline ends). Read the
   result of every job, then fix, in the same branch and the same MR, what is red and in scope:
   failing tests, `composer audit`, phpcs, the test-guard job. One push per round, one commit per
   subject, at most two rounds. What is still red after two rounds goes in the digest with its reason.
   Out of scope: the jobs under `allow_failure` that were already red before the batch, listed in
   "Baseline reds"; they are named in the digest, not investigated.
   No local full-suite run to prepare or replace this step.
4. Jira: every ticket to the code-review status (`JIRA_STATUS_CODE_REVIEW`), then the epic completion
   check (base rule).
5. `bash <plugin-root>/scripts/run-log.sh end <EPIC-ID>` (summary path in the digest); no coach, no
   process analyst.
6. **Test report** for the whole batch (`orchestrating-epic-tickets/references/test-report.md`, run id =
   `<EPIC-ID>`, one `###` block per ticket), rendered with `dashboard.sh report <EPIC-ID>`.
7. End-of-batch digest (SKILL.md), plus the wave table and the MR link, pointing to the test report.

## Orchestrator reporting

Do not post a message to the user for each slice agent that returns. Log it in the state files.
With `DASHBOARD` on, emit the events of `orchestrating-epic-tickets/references/dashboard.md` instead of
posting anything: per ticket at each status change (`--phase "wave N"`, `--slices done/total`), `info` at
each wave end, `awaiting-user` before any high-risk stop. With `DASHBOARD` `off`, post one short line per
wave (wave done, verify result, what starts next). In both cases post anything that needs the user. Reason: per-hand-back summaries make the orchestrator produce more output tokens than
every subagent together, force several `/compact` and can exhaust a session usage limit.

## Phase 6 — Follow-up review ticket

The user reviews the delivered code and the digest, then hands over the feedback. That feedback is
handled as **one follow-up review ticket** for the whole epic, not as fixes spread over the delivered
tickets: created in Jira with the user's go (a child of the epic as `JIRA_EPIC_CHILDREN` defines it, blocked by the last ticket), planned and
run in this same mode, on the **same epic branch**, so the open MR updates in place.

Every feedback item that states a general rule (not a one-off value) gets a task in that ticket to
write the rule into the project's good practices (`GOOD_PRACTICES_DIR`) or the knowledge base, so later
batches apply it from the start. This captures a rule once the user has seen it in code; nothing tries
to guess it beforehand.

## Test lane (default from W1, rule I-2)

Waves are never barriered on tests. After a wave's write barrier, the live verifier (cim, recipes,
seeds, HTTP, ticking of live rows) and one test agent per module run in parallel:

- Writers run their own new Kernel class once, one class per call.
- Test agents run only Kernel/unit classes (no drush, no cim, no recipes, no seeds): the wave's new
  classes, neighbours through `wave-test-scope.sh` (CLASSES), with `phpunit-run.sh --parallel --filter`
  in `run_in_background` (Kernel tests use prefixed temporary tables, so several suites run at once);
  never the whole module directory. A failure is fixed by the test agent under the owning ticket's prefix
  (max two rounds); a design or behaviour change goes back to the orchestrator.
- One live verifier covers two waves at a time; test runs stay on the modified scope (`--filter`, no
  module directory run, no run before the reviews) and always use `--parallel`.
- This saves about 90 minutes of wall time on a large batch over a strict barrier.

## Review cadence (rule I-4)

- Run the code, spec-compliance and documentation reviews per family (one agent per lens per group of
  related tickets, for example per content type) instead of per ticket. The reviewer still reads each
  ticket's diff and plan.
- Before the reviews and after every wave, run
  `bash <plugin-root>/scripts/tasks-tick-audit.sh <change-dir>...`: it lists the unticked
  non-`User` tasks. Spec reviews otherwise report mostly tick bookkeeping; the audit catches that
  mechanically.

## State directory

Same layout as the base skill, plus `slice-graph.md` and a wave table in `INDEX.md` (wave, slices,
write result, verify result, commits). Usage goes to `usage/<EPIC-ID>.md`, one row per agent with a
ticket column (agents can span tickets). At close-out, regenerate the measured figures with
`python3 <plugin-root>/scripts/usage-from-transcripts.py <session-id>` (wall time, tokens, tool
calls and PHPUnit time per agent, read from the session transcripts) and append its table: hand-written
rows are often "n/a" or rough estimates, and durations can be off by a factor of four, which skews every
remaining-time estimate given to the user.
