# Loop steps 2, 2b, 3 — Propose, plan audit, self-approved plan

## Step 2 — Propose

First write the ticket's raw Jira description verbatim into (newly created)
`tickets/<ticket-id>.md` — this is the one point in the loop where that description is still
only in Jira, so it's the only subagent prompt in this loop that receives it inline rather than
as a file path. Then spawn one subagent, briefed with that description (or, if you prefer, a
pointer to the file you just wrote), told explicitly to run the OpenSpec propose flow for *that
ticket only*, and to make **zero** code changes. Don't skip this for a ticket that looks
trivial.

The change is named after the ticket key in lower case (`DFT-12` → `dft-12`: the OpenSpec CLI
refuses upper case) and created with `openspec new change <change>`, never as a hand-made
directory. Give the subagent that name. If `openspec/` does not exist, run
`openspec init --tools none .` first (never `--tools claude`: the plugin brings its own skills).

### Draft in one pass, no questions

The propose subagent writes `proposal.md`, `design.md`, the spec delta and `tasks.md` in one pass,
from the ticket, `DOCS_ADR_DIR/README.md`, the project's `CLAUDE.md` and the repo. It asks nothing: every point that
would have been a question is decided by the initiative policy of `autonomous-run.md` and written in
`design.md` under "Decisions taken on initiative" (point, choice, main alternative, risk level, how to
reverse); every other reversible point (naming, file placement, wording, test layout, which pattern to
follow, documentation structure, how to verify) goes under "Decisions taken by default" (point,
choice, main alternative). There is no "Open Questions" section left unresolved.

The step 2b plan audit runs once, after the draft.

### Discover the third-party prerequisite completely before any decision

When the ticket relies on a contrib module, library or other third-party prerequisite, the draft
starts with a COMPLETE discovery of it, before writing any decision or assumption
about its behavior. Read its own code for storage and schema (tables, keys, append-only or not,
purge rules), services and the hooks/events it exposes or lacks, settings/config, front-end
behavior (JS, libraries, drupalSettings), how it is triggered and torn down, and its extension
points. Record the findings with file:line in a "Discovery" section of `design.md` so
every plan decision cites it. No design decision may rest on an unread part of the prerequisite. This is about
reading the prerequisite's code; the toolchain trial rule below (I-1) is about trialling
toolchain claims.

### Fold the audit once, with targeted edits

Every plan-auditor finding, mechanical or judgment, is folded by resuming the propose subagent once
with the list of findings, applying **targeted edits to the existing artifacts** (never a full
rebuild of `proposal.md`/`design.md`/`tasks.md`). A judgment finding is decided by the initiative
policy and recorded under "Decisions taken on initiative". Superseded decisions are rewritten in
place (never append "REVISED"/"CORRECTED" notes); run a single `openspec validate`. A later
revision of the artifacts (feedback after the digest) is done by a fresh subagent briefed with file
paths: the four artifacts, `tickets/<id>.md` and the targeted edits wanted.

### Toolchain claims are trialled, not assumed

Any plan decision that depends on how a toolchain (Composer, npm, drush, the Drupal runtime) behaves must be
backed, before implementation, by a real trial in a scratch directory outside the repo, with the
command and its result quoted in `design.md`; when a reference project is used, read its
`require`, `extra` and `config` blocks in full, never by keyword grep.

A trial never touches the project's site or database. How Drupal behaves is trialled in a throwaway
Kernel test (it installs into its own test database), or with read-only commands on the site
(`drush php:eval` that only reads, `config:get`, `status`, an HTTP GET). Never `site:install`,
`sql:*`, `cim`, `cex`, `config:set`, `en` or `pmu` on the project's site during a trial, and never a
second site under the docroot: an unmapped `--uri` falls back to `sites/default`. `drush-run.sh`
refuses the commands that wipe the database.

### Verification section

Have the propose subagent end `tasks.md` with a **Verification** section listing every check the
ticket needs, each tagged with a proposed owner:

- `Claude` — scriptable/deterministic and cheap to confirm from text: real HTTP requests
  against `/api/...`, Drush commands, config-schema/status checks, an executed script, and a
  PHPUnit/Kernel test only under the rule below.
- `User` — needs visual judgement or hands-on navigation: back-office/Claro UX, a form's
  behavior in the browser, visual rendering of anything front-end-adjacent.

Default a check to `Claude` only when it is genuinely scriptable; anything requiring a real
browser or a human eye on rendered output defaults to `User`.

#### Proof of acceptance is not a permanent test

Proving an acceptance criterion and keeping a regression test are two different things
(`GOOD_PRACTICES_DIR/testing.md`):

- A `Claude` check is proven by a command run once (curl, drush, `config:status`, a script) whose
  result is copied into `tasks.md`.
- A PHPUnit test is written only when it names the silent break it catches.
- A criterion that only states config (a field, a permission, a label, a menu entry, a `.po` string)
  is proven by the executed script; no test re-reads the YAML, the `.po` or the CSS.

### Back-office test data

When a `User`-tagged check done in Drupal's administration UI needs **pre-existing content or
terms** to be exercised (a listing, a filter, a drawer, a bulk action, a taxonomy screen: users,
nodes, entities, terms, their translations or revisions), the plan must include a Claude-owned
slice that provides a test dataset relevant to what the ticket puts in place. It does **not**
apply when the check consists of the user creating or configuring something in the back office
themselves (adding a field, changing a form or view display, toggling a setting, enabling a
module): the user performs that operation, so no dataset is planned. The plan states which of the
two cases the ticket is. In every message to the user,
test data (what exists, what is missing, what is proposed) comes first, before anything else.
The data itself is not prescribed here:
the orchestrator proposes which data it wants to create (and why it is relevant) in the plan, which the digest lists. Build it as a local, git-ignored, idempotent script run
through `drush-run.sh php:script` (no cleanup script — the data stays for later tickets; no stored
passwords), reuse and extend the data left by earlier tickets, and hand the user a table of what
was created and the expected results in the digest. Never leave this to the user or to
an afterthought slice.

### Stateful client-side JS

If the ticket introduces or modifies stateful client-side JS (an open/close toggle, a focus trap,
anything snapshotting or mutating shared DOM state), have the propose subagent enumerate the
sequence checklist from `GOOD_PRACTICES_DIR/stateful-client-js.md` (idempotent re-invocation,
stale-target invocation, full-cycle state restoration, re-entrant/interleaved calls) in
`design.md`, with a stated intended behavior for each, and add one `User`-tagged verification
item per sequence to `tasks.md` — before this ticket's implementation starts, not discovered
round-by-round during code review.

### Protected GitLab CI/CD variables

**A ticket that introduces or consumes a `protected: true` GitLab CI/CD variable** (GitLab silently
never injects it into a pipeline of a branch that is not itself protected) **must get a `Claude`-tagged `tasks.md` Verification item confirming, via
`GET /projects/.../protected_branches`, that every branch that will consume the variable is itself
protected** — checked before the first live pipeline run is treated as the real verification, not
discovered after a failed one.

### Cite real tracker keys, never placeholder identifiers

Propose and plan-audit agents look up the real Jira key (`TICKET_KEY_REGEX`) of every spec ticket they cite,
following the citation rules of the project's CLAUDE.md; when a spec ticket has no Jira key yet, they
describe it in words ("the menu permissions ticket") from the start, in `proposal.md`, `design.md`, `tasks.md`, the spec delta and the docs tasks.

### Permission-sufficiency checklist for role/permission tickets

For any ticket that grants or removes permissions, `design.md` lists, for each capability the ticket says a role must have (create, edit, publish, translate, delete, view a field...), the core or contrib access handler that gates it (class, method, file:line) and EVERY permission it requires, never only the ones the Jira text names (for example the node `status` field is gated by `administer node published status`, which a Jira text may not name). Any gap between that list and the Jira text is a "Decisions"/Open Question entry. Each explicit capability ("can publish") also gets its own `Claude`-tagged V-row in `tasks.md` from the first proposal, checking the real access result (route or field access, per account), not only the permission list.

### Justify every planned test

Each planned PHPUnit test in `tasks.md` carries one line: `catches: <the silent break>; level: Unit | Kernel | Functional; does not duplicate: <existing test, or the grep that found none>`. A test with no named break is not planned: the criterion is proven by an executed command (see "Proof of acceptance is not a permanent test"). A test of a family listed in the registry of `GOOD_PRACTICES_DIR/testing.md` is a data set row of the shared class, not a new class.

### Slicing

`tasks.md` is grouped into **slices**, as many as the ticket warrants (a small ticket may be a
single slice), each independently committable and cut along the ticket's own module or service
boundaries, with the tasks of each slice and the interfaces it depends on named (a class, method or
route a slice needs from another is named in `tasks.md`; the full list of names is the Public surface
section below when it is enabled,
names follow `GOOD_PRACTICES_DIR/naming-and-code-organization.md`). Each slice header states three
things separately:
- **Code depends on**: a slice whose code or tests import, extend or need the files/classes/services
  a not-yet-committed slice produces.
- **Verification depends on**: only a closing check, such as an HTTP request or the status report,
  needs the other slice; this never blocks writing the code.
- **Exclusive resources** among `composer` (touches `composer.json`/`composer.lock`/`vendor/`) and
  `config-sync` (runs `drush config:export`/`config:import`/`updb` or commits `CONFIG_SYNC_DIR`
  files), or `none`.

The plan also lists the **waves**: the groups of slices with no code dependency on each other that
step 5 may run concurrently (see `implement.md`).

### Public surface (when `PUBLIC_SURFACE_VALIDATION` is `on`)

Read `PUBLIC_SURFACE_VALIDATION` in the project profile (default `on` when unset). A user instruction
in the message that starts the run ("without public surface") overrides it for that run; record the
effective value in `standing-rules.md`. When it is `off`, skip this whole subsection.

When it is `on`, `design.md` gets a `## Public surface` section, written **once, after the design
decisions are settled**, listing every name the ticket introduces or changes that another slice, the
front end, another module or an editor will see: classes and interfaces (fully qualified), public
method signatures with types, service ids, plugin ids, routes (path, method, permission or
authentication), permissions, hooks and events, config object and key names, entity and field
machine names, Drush commands. One line each, grouped by slice, each name following
`GOOD_PRACTICES_DIR/naming-and-code-organization.md` and the project's naming rules. `tasks.md` then
uses exactly these names; a name that appears in `tasks.md` and not in the surface, or the reverse, is
a plan defect.

**The validation stop** comes after the plan audit has been folded in (step 2b), never before:
1. Post, in plain text, the Public surface and the slice list (name, one-line scope, code
   dependencies), then the question: validate, or list the names to change. Offer the choices lettered
   with "(Recommended)" first, as in `asking-questions.md`.
2. Update `INDEX.md` (Plan: `awaiting surface validation`) and `tickets/<id>.md`, emit the `awaiting-user` dashboard
   event (`dashboard.md`), then **stop**. Do
   not start the explorer, a developer or any other step until the user replies.
3. On a validation, record it in `tickets/<id>.md` and `design.md` ("Public surface validated by the
   user") and continue to step 4b.
4. On requested changes, the propose subagent (resumed) updates `design.md`, `tasks.md` and the spec
   delta in one targeted edit pass; re-run the plan auditor only when the change touches slices,
   dependencies or the documentation tasks. Post the updated surface in the same format and ask for
   validation once more. Never implement a name the user has not validated.
5. Names the user imposes are binding: they are never reopened by a later agent, only listed in the
   digest.

## Step 2b — Audit the plan

Before implementation, spawn one subagent, `subagent_type: "drupal-factory:drupal-plan-auditor"`
(the `drupal-plan-auditor` agent of this plugin) — never the same subagent that drafted the proposal —
briefed only with `tickets/<ticket-id>.md` and the drafted OpenSpec artifact paths, to audit the
plan itself for gaps (unmapped acceptance criteria, undertraced judgment calls, an
incomplete/mistagged verification split, missing stateful-JS sequence coverage, an ADR/good-practices
area the plan doesn't visibly account for, documentation-impact tasks missing for a shape change,
slices that are not independently committable, a slice header missing its
Code/Verification/Exclusive-resources lines or the waves list, a "Code depends on" that is really
only a closing check and so needlessly serializes slices, a plan decision that depends on toolchain
behavior without a recorded scratch trial). It only reports findings (report file + one verdict
line, `autonomous-run.md`) — it never edits `tasks.md`/`design.md` itself. All findings are folded
as above. When the plan has a `## Public surface` section, the auditor also checks it (names
consistent with `tasks.md`, good-practices naming, typed signatures, no name missing).

## Step 3 — Plan approval

With `PUBLIC_SURFACE_VALIDATION` = `on`: once the findings are folded and `openspec validate` passes,
run the validation stop of the Public surface subsection above; the plan is then approved and the run
goes to the explore step. With `off`: the plan is self-approved, no relay and no stop: post one
progress line (plan ready, slices, waves) and go to the explore step. The plan, the verification split, the
test-data slice and every decision reach the user in the digest, where each decision is listed in
full (point, choice, main alternative), never summarised or pointed to `design.md`.

Nothing is implemented before the plan is written and audited, even something that looks
mechanical.

### ADR-copy criteria are already satisfied by renumbered copies

A ticket criterion to duplicate an ADR verbatim into `DOCS_ADR_DIR` is met when the ADR already exists there, even under a renumbered filename (collision rule of the project's CLAUDE.md). Propose and audit agents check `DOCS_ADR_DIR` first, copy nothing and ask nothing in that case; they only record the renumbering for the MR description.
