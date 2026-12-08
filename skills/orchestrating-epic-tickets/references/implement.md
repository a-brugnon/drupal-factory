# Loop steps 4b and 5 — Explore, then Implement

## Step 4b — Explore

Once the plan is audited and folded, before spawning the implementation subagent, spawn a separate, disposable,
read-only explorer subagent (`Explore` agent type, or `general-purpose` restricted to read-only
tools) — never the implementation agent itself doing this work. Brief it with the same
exploration-scope rule as step 5 below (default to `CUSTOM_MODULES_DIR` and the custom themes directory;
only reach into `web/core/`/`vendor/`/contrib for a specific, already-identified API, and read
just that class/method, never a whole file "to see how it works").

**Light explore:** when the change is config/docs only (no PHP) and the approved `design.md`/`tasks.md` already name the exact files, the explorer only confirms those paths exist and records line ranges (aim: about 15-20k tokens), does not re-read what `proposal.md`/`design.md` already cite, and the later slice agents extend `tickets/<id>.explore.md` instead of each writing a per-slice file. Full exploration stays mandatory for any ticket that touches code.

Point it at the ticket's approved OpenSpec artifact file paths (`proposal.md`/`design.md`/
`tasks.md`/spec delta), `tickets/<ticket-id>.md`, and `repo-map.md` (see `state-directory.md`) —
it reads these itself rather than having their content pasted into its prompt. Tell it to check
`repo-map.md` before re-locating something from scratch — but to actually re-verify (not blindly
trust) an entry whose file path no longer exists or that falls in the exact area this ticket
touches.

Ask it to return, not full file contents, but a *targeted reference list*: exact files to
create/modify, the specific existing classes/methods relevant to each (with a one-line reason),
any core/contrib API surface the ticket needs (class + method signature, not the whole file), and
relevant `DOCS_MODULES_DIR`/`DOCS_ENDPOINTS_DIR` files to update. **Have it write that list to
`tickets/<ticket-id>.explore.md`** (file, symbol, line range, one-line reason, plus the files it
deliberately excluded), a living file the implementation agent keeps up to date (step 5) and that
the reviewers may use as a "do not re-discover" hint (it lists code locations only, so the
spec-compliance reviewer's blindness to ticket text is untouched). Append every newly-located
class/service/API surface to `repo-map.md` before the agent finishes (never delete existing
entries).

Pass the reference list directly into the implementation subagent's prompt in step 5 — the
implementation agent should open exactly those files/methods first, rather than re-discovering
the repo structure itself via broad `grep`/`find`/whole-file reads. This does not replace the
implementation agent's own judgment mid-task (it can still explore further if the reference list
turns out incomplete) — it just gives it a head start that avoids redundant broad exploration,
this ticket and the next.

## Step 5 — Implement

Only after the explorer has returned, spawn `subagent_type: "drupal-factory:drupal-developer"`
(the `drupal-developer` agent of this plugin) **once per slice** of the planned slicing (a fresh agent
per slice, given only that slice's task lines, the ticket's `tickets/<id>.explore.md` and the
interfaces earlier slices already committed; never resume one agent across slices; a slice
returns a checkpoint after about 40 tool calls if unfinished) to code/test/commit against the
planned artifacts.

### Briefing the agent

That agent's own system prompt already covers this repo's Drupal conventions, exploration scoping
(`CUSTOM_MODULES_DIR` and the custom themes directory by default), the `phpunit-run.sh`/`drush-run.sh`
wrappers (`phpunit-run.sh --filter <Class> <path/to/Test.php>`: always a path after `--filter`,
the wrapper exits 2 otherwise; several classes of one directory in a single `--parallel` call), how
to wait for a long command (Bash `timeout`, never `sleep`), the config-export requirement,
and the mandatory `drush cr` + live smoke check after any constructor/service-wiring change — do
not re-explain any of that in the prompt; it only needs ticket-specific pointers: the approved
OpenSpec artifact paths, `tickets/<ticket-id>.md`, and the step 4b reference list
(files/classes/methods to open first, rather than re-discovering the repo structure via broad
`grep`/`find`/whole-file reads — this does not remove the agent's own judgment mid-task if the
list turns out incomplete). Commits still follow the commit format of the project's CLAUDE.md
(also baked into the agent, restated here only because it's a hard repo rule). Ask it
to end its report with the dev/tests self-estimate required by `usage-watch.md`.

### Waves

**The waves are planned once, with the plan** (`tasks.md`): launch each wave yourself with no stop,
and move on to the next wave when it is back. Only if a wave turns out to differ from the plan (a
slice needs a file or class another slice of the wave creates, a tag was wrong, an agent reports a
file outside its slice) stop launching, run the affected slices one at a time, and record the
deviation for the digest.

**Slices of one wave run concurrently**: spawn all of a wave's `drupal-developer` agents in a
single message, and start the next wave only when every agent of the current one has returned. A
wave is valid only if no slice has a *code* dependency on another of the same wave, no two slices
share an exclusive resource, and a slice tagged `composer` shares its wave only with slices that
need nothing from `vendor/` (no `phpunit-run.sh`, `drush-run.sh` or other PHP command, for
example documentation-only slices). A *verification* dependency is honored by running that check
after the wave, not by delaying the code. If the plan has no waves, or any doubt about
independence, fall back to one slice at a time.

In a concurrent wave the working tree and git index are shared (no worktree isolation: a worktree has no Drupal runtime, `vendor/` or database of its own), so
tell each agent, in addition to its slice:

- (a) commit only its own files with `git commit -m ... -- <its paths>` (never `git add -A`,
  `git add .` or `git commit -a`), retrying once if `.git/index.lock` exists;
- (b) write its explore updates to `tickets/<id>.explore.slice-<n>.md` instead of the shared
  file, which the orchestrator merges once the wave is back, mechanically and without reading the
  files into its context: a shell append of each slice file to `tickets/<id>.explore.md` under a
  `## Slice <n> (wave <k>)` heading, then deletion of the slice file; when the same file/symbol
  appears twice in `explore.md` the later entry supersedes the earlier one (a slice that moved a
  listed range records the new range in its own file), so the next wave's agents read the last
  entry;
- (c) never run `drush config:export`/`config:import`/`updb` unless it is the wave's only
  `config-sync` slice.

After the wave, check `git status` for files no slice claimed, and run the wave's
verification-dependent checks. This changes only how a wave runs; the review
order and the fix policy are untouched. Outside a concurrent wave the agent updates
`tickets/<id>.explore.md` as it implements (new files and symbols, line ranges that moved, extra
files it had to open).

### Verification

Perform only the checks tagged `Claude` in the ticket's `tasks.md` Verification section yourself
(this covers the `drush cr` + live smoke check above, which is scriptable). For any check tagged
`User`, do not drive a browser to reach the same conclusion yourself — describe in the digest
exactly what to look at and how; the item stays unticked until the user confirms it.

### Citation hygiene gate before the reviewers

Before spawning any reviewer on a ticket that touches `DOCS_DIR`, ADR copies or OpenSpec artifacts, the
orchestrator runs two mechanical greps itself and has every hit fixed in the same dev pass:

- identifiers the project's CLAUDE.md forbids citing in docs and OpenSpec artifacts (for example a
  placeholder or pointer identifier of a retired specification repository, when the project's CLAUDE.md
  requires the real tracker key instead): grep the ticket's diff (`git diff <base>..HEAD | grep -nE '<pattern>'`)
  and `openspec/changes/<change>/` (outside verbatim ADR copies) for the pattern, and use the real key, or a
  description in words when no key exists yet;
- after any ADR renumbering (collision rule of the project's CLAUDE.md), `grep -rnE '\b<old number>\b'` over
  `DOCS_DIR` and `openspec` for the old number, so no link label, plain-text mention or heading still names it.

### Definition of "implementation done"

Passing tests only prove the code. Do not report a ticket's implementation done without a clean
`drush config:status` for ticket-relevant config (it can still show "Only in DB"/"Different"
until exported; unexported config is an incomplete implementation), and, whenever a class's
constructor/service wiring changed, without `drush cr` plus a live smoke check (e.g. actually
build the form via `\Drupal::formBuilder()`) — kernel tests rebuild the container from scratch
and cannot catch a stale compiled container on the real site.

Use `phpunit-run.sh`/`drush-run.sh`, never raw `phpunit`/`drush`; scope every test run with
`--filter` to the tests covering this ticket's changes. Never run the whole suite or a whole test
directory, not even as a final check "to be safe" before the digest — that is the CI pipeline's job.
