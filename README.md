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

## What it does so far

- Connects over Socket Mode, so there is no public URL to host.
- Answers `@support-agent` mentions in a thread, with 👀 while working and ✅ when done.
- Asks what is wrong when it is mentioned with no description.
- Has read-only tools for one GitHub repository: list and read files, regex code search over a shallow clone, recent commits and diffs, issues and pull requests. Try them with `uv run support-agent tool`.
- Investigates with an LLM in a tool-calling loop and replaces its "Looking into it" message with a report: confidence, summary, root cause, evidence linked to the exact lines, a suggested fix and a workaround. Try it with `uv run support-agent ask "..."`.

## Development

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
