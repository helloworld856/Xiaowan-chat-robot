"""Store personal model credentials separately from administrator configuration."""

import asyncio
import json
from collections import OrderedDict
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.accounts.paths import UserDataPaths
from app.llm.catalog import (
    BaseURL,
    ModelAdapter,
    ModelCatalog,
    ModelEndpoint,
    ModelMerchant,
    default_model_catalog,
    migration_model_name,
)
from app.llm.public_endpoint import PublicEndpoint
from app.llm.schemas import (
    AgentMaxTokens,
    AgentTemperature,
    ApiKey,
    DEFAULT_AGENT_TEMPERATURE,
    ModelSelection,
    ModelSettings,
    agent_generation_kwargs,
)
from app.logger.account_logging import logger
from app.utils.files import backup_provider_migration, protect_file, read_text, replace_json


class PersonalModelAddressChange(ValueError):
    pass


class PersonalModel(ModelSelection):
    api_key: ApiKey | None = None
    base_url: BaseURL | None = None
    temperature: AgentTemperature | None = None
    max_tokens: AgentMaxTokens | None = None


class ActivePersonalModel(ModelSettings):
    api_key: ApiKey
    adapter: ModelAdapter
    public_only: bool = False

    def public_model(self) -> ModelSettings:
        return ModelSettings(
            model_merchant=self.model_merchant,
            model_name=self.model_name,
            base_url=self.base_url,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
        )

    def create_agents(self):
        from app.llm.factory import create_agents

        return create_agents(
            self.model_merchant,
            self.api_key.get_secret_value(),
            self.model_name,
            base_url=self.base_url,
            adapter=self.adapter,
            public_only=self.public_only,
            **agent_generation_kwargs(self.temperature, self.max_tokens),
        )


class _PersonalEntry(ModelEndpoint):
    api_key: ApiKey | None = None


class _ProviderEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    model_name: str = Field(min_length=1, max_length=200)
    base_url: BaseURL = Field(min_length=1)
    api_key: ApiKey | None = None
    temperature: AgentTemperature = DEFAULT_AGENT_TEMPERATURE
    max_tokens: AgentMaxTokens | None = None


class _PersonalSettings(BaseModel):
    active_provider: ModelMerchant | None = None
    providers: dict[ModelMerchant, _ProviderEntry] = Field(default_factory=dict)
    # 旧账号文件里的运维配置继续使用原协议，网页填写的地址使用公网传输。
    public_overrides: set[ModelMerchant] = Field(default_factory=set)


class _GroupedSettings(BaseModel):
    active: ModelSelection | None = None
    models: dict[ModelMerchant, dict[str, _PersonalEntry]] = Field(default_factory=dict)


class _LegacySettings(BaseModel):
    model: PersonalModel | None
    base_url: str | None = None


@dataclass
class _CachedAgents:
    model: ActivePersonalModel
    agents: tuple
    last_used: float = 0
    users: int = 0


def _close_agents(agents: tuple) -> None:
    """关闭工厂传给 OpenAI 模型的独立 HTTP 客户端，包括绑定工具前的底层模型。"""
    async_clients = []
    for agent in agents:
        model = getattr(agent, 'bound', agent)
        client = getattr(model, 'http_client', None)
        if isinstance(client, httpx.Client):
            try:
                client.close()
            except Exception as error:
                logger.warning('personal model client close failed: %s', type(error).__name__)
        client = getattr(model, 'http_async_client', None)
        if isinstance(client, httpx.AsyncClient):
            async_clients.append(client)

    async def close_async():
        for client in async_clients:
            try:
                await client.aclose()
            except Exception as error:
                logger.warning('personal model async client close failed: %s', type(error).__name__)

    if async_clients:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(close_async())
        else:
            loop.create_task(close_async())


class PersonalModelStore:
    def __init__(self, root: Path | UserDataPaths, catalog: ModelCatalog | None = None, *,
                 max_cached_agents: int = 32, idle_timeout: float = 1800):
        if max_cached_agents < 1 or not idle_timeout > 0:
            raise ValueError('invalid model cache limits')
        self.paths = root if isinstance(root, UserDataPaths) else UserDataPaths(root)
        self.catalog = catalog or default_model_catalog()
        self._agents: OrderedDict[int, _CachedAgents] = OrderedDict()
        self._agents_lock = Lock()
        self._max_cached_agents = max_cached_agents
        self._idle_timeout = idle_timeout

    # 账号锁保护文件与初始化，短时全局锁只维护缓存。退出锁后再回收网络资源。
    def _drop(self, user_id: int, cleanup: ExitStack) -> None:
        entry = self._agents.pop(user_id, None)
        if entry is not None and not entry.users:
            cleanup.callback(_close_agents, entry.agents)

    def _prune(self, cleanup: ExitStack, *, reserve: int = 0) -> None:
        cutoff = monotonic() - self._idle_timeout
        for user_id, entry in list(self._agents.items()):
            if entry.users:
                continue
            if len(self._agents) + reserve <= self._max_cached_agents and entry.last_used > cutoff:
                break
            self._drop(user_id, cleanup)

    def _use(self, user_id: int, entry: _CachedAgents, scope: ExitStack | None):
        entry.last_used = monotonic()
        self._agents.move_to_end(user_id)
        if scope is not None:
            entry.users += 1
            scope.callback(self._release, user_id, entry)
        return entry.agents

    def _release(self, user_id: int, entry: _CachedAgents) -> None:
        with ExitStack() as cleanup, self._agents_lock:
            entry.users -= 1
            if self._agents.get(user_id) is entry:
                self._use(user_id, entry, None)
            elif not entry.users:
                # 处理中账号切换或删除了模型，最后一个使用者负责关闭旧快照。
                cleanup.callback(_close_agents, entry.agents)
            self._prune(cleanup)

    def _publish(self, user_id: int, model: ActivePersonalModel, agents: tuple,
                 cleanup: ExitStack, scope: ExitStack | None = None):
        with self._agents_lock:
            self._drop(user_id, cleanup)
            self._prune(cleanup, reserve=1)
            entry = self._agents[user_id] = _CachedAgents(model, agents)
            return self._use(user_id, entry, scope)

    def forget(self, user_id: int) -> None:
        with ExitStack() as cleanup, self.paths.lock(user_id), self._agents_lock:
            self._drop(user_id, cleanup)

    def close(self) -> None:
        with ExitStack() as cleanup, self._agents_lock:
            for user_id in list(self._agents):
                self._drop(user_id, cleanup)

    def path_for(self, user_id: int) -> Path:
        return self.paths.file(user_id, 'model.json')

    @staticmethod
    def _write(path: Path, settings: _PersonalSettings):
        try:
            previous = read_text(path)
        except FileNotFoundError:
            pass
        else:
            grouped = json.loads(previous).get('models', {})
            if any(len(entries) > 1 for entries in grouped.values()):
                backup_provider_migration(path, previous)
        data = settings.model_dump(mode='json')
        if not settings.public_overrides:
            data.pop('public_overrides')
        for merchant, entry in settings.providers.items():
            provider_data = data['providers'][merchant]
            if entry.api_key is not None:
                provider_data['api_key'] = entry.api_key.get_secret_value()
            if entry.temperature == DEFAULT_AGENT_TEMPERATURE:
                provider_data.pop('temperature', None)
            if entry.max_tokens is None:
                provider_data.pop('max_tokens', None)
        replace_json(path, data)

    def _defaults(self) -> _PersonalSettings:
        return _PersonalSettings(providers={
            merchant: _ProviderEntry(model_name=provider.default_model, base_url=provider.base_url)
            for merchant, provider in self.catalog.providers.items()
        })

    def _decode(self, path: Path) -> tuple[_PersonalSettings, bool]:
        data = json.loads(read_text(path))
        if isinstance(data, dict) and 'providers' in data:
            return _PersonalSettings.model_validate(data), False
        state = self._defaults()
        if isinstance(data, dict) and 'models' in data:
            grouped = _GroupedSettings.model_validate(data)
            state.active_provider = grouped.active.model_merchant if grouped.active else None
            for merchant, entries in grouped.models.items():
                if entries:
                    active = grouped.active.model_name if merchant == state.active_provider else None
                    provider = self.catalog.providers.get(merchant)
                    name = migration_model_name({name: entry.api_key is not None for name, entry in entries.items()},
                                                active, provider.default_model if provider else None)
                    state.providers[merchant] = _ProviderEntry(model_name=name, base_url=entries[name].base_url,
                                                               api_key=entries[name].api_key)
            return state, True

        legacy = _LegacySettings.model_validate(data)
        if legacy.model is not None:
            model = legacy.model
            endpoint = self.catalog.endpoint(model.model_merchant)
            state.active_provider = model.model_merchant
            state.providers[model.model_merchant] = _ProviderEntry(
                model_name=model.model_name, base_url=legacy.base_url or endpoint.base_url,
                api_key=model.api_key,
            )
        return state, True

    def _resolve(self, model: PersonalModel, settings: _PersonalSettings) -> ActivePersonalModel | None:
        merchant, name = model.model_merchant, model.model_name
        saved = settings.providers.get(merchant)
        key = model.api_key if model.api_key is not None else (saved.api_key if saved else None)
        if key is None:
            return None
        endpoint = self.catalog.endpoint(merchant)
        if model.base_url is None:
            base_url = saved.base_url if saved else endpoint.base_url
            public_only = merchant in settings.public_overrides
        else:
            base_url = model.base_url or endpoint.base_url
            public_only = base_url != endpoint.base_url
        if model.api_key is None and saved is not None and base_url != saved.base_url:
            raise PersonalModelAddressChange('更换接口地址时，请重新填写此地址的 API Key')
        if public_only:
            PublicEndpoint(base_url)
        if 'temperature' in model.model_fields_set and model.temperature is not None:
            temperature = model.temperature
        else:
            temperature = saved.temperature if saved else DEFAULT_AGENT_TEMPERATURE
        if 'max_tokens' in model.model_fields_set:
            max_tokens = model.max_tokens
        else:
            max_tokens = saved.max_tokens if saved else None
        return ActivePersonalModel(
            model_merchant=merchant,
            model_name=name,
            api_key=key,
            base_url=base_url,
            temperature=temperature,
            max_tokens=max_tokens,
            adapter='openai' if public_only else endpoint.adapter,
            public_only=public_only,
        )

    def _active(self, settings: _PersonalSettings) -> ActivePersonalModel | None:
        merchant = settings.active_provider
        if merchant is None or merchant not in settings.providers:
            return None
        return self._resolve(PersonalModel(model_merchant=merchant, model_name=settings.providers[merchant].model_name),
                             settings)

    def ensure(self, user_id: int):
        path = self.path_for(user_id)
        with self.paths.lock(user_id):
            self.paths.ensure_directory(user_id)
            if not protect_file(path):
                self._write(path, self._defaults())

    def _read(self, user_id: int, *, persist: bool) -> _PersonalSettings:
        path = self.path_for(user_id)
        try:
            settings, migrated = self._decode(path)
        except FileNotFoundError:
            settings, migrated = self._defaults(), True
        if migrated and persist:
            self.paths.ensure_directory(user_id)
            self._write(path, settings)
        return settings

    def get(self, user_id: int) -> ActivePersonalModel | None:
        with self.paths.lock(user_id):
            return self._active(self._read(user_id, persist=True))

    def selection(self, user_id: int, model: PersonalModel) -> ActivePersonalModel | None:
        with self.paths.lock(user_id):
            return self._resolve(model, self._read(user_id, persist=False))

    def saved_choices(self, user_id: int) -> dict[ModelMerchant, tuple[str, str, bool]]:
        with self.paths.lock(user_id):
            return {merchant: (entry.model_name, entry.base_url, entry.api_key is not None)
                    for merchant, entry in self._read(user_id, persist=False).providers.items()}

    def saved_provider_details(self, user_id: int) -> dict[ModelMerchant, tuple[str, str, bool, float, int | None]]:
        with self.paths.lock(user_id):
            return {
                merchant: (
                    entry.model_name,
                    entry.base_url,
                    entry.api_key is not None,
                    entry.temperature,
                    entry.max_tokens,
                )
                for merchant, entry in self._read(user_id, persist=False).providers.items()
            }

    def update(self, user_id: int, model: PersonalModel, agents, *, checked: ActivePersonalModel | None = None) -> bool:
        with ExitStack() as cleanup, self.paths.lock(user_id):
            settings = self._read(user_id, persist=False)
            resolved = self._resolve(model, settings)
            if resolved is None or (checked is not None and resolved != checked):
                return False
            merchant, name = resolved.model_merchant, resolved.model_name
            settings.active_provider = merchant
            if resolved.public_only:
                settings.public_overrides.add(merchant)
            else:
                settings.public_overrides.discard(merchant)
            settings.providers[merchant] = _ProviderEntry(
                model_name=name,
                base_url=resolved.base_url,
                api_key=resolved.api_key,
                temperature=resolved.temperature,
                max_tokens=resolved.max_tokens,
            )
            self.paths.ensure_directory(user_id)
            self._write(self.path_for(user_id), settings)
            # 文件写入成功后再替换本账号的代理缓存。
            self._publish(user_id, resolved, agents, cleanup)
            return True

    def agents_for(self, user_id: int, *, scope: ExitStack | None = None, on_select=None):
        """调用方传入本轮的 ExitStack，保证模型切换或淘汰不会中断在途调用。"""
        with ExitStack() as cleanup, self.paths.lock(user_id):
            try:
                model = self._active(self._read(user_id, persist=True))
                if model is not None and on_select is not None:
                    on_select(model.public_model())
            except (OSError, ValueError):
                with self._agents_lock:
                    self._drop(user_id, cleanup)
                raise
            with self._agents_lock:
                self._prune(cleanup)
                cached = self._agents.get(user_id)
                if cached is not None and cached.model == model:
                    return self._use(user_id, cached, scope)
                self._drop(user_id, cleanup)
                if model is None:
                    return None
            agents = model.create_agents()
            return self._publish(user_id, model, agents, cleanup, scope)
