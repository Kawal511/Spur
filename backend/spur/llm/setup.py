"""Choose the model providers from the settings."""

from pydantic import SecretStr

from spur.llm.client import Budget, ModelClient
from spur.llm.fake import FakeModel
from spur.llm.http import HttpProvider
from spur.llm.types import Provider
from spur.settings import Settings


def needed(key: SecretStr | None, name: str) -> SecretStr:
    if key is None or not key.get_secret_value():
        raise RuntimeError(f"{name} is needed for the chosen model, but it is not set")
    return key


def make_client(
    settings: Settings | None = None,
    use_cache: bool = True,
    order: str | None = None,
    db_name: str | None = None,
    fallback: bool = True,
) -> ModelClient:
    """Create the providers in the order given by SPUR_LLM_PROVIDERS, such as 'groq,gemini'.

    The fake model is never a silent fallback: it can only be chosen alone. The Gemini limits are a
    cautious guess, because Google shows the real ones only inside an account. The Cerebras limits
    are those of its free trial.
    """
    settings = settings or Settings()
    names = [name.strip() for name in (order or settings.llm_providers).split(",") if name.strip()]
    if "fake" in names and names != ["fake"]:
        raise RuntimeError("The fake model cannot be combined with real models")
    providers: list[Provider] = []
    budgets = {}
    for name in names:
        if name == "fake":
            providers.append(FakeModel())
        elif name == "groq":
            key = needed(settings.groq_api_key, "SPUR_GROQ_API_KEY")
            url = "https://api.groq.com/openai/v1/"
            providers.append(HttpProvider("groq", url, settings.groq_model, key, 10, 8000))
        elif name == "cerebras":
            key = needed(settings.cerebras_api_key, "SPUR_CEREBRAS_API_KEY")
            url = "https://api.cerebras.ai/v1/"
            providers.append(HttpProvider(name, url, settings.cerebras_model, key, 5, 30_000))
            budgets[name] = Budget(0.35, 0.75, settings.cerebras_budget_usd)
        elif name == "gemini":
            key = needed(settings.gemini_api_key, "SPUR_GEMINI_API_KEY")
            url = "https://generativelanguage.googleapis.com/v1beta/openai/"
            providers.append(HttpProvider("gemini", url, settings.gemini_model, key, 5, 60_000))
        else:
            raise RuntimeError(f"Unknown model provider: {name}")
    return ModelClient(
        providers, db_name or settings.db_name, use_cache, fallback=fallback, budgets=budgets
    )
