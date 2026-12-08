---
description: Initialize drupal-factory in the current Drupal project (profile, docs skeleton, CLAUDE.md conventions, ignore rules).
allowed-tools: Bash, Read, Edit, Write, Glob, Grep, AskUserQuestion
---

Initialize the drupal-factory plugin in the current project. Work in the project's repository root.

1. **Run the initializer.** `bash ${CLAUDE_PLUGIN_ROOT}/scripts/init-project.sh`. It never overwrites a file; report which files it created and which already existed.

2. **Fill the project profile `.drupal-factory/profile.env` from the project itself**, not from guesses. Read:
   - `composer.json` and `web/modules/custom` (or the project's custom-module directory): `CUSTOM_MODULES_DIR`, and `CUSTOM_MODULE_PREFIX` from the common prefix of the custom module names;
   - `.ddev/config.yaml` (runtime: `RUNTIME_EXEC="ddev exec"`, site URL `LOCAL_SITE_URL`), or set `RUNTIME_EXEC=""` when PHP runs on the host;
   - the Drupal settings for the configuration sync directory (`CONFIG_SYNC_DIR`) and the presence of a `recipes/` directory (`RECIPES_DIR`);
   - `git branch -a` and the remote for `MAIN_BRANCH` and `INTEGRATION_BRANCH`;
   - recent commit subjects and branch names for the ticket key shape (`TICKET_KEY_REGEX`).
   Replace the template's placeholder values with what you found. Leave nothing at its placeholder value silently: list every value you could not determine.

3. **Ask the user, in one question round, for what only they know**: the Jira base URL, the Jira project key, the workflow status names in order (`JIRA_STATUS_ORDER`, `JIRA_STATUS_IN_PROGRESS`, `JIRA_STATUS_CODE_REVIEW`), how epics hold their children (`JIRA_EPIC_CHILDREN`: the `parent` field, the default, or a link type such as `link:Contain`), whether to keep the Public surface validation of the epic orchestrator on (`PUBLIC_SURFACE_VALIDATION`, default `on`: the run stops once per ticket for you to validate the names and signatures before implementation) or switch it off, and the project's commit message format and branch naming if the project has no CLAUDE.md yet. Write the answers into the profile.

4. **CLAUDE.md.** If the project has no `CLAUDE.md`, create it from `${CLAUDE_PLUGIN_ROOT}/templates/CLAUDE.snippet.md`, adapted with the answers of step 3. If it has one, show which parts of the snippet it lacks (ticket and branch rules, commit format, documentation rules) and ask before appending them. Never rewrite existing rules.

5. **Jira credentials.** Never ask for the token in the conversation and never write it anywhere. Tell the user to create the file named by `JIRA_CREDENTIALS_FILE`, outside the repository, with `export JIRA_EMAIL=...` and `export JIRA_API_TOKEN=...`, then `chmod 600` it, and to run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/jira.sh <TICKET> get` to test it.

6. **Check the result.** Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/preflight.sh` and `bash ${CLAUDE_PLUGIN_ROOT}/scripts/check-docs.sh`. Report their output as is. Missing documentation for existing modules is expected on an existing project: summarize the errors by module and endpoint, and offer (do not start) the documentation work as a separate ticket.

7. **Report in a short list**: files created, profile values found vs asked vs still unknown, what the user must still do (credentials, every WARN line of `preflight.sh`, such as the test tools to install, with `drupal/core-dev` pinned to the minor version of `drupal/core` (`composer require --dev "drupal/core-dev:11.4.*" -W` for Drupal 11.4 first, then `composer require --dev brianium/paratest` without `-W`, in that order), the OpenSpec CLI, or the Jira credentials), and the next step: run the `orchestrating-epic-tickets` skill on a first small ticket.

Do not commit anything and do not push.
