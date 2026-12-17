import os

from .base import Provider

PRESETS = {
    "ollama": ("http://localhost:11434/v1", "qwen2.5:7b"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-2.5-flash"),
}


def provider_from_env() -> Provider:
    name = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
    model = os.getenv("LLM_MODEL", "").strip()
    if name == "anthropic":
        from .anthropic_provider import DEFAULT_MODEL, AnthropicProvider

        return AnthropicProvider(model or DEFAULT_MODEL, os.getenv("LLM_EFFORT", "medium"))
    from .openai_compatible import OpenAICompatibleProvider

    base_url, default_model = PRESETS.get(name, (None, None))
    base_url = os.getenv("LLM_BASE_URL", "").strip() or base_url
    if not base_url:
        raise ValueError(f"Unknown LLM_PROVIDER {name!r}: use ollama, groq, gemini, anthropic, or set LLM_BASE_URL")
    return OpenAICompatibleProvider(model or default_model, base_url, os.getenv("LLM_API_KEY", ""), name=name)
