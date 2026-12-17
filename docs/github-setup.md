# Point the agent at a repository

The agent treats one GitHub repository as "production": the code on its default branch is what is running, its commits are what changed lately, and its issues are what people have already reported.

## Pick a repository

Use one you own. A small app with a real bug or two makes a good sandbox. Set it in `.env`:

```bash
GITHUB_REPO=your-name/your-app
```

## Make a fine-grained token

1. GitHub → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Repository access**: *Only select repositories*, and pick just `GITHUB_REPO`.
3. **Permissions** (repository):

| Permission | Access | Used for |
|---|---|---|
| Metadata | Read | Always required |
| Contents | Read | Reading files, commits and the shallow clone |
| Issues | Read and write | Searching earlier reports, and one issue per fault (read is enough with `AGENT_TRACK_ISSUES=false`) |
| Pull requests | Read | Searching earlier fixes |

4. Copy the token into `GITHUB_TOKEN` in `.env`.

To let it open draft pull requests, change **Contents** and **Pull requests** to *Read and write*. Leave out **Workflows**: without it the token cannot change `.github/workflows`, so a generated change can never alter CI. (The agent also refuses those paths itself.) Without write access everything else still works, and the PR buttons answer with GitHub's permission error.

## Try the tools without Slack

Every tool the agent can call also runs from the terminal:

```bash
uv run support-agent tool                                   # list the tools
uv run support-agent tool search_code query="discount" path=app
uv run support-agent tool read_file path=app/checkout.py start_line=40 end_line=80
uv run support-agent tool recent_commits path=app/checkout.py
uv run support-agent tool search_issues query="checkout 500"
```

`search_code` runs `git grep` on a shallow clone kept in `~/.cache/ai-support-agent` (set `AGENT_CACHE_DIR` to move it), refreshed at most once a minute. GitHub's own code-search API skips many small and new repositories, so it is only the fallback when `git` is missing.

## What the tools can and cannot do

| Tool | Reads |
|---|---|
| `repo_info` | Description, language, default branch |
| `list_dir`, `read_file` | Files on the default branch, with line numbers and links |
| `search_code` | Regex search across the default branch |
| `recent_commits`, `get_commit` | Commit history, optionally per path, and diffs |
| `search_issues`, `get_issue` | Issues and pull requests with comments |

Every investigation tool is read-only. Only the **Open draft PR** buttons write, and they follow these rules:

- One new branch under `support-agent/` and one commit, based on the head of the default branch. Nothing is ever pushed to an existing branch.
- The pull request is always a **draft**. The agent never merges, approves or marks one ready.
- At most 5 files, never under `.github/` or `.git/`, and no `..` in paths.
- Each edit is a find-and-replace whose "find" text must appear exactly once in the current file. If the model copies the code wrong, it gets the error back once to correct it, and otherwise the PR is not opened.
- The PR body says it was written by an AI model, and carries the report, the evidence links and the original question.
- Code checks the shape of the change before anything is pushed:

  | Kind | Must | Must not |
  |---|---|---|
  | Fix | change application code, and add or update a test (set `AGENT_FIX_REQUIRES_TEST=false` for a repo with no tests) | delete assertions or add skip markers (`@pytest.mark.skip`, `it.skip`, `xit`, `@Disabled`, `t.Skip`) |
  | Workaround | make any new script under `scripts/`, `bin/`, `tasks/` or `jobs/` a dry run unless run with `--apply` | change an existing test |

  A change that breaks a rule goes back to the model once with the reasons, like an edit that does not apply.

## Secrets

Secrets are masked before the model sees a tool result, and again before anything is posted to Slack or GitHub:

- tokens with a known shape (GitHub, Slack, AWS, Google, OpenAI and Anthropic keys, JWTs, private key blocks), `Bearer` values and passwords inside URLs;
- the value of every environment variable whose name contains `TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `PRIVATE_KEY`, `DATABASE_URL` or `DSN`.

Source code is otherwise left as it is, so the model can still copy it exactly for a find-and-replace. Data from logs, databases and tickets also loses `password=…`-style values, email addresses and phone numbers. An edit that contains a secret, or `[REDACTED]`, is refused.

## One issue per fault

When a report has medium or high confidence, the agent files it as a GitHub issue labelled `support-agent`, so the same bug reported ten times is one issue with ten comments, not ten issues.

- **Fingerprint:** the first 16 hex characters of a SHA-256 over the repository, the fault's file and its function, class or route (lower-cased). When the model names no fault location, the first evidence file and the first eight words of the root cause stand in. The fingerprint is stored in the issue body as a hidden marker.
- **New fault:** a new issue with the diagnosis and evidence links.
- **Repeat, issue open:** a "Seen again" comment and the `recurring` label.
- **Repeat, issue closed:** the issue is reopened with the `recurred` label, because the fix did not hold.
- Draft PRs link the issue: a fix says `Fixes #N` (merging it closes the issue), a workaround says `Refs #N`.
- The Slack reply says which issue it is. If GitHub refuses (for example the token has only read access), the report is still posted.

Turn it off with `AGENT_TRACK_ISSUES=false`.
