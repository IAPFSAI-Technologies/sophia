"""Optional language-model adapters."""
from __future__ import annotations

from livekit.agents import llm
from livekit.plugins import openai, sarvam  # here, not in the function: plugins refuse to load outside the main thread

from app.core.config import config

if config().llm_provider == "bedrock":  # only in the voice image, see requirements-voice.txt
    from livekit.plugins import aws


def language_model() -> llm.LLM | None:
    c = config()
    if c.llm_provider == "sarvam" and c.sarvam_api_key:
        return sarvam.LLM(model=c.llm_model, api_key=c.sarvam_api_key, temperature=0.2, max_tokens=200)
    if c.llm_provider == "bedrock":
        if not c.llm_model.startswith("in."):
            raise SystemExit("LLM_MODEL must be an India inference profile (starts with 'in.') so processing stays in India")
        return aws.LLM(model=c.llm_model, region=c.aws_region, temperature=0.2, max_output_tokens=200)
    if c.llm_provider == "openai_compatible" and c.llm_base_url:
        return openai.LLM(model=c.llm_model, base_url=c.llm_base_url, api_key=c.llm_api_key or "none", temperature=0.2)
    return None
