# Choose a model

The agent works with any chat model that supports tool calling through an OpenAI-compatible API. The default runs on your own machine and costs nothing.

| `LLM_PROVIDER` | Cost | Default `LLM_MODEL` | Needs |
|---|---|---|---|
| `ollama` (default) | Free, local | `qwen2.5:7b` | [Ollama](https://ollama.com) and about 5 GB of disk |
| `groq` | Free tier with rate limits | `llama-3.3-70b-versatile` | `LLM_API_KEY` from <https://console.groq.com> |
| `gemini` | Free tier with rate limits | `gemini-2.5-flash` | `LLM_API_KEY` from <https://aistudio.google.com> |
| `anthropic` | Paid | `claude-opus-5-5` | `uv sync --extra anthropic`, then `ant auth login` or `ANTHROPIC_API_KEY` |
| anything else | | set `LLM_MODEL` | `LLM_BASE_URL` of an OpenAI-compatible server (LM Studio, vLLM, llama.cpp) |

Free tiers change; check each provider's current limits. Hosted providers receive the code the agent reads, so use local Ollama for code you can't send out.

## Ollama (free, local)

```bash
curl -fsSL https://ollama.com/install.sh | sh     # macOS: brew install ollama
ollama pull qwen2.5:7b
OLLAMA_CONTEXT_LENGTH=32768 ollama serve          # if it is not already running as a service
```

Raise the context length. Ollama's default window is small, and file contents and search results fill it quickly. Then a model silently forgets what it read earlier.

Small local models are weaker investigators than large hosted ones: they make fewer, shallower tool calls and are more often wrong. The report's confidence and evidence links are there so a person can check. Models that handle tools well in Ollama include `qwen2.5:7b`, `qwen2.5:14b` and `llama3.1:8b`; bigger is better if your machine can hold it.

## Try it without Slack

```bash
uv run support-agent ask "checkout returns 500 when the cart has a discount code"
```

This prints the report as JSON, including `steps`, the tool calls the model made. Reading the steps is the fastest way to see why an answer is good or bad.

## How the loop works

1. The system prompt tells the model the default branch is production and how to investigate: search the code, read around the matches, check recent commits, look for earlier issues.
2. The model calls tools. Each result comes back with an **evidence ID** (`ev-` and 10 hex characters, a hash of the tool, its arguments and its result), cut to 8,000 characters so a big file cannot fill the context.
3. The model finishes by calling `submit_report`. Code, not the model, checks the report before it is accepted:
   - every evidence item cites an ID from this session, and that result mentions the cited path;
   - a high or medium confidence report cites at least one piece of evidence;
   - a fix names at least one file the model actually read with `read_file`.
   A rejected report goes back to the model with the list of problems. After three rejections the run ends.
4. Every run has a budget. When it is used up, the model must answer without tools, and a "high" confidence becomes "medium":

   | Setting | Default | Limits |
   |---|---|---|
   | `AGENT_MAX_TOOL_CALLS` | 30 | tool calls per investigation |
   | `AGENT_MAX_SECONDS` | 300 | wall-clock seconds |
   | `AGENT_MAX_TOKENS` | 400000 | tokens, as reported by the provider |

5. A model that cannot call tools well can still answer with a JSON report in its text. Evidence whose path never appeared in a tool result is dropped, and with nothing left the confidence becomes "low".

With `anthropic`, requests also use server-side refusal fallbacks (`fallbacks: "default"`): if the model declines a request, the API retries it on a fallback model.
