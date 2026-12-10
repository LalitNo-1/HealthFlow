from __future__ import annotations

from app.config import Settings
from app.llm.base import LLMClient


def make_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "azure":
        from app.llm.azure import AzureOpenAILLM

        return AzureOpenAILLM()
    from app.llm.fake import FakeLLM

    return FakeLLM()
