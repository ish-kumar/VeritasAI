import pytest

from src.utils.llm_client import LLMClient


def _groq_llm(settings, **overrides):
    settings.llm_provider = "groq"
    settings.groq_api_key = "test-key"
    for name, value in overrides.items():
        setattr(settings, name, value)
    return LLMClient()._get_llm()


def test_default_model_is_gpt_oss_with_low_reasoning(isolated_settings):
    llm = _groq_llm(isolated_settings)
    assert (llm.model_name, llm.reasoning_effort) == ("openai/gpt-oss-20b", "low")


@pytest.mark.parametrize("model,configured,expected", [
    ("some/other-model", None, None),
    ("openai/gpt-oss-20b", "medium", "medium"),
])
def test_configured_model_is_used_as_is(isolated_settings, model, configured, expected):
    llm = _groq_llm(isolated_settings, llm_model=model, llm_reasoning_effort=configured)
    assert (llm.model_name, llm.reasoning_effort) == (model, expected)
