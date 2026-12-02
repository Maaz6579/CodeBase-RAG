from dataclasses import dataclass

@dataclass(frozen=True)
class ProviderStatus:
    configured: bool
    name: str
    message: str

def provider_status(name: str, api_key: str | None) -> ProviderStatus:
    if name.lower() in {"", "none", "disabled"}:
        return ProviderStatus(False, "none", "Search-only mode: configure an LLM provider for synthesized answers.")
    if not api_key:
        return ProviderStatus(False, name, "The selected LLM provider is missing its API key.")
    return ProviderStatus(True, name, "LLM provider configured.")

