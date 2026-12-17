# AI Support Agent

A Slack support agent you can run for free on your own machine. Describe a production problem in a channel, and it investigates a GitHub repository the way a developer would: it reads the code, recent commits and related issues, tells you what it thinks is wrong and how sure it is, and can open a **draft** pull request with a fix or a workaround for a human to review.

```
@support-agent checkout returns 500 when the cart has a discount code
```

It is a learning project: how a Slack app is put together (manifest, tokens, Socket Mode, events, threads, reactions, buttons), and how an LLM agent investigates a codebase with tools.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env           # add your Slack and GitHub tokens
ollama pull qwen2.5:7b         # the free local model (see docs/llm-setup.md)
uv run support-agent run
```

| Guide | Covers |
|---|---|
| [`docs/slack-app-setup.md`](docs/slack-app-setup.md) | Creating the Slack app from [`manifest.yml`](manifest.yml) in a free workspace |
| [`docs/github-setup.md`](docs/github-setup.md) | Choosing the repository, a least-privilege token, and trying the tools from the terminal |
| [`docs/llm-setup.md`](docs/llm-setup.md) | Picking a model: free local Ollama by default, free hosted tiers, or Claude |
| [`docs/review-loop.md`](docs/review-loop.md) | How the agent answers review comments on its own draft PRs |
| [`docs/connectors.md`](docs/connectors.md) | Optional read-only access to production systems, off until you add credentials |

## What it does so far

- Connects over Socket Mode, so there is no public URL to host.
- Answers `@support-agent` mentions in a thread, with 👀 while working and ✅ when done.
- Asks what is wrong when it is mentioned with no description.
- Has read-only tools for one GitHub repository: list and read files, regex code search over a shallow clone, recent commits and diffs, issues and pull requests. Try them with `uv run support-agent tool`.
- Investigates with an LLM in a tool-calling loop and replaces its "Looking into it" message with a report: confidence, summary, root cause, evidence linked to the exact lines, a suggested fix and a workaround. Try it with `uv run support-agent ask "..."`.
- Checks every report in code before posting it: each claim cites an evidence ID from a tool result in that run, and every run has a budget of tool calls, time and tokens.
- Opens a **draft** pull request with the fix or the workaround when someone clicks the button under the report: one commit on a new `support-agent/` branch, for a person to review. It never merges. A fix must come with a test and may not weaken existing tests; a workaround script is a dry run unless run with `--apply`.
- Files each confident diagnosis as one GitHub issue per fault: a repeat becomes a comment, and a repeat after the issue is closed reopens it.
- Answers review comments on its own draft PRs: a reply to every ask, at most one commit per round, never a force-push, and a hand-over to a person after 6 rounds.
- Reads production systems through optional connectors, each off until you add its settings. `uv run support-agent connectors` shows which are on. So far: read-only SQL on Postgres, log search on Loki or Google Cloud Logging, Zendesk, Freshdesk and Jira tickets, and Cloud Run deployments.
- Masks secrets in everything the model reads and everything it posts.

## How it fits together

```mermaid
flowchart LR
    U[Slack thread] -- "@support-agent ..." --> S[Socket Mode app]
    S --> I[Investigator: LLM tool loop]
    I -- read-only tools --> G[(GitHub repo:<br/>code, commits, issues)]
    I -. "optional connectors, off by default" .-> C[(Postgres replica, logs,<br/>helpdesk, Jira, Cloud Run)]
    I -- report + buttons --> U
    U -- "Open draft fix PR" --> P[PR author: LLM writes the edits]
    P -- "branch + commit + draft PR" --> G
    R[Reviser: polls its PRs] -- "replies + one commit per round" --> G
    G -- review comments --> R
```

## Development

CI runs lint and tests on Python 3.11 to 3.13 for every pull request.

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
