# Test report EVT-100

> 2 tickets delivered of 2 · 1 decision to confirm · 1 point not verified

## 1. Before you test

- **Branch:** `EVT-100`; **merge request:** [!41](https://git.example.com/acme/site/-/merge_requests/41)
- **Merge and deploy order:** single merge request
- **Environment:** deploy the branch, then `drush updb -y`, `drush cim -y`, `drush cr`
- **Test data:** three events: two with a city set, one without
- **Known reds before this run (do not investigate):** `EventFeedTest::testTimezone` (already red on the base commit)

## 2. Checks to run

### EVT-101 — Expose the city field of events

- [ ] Open `/api/events` as an anonymous visitor
  - Expected: each event has a `city` entry; the event without a city has `null`, not an error
  - Source: Jira criterion 1
- [ ] Save an event in the back office, then reload `/api/events`
  - Expected: the response reflects the change at once (cache tag invalidated)
  - Source: spec scenario "listing is invalidated on save"

### EVT-102 — City selector on the event form

- [ ] Back office: `/node/add/event` as an editor
  - Expected: the city field is in the "Location" group, after the venue
  - Source: decision D1
- [ ] Save an event with no title
  - Expected: a validation message, nothing created
  - Source: not run: no editor session was available during the run

## 3. Decisions to confirm

| Ref | Point | Choice made | Alternative | Risk | How to reverse |
|-----|-------|-------------|-------------|------|----------------|
| D1 | Position of the city field | In "Location", after the venue | In "Dates" | Low | Reorder the form display and export the config |

## 4. Not verified

- The validation message of an event without a title (no editor session), see the second check of EVT-102.

## 5. Blocked or failed tickets

- none
