"""Shared model selection and API key validation schemas."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from app.llm.catalog import BaseURL, ModelMerchant


def validate_api_key(value: SecretStr) -> SecretStr:
    key = value.get_secret_value().strip()
    if not key or not key.isascii() or any(char.isspace() or ord(char) < 33 or ord(char) == 127 for char in key):
        raise ValueError('API Key 格式无效')
    return SecretStr(key)


ApiKey = Annotated[SecretStr, Field(min_length=1, max_length=1024), AfterValidator(validate_api_key)]


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, hide_input_in_errors=True)
    model_merchant: ModelMerchant
    model_name: str = Field(min_length=1, max_length=200)


class ModelSettings(ModelSelection):
    base_url: BaseURL = ''
