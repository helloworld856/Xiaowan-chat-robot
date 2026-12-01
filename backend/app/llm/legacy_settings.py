"""One-time migration reader for legacy backend/settings.json."""

import json
from pathlib import Path
from threading import RLock

from pydantic import BaseModel, ConfigDict, Field

from app.accounts.preferences import Preferences
from app.config import paths
from app.llm.schemas import ModelSettings


class AppSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: ModelSettings | None = None
    preferences: Preferences = Field(default_factory=Preferences)


class SettingsStore:
    """Read old settings for the one-time account configuration migration."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = RLock()

    def get(self) -> AppSettings | None:
        with self.lock:
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
            except FileNotFoundError:
                return None
            # 兼容旧配置文件，仅忽略已移除的设置，保留模型与输入快捷键。
            if isinstance(data, dict) and isinstance(data.get('preferences'), dict):
                for key in ('reply_length', 'split_reply', 'playback_mode', 'reply_interval_ms'):
                    data['preferences'].pop(key, None)
            return AppSettings.model_validate(data)


settings_store = SettingsStore(paths.BACKEND_ROOT / 'settings.json')
