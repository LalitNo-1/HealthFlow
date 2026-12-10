"""Azure OpenAI adapter (optional; install with `pip install -e "backend[azure]"`).

Auth: managed identity / Entra ID via azure-identity when AZURE_OPENAI_API_KEY is unset
(Phase 4 wires this up in Container Apps); API key only for local experiments.
"""

from __future__ import annotations

import os


class AzureOpenAILLM:
    def __init__(self) -> None:
        try:
            from openai import AzureOpenAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("openai package not installed; use llm_provider=fake or install backend[azure]") from exc

        endpoint = os.environ["AZURE_OPENAI_ENDPOINT"]
        self.deployment = os.environ["AZURE_OPENAI_DEPLOYMENT"]
        api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")
        api_key = os.environ.get("AZURE_OPENAI_API_KEY")
        if api_key:
            self._client = AzureOpenAI(azure_endpoint=endpoint, api_key=api_key, api_version=api_version)
        else:  # pragma: no cover - requires Azure
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider

            token_provider = get_bearer_token_provider(
                DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
            )
            self._client = AzureOpenAI(
                azure_endpoint=endpoint, azure_ad_token_provider=token_provider, api_version=api_version
            )
        self.name = f"azure-openai:{self.deployment}"

    def complete(self, task: str, system: str, user: str) -> str:  # pragma: no cover - requires Azure
        resp = self._client.chat.completions.create(
            model=self.deployment,
            temperature=0,
            max_tokens=400,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            timeout=10,
        )
        return resp.choices[0].message.content or ""
