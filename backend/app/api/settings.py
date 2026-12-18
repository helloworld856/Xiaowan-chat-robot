from logging import WARNING

import pymysql
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.accounts.long_term_memory import LongTermMemory, read_memory, save_memory
from app.accounts.preferences import Preferences
from app.llm.catalog import ModelAdapter, ModelMerchant
from app.llm.schemas import DEFAULT_AGENT_TEMPERATURE, ModelSettings
from app.logger.account_logging import log_event

router = APIRouter()


class ModelPriceHint(BaseModel):
    input_price: float
    output_price: float


class ProviderOptions(BaseModel):
    default_model: str
    default_address: str
    default_adapter: ModelAdapter = 'openai'
    names: list[str]
    saved_model: str | None = None
    saved_address: str | None = None
    saved_temperature: float = DEFAULT_AGENT_TEMPERATURE
    saved_max_tokens: int | None = None
    has_saved_key: bool = False
    prices: dict[str, ModelPriceHint] = Field(default_factory=dict)


class ModelOptions(BaseModel):
    default_provider: ModelMerchant
    providers: dict[ModelMerchant, ProviderOptions]


class UserSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: ModelSettings | None = None
    preferences: Preferences = Field(default_factory=Preferences)
    model_ready: bool
    model_options: ModelOptions


def _read_catalog_prices(request: Request) -> dict[tuple[str, str], ModelPriceHint]:
    usage_store = getattr(request.app.state, 'usage', None)
    if usage_store is None or not hasattr(usage_store, 'catalog_prices'):
        return {}
    try:
        raw = usage_store.catalog_prices()
        return {
            key: ModelPriceHint(input_price=rates[0], output_price=rates[1])
            for key, rates in raw.items()
        }
    except Exception as error:
        log_event('model_prices_hint_failed', level=WARNING, error=type(error).__name__)
        return {}


def model_options_for(request: Request) -> ModelOptions:
    user = request.state.user
    catalog = request.app.state.personal_models.catalog
    addresses = {}
    saved_models = {}
    saved_temperatures = {}
    saved_max_tokens = {}
    saved_keys = set()
    try:
        if user.role == 'admin':
            admin = request.app.state.model_configuration.admin_models.get()
            addresses = {merchant: entry.base_url for merchant, entry in admin.providers.items()}
            saved_models = {merchant: entry.model_name for merchant, entry in admin.providers.items()}
            saved_temperatures = {merchant: entry.temperature for merchant, entry in admin.providers.items()}
            saved_max_tokens = {merchant: entry.max_tokens for merchant, entry in admin.providers.items()}
            saved_keys = {merchant for merchant in catalog.providers if admin.key_for(merchant) is not None}
        else:
            personal_store = request.app.state.personal_models
            if hasattr(personal_store, 'saved_provider_details'):
                details = personal_store.saved_provider_details(user.id)
                addresses = {
                    merchant: address
                    for merchant, (_, address, _, _, _) in details.items()
                    if merchant in catalog.providers and address != catalog.providers[merchant].base_url
                }
                saved_models = {merchant: name for merchant, (name, _, _, _, _) in details.items()}
                saved_temperatures = {merchant: temp for merchant, (_, _, _, temp, _) in details.items()}
                saved_max_tokens = {merchant: tokens for merchant, (_, _, _, _, tokens) in details.items()}
                saved_keys = {merchant for merchant, (_, _, has_key, _, _) in details.items() if has_key}
            else:
                choices = personal_store.saved_choices(user.id)
                addresses = {
                    merchant: address
                    for merchant, (_, address, _) in choices.items()
                    if merchant in catalog.providers and address != catalog.providers[merchant].base_url
                }
                saved_models = {merchant: name for merchant, (name, _, _) in choices.items()}
                saved_keys = {merchant for merchant, (_, _, has_key) in choices.items() if has_key}
    except (OSError, ValueError) as error:
        log_event('model_options_read_failed', level=WARNING, error=type(error).__name__)

    price_map = _read_catalog_prices(request)
    # 只构造网页需要的公开字段，任何账号的密钥都不会随设置返回。
    return ModelOptions(default_provider=catalog.default_provider, providers={
        merchant: ProviderOptions(
            default_model=provider.default_model,
            default_address=provider.base_url,
            default_adapter=provider.adapter,
            names=provider.models,
            saved_model=saved_models.get(merchant),
            saved_address=addresses.get(merchant),
            saved_temperature=saved_temperatures.get(merchant, DEFAULT_AGENT_TEMPERATURE),
            saved_max_tokens=saved_max_tokens.get(merchant),
            has_saved_key=merchant in saved_keys,
            prices={
                name: price_map[(merchant, name)]
                for name in provider.models
                if (merchant, name) in price_map
            },
        )
        for merchant, provider in catalog.providers.items()
    })


def settings_for(request: Request, preferences: Preferences) -> UserSettings:
    user = request.state.user
    options = model_options_for(request)
    if user.role != 'admin':
        try:
            personal = request.app.state.personal_models.get(user.id)
        except (OSError, ValueError) as error:
            log_event('personal_model_read_failed', level=WARNING, error=type(error).__name__)
            personal = None
        # 个人模型只返回公开字段，API Key 留在服务端。
        return UserSettings(model=personal.public_model() if personal else None,
                            preferences=preferences, model_ready=personal is not None, model_options=options)
    model, ready = request.app.state.model_configuration.admin_status()
    return UserSettings(model=model, preferences=preferences, model_ready=ready, model_options=options)


@router.get('/settings', response_model=UserSettings)
def get_settings(request: Request):
    try:
        return settings_for(request, request.app.state.preferences.get(request.state.user.id))
    except (OSError, ValueError, pymysql.MySQLError) as error:
        log_event('preferences_read_failed', level=WARNING, error=type(error).__name__)
        raise HTTPException(500, '读取设置失败，请稍后重试') from None


@router.post('/settings', response_model=UserSettings)
def save_settings(preferences: Preferences, request: Request):
    try:
        result = settings_for(request, preferences)
        request.app.state.preferences.update(request.state.user.id, preferences)
        return result
    except (OSError, ValueError, pymysql.MySQLError) as error:
        log_event('preferences_save_failed', level=WARNING, error=type(error).__name__)
        raise HTTPException(500, '无法确认偏好是否保存，请重试') from None


@router.get('/settings/memory')
def get_long_term_memory(request: Request) -> LongTermMemory:
    try:
        return read_memory(request.app.state.user_data_paths, request.state.user.id)
    except (OSError, ValueError) as error:
        log_event('memory_read_failed', level=WARNING, error=type(error).__name__)
        raise HTTPException(500, '读取长期记忆失败，请稍后重试') from None


@router.put('/settings/memory')
def save_long_term_memory(memory: LongTermMemory, request: Request) -> LongTermMemory:
    try:
        save_memory(request.app.state.user_data_paths, request.state.user.id, memory)
        return memory
    except (OSError, ValueError) as error:
        log_event('memory_save_failed', level=WARNING, error=type(error).__name__)
        raise HTTPException(500, '保存长期记忆失败，请重试') from None
