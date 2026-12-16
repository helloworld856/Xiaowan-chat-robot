"""Shared model selection and API key validation schemas."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from app.llm.catalog import BaseURL, ModelMerchant

DEFAULT_AGENT_TEMPERATURE = 0.3
MIN_AGENT_TEMPERATURE = 0.0
MAX_AGENT_TEMPERATURE = 1.2
MIN_AGENT_MAX_TOKENS = 128
MAX_AGENT_MAX_TOKENS = 32768


def validate_api_key(value: SecretStr) -> SecretStr:
    key = value.get_secret_value().strip()
    if not key or not key.isascii() or any(char.isspace() or ord(char) < 33 or ord(char) == 127 for char in key):
        raise ValueError('API Key 格式无效')
    return SecretStr(key)


def _normalize_temperature(value: float) -> float:
    return round(float(value), 2)


ApiKey = Annotated[SecretStr, Field(min_length=1, max_length=1024), AfterValidator(validate_api_key)]
AgentTemperature = Annotated[
    float,
    Field(ge=MIN_AGENT_TEMPERATURE, le=MAX_AGENT_TEMPERATURE, allow_inf_nan=False),
    AfterValidator(_normalize_temperature),
]
AgentMaxTokens = Annotated[int, Field(ge=MIN_AGENT_MAX_TOKENS, le=MAX_AGENT_MAX_TOKENS)]


def agent_generation_kwargs(temperature: float = DEFAULT_AGENT_TEMPERATURE,
                            max_tokens: int | None = None) -> dict:
    extra = {}
    if temperature != DEFAULT_AGENT_TEMPERATURE:
        extra['temperature'] = temperature
    if max_tokens is not None:
        extra['max_tokens'] = max_tokens
    return extra


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, hide_input_in_errors=True)
    model_merchant: ModelMerchant
    model_name: str = Field(min_length=1, max_length=200)


class ModelSettings(ModelSelection):
    base_url: BaseURL = ''
    temperature: AgentTemperature = DEFAULT_AGENT_TEMPERATURE
    max_tokens: AgentMaxTokens | None = None
