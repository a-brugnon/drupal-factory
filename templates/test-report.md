# Test report <RUN-ID>

> <N> tickets delivered of <M> · <K> decisions to confirm · <J> points not verified

## 1. Before you test

- **Branch:** `<branch>`; **merge request:** <url>
- **Merge and deploy order:** <order, or "single merge request">
- **Environment:** <deployment, `drush cim -y`, locale import, `drush cr`, ...>
- **Test data:** <what must exist before testing, or "none">
- **Known reds before this run (do not investigate):** <tests or jobs already red, or "none">

## 2. Checks to run

### <TICKET-KEY> — <ticket title>

- [ ] <what to do: URL, back-office path, drush or API call>
  - Expected: <the observable result>
  - Source: <Jira criterion N | spec scenario "<name>" | decision <ref> | not run: <why>>
- [ ] <next check>
  - Expected: <result>
  - Source: <source>

## 3. Decisions to confirm

| Ref | Point | Choice made | Alternative | Risk | How to reverse |
|-----|-------|-------------|-------------|------|----------------|
| D1 | <point> | <choice> | <alternative> | Low / Medium | <how> |

## 4. Not verified

- <what could not be checked (no live environment, tool absent, baseline red) and why>

## 5. Blocked or failed tickets

- <ticket, reason, what is needed to unblock it, or "none">
