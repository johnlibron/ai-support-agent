# Review loop: the agent answers comments on its own draft PRs

Once a draft PR is open, review it like any other. The agent checks its open `support-agent/` pull requests every 2 minutes and answers what reviewers asked.

There is no webhook, so there is still no public URL to host: the agent polls the GitHub API instead.

## What counts as an ask

| Where | Counts when |
|---|---|
| An inline review comment on a line | always |
| A review with a written summary | the summary is not empty |
| A comment in the PR conversation | it mentions `@support-agent` |

Only people with write access count (GitHub's author association `OWNER`, `MEMBER` or `COLLABORATOR`). The agent's own comments carry a hidden `<!-- support-agent:… -->` marker and are never treated as asks, so it works even when its token belongs to your own account.

## One round

1. The model gets the PR's title, body, changed files and every new ask, plus a `read_pull_file` tool that reads files at the PR's head (the other tools read the default branch).
2. It must reply to **every ask exactly once**, as one of `answer`, `changed`, `declined` or `question`. A `changed` reply needs a code edit, and an edit needs a `changed` reply. Code checks this, and a bad answer goes back to the model once.
3. Edits follow the same rules as the first commit: find-and-replace that matches once, at most 5 files, no secrets, and tests may not be weakened.
4. The revision is saved to `AGENT_CACHE_DIR/revisions` before anything is written, so a crash posts the saved replies instead of asking the model again.
5. It pushes **one commit** on top of the head it read, with `force: false`. If a person pushed in the meantime, the push is refused and the agent tries again next time on the new head. It never overwrites someone's work.
6. Inline comments get a reply in their own thread. Everything else is answered in one conversation comment, which records the round number and the asks it handled.

After 6 rounds (`AGENT_MAX_REVISION_ROUNDS`) the agent says it is handing over to a person and stops pushing to that PR.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `AGENT_REVISE` | `true` | Run the review loop inside `support-agent run` |
| `AGENT_REVISE_INTERVAL` | `120` | Seconds between checks |
| `AGENT_MAX_REVISION_ROUNDS` | `6` | Rounds before handing over to a person |

Run one check by hand with `uv run support-agent revise --once`, or poll without Slack with `uv run support-agent revise`.

The token needs **Contents** and **Pull requests** *Read and write*, as for opening PRs.
