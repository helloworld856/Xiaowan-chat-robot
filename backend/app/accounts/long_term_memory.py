"""用户主动保存的跨会话记忆，独立于聊天记录和会话摘要。"""

from pydantic import BaseModel, ConfigDict, Field

from app.accounts.paths import UserDataPaths
from app.logger.account_logging import logger
from app.utils.files import protect_file, read_text, replace_json


class LongTermMemory(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    text: str = Field(max_length=500)


def read_memory(paths: UserDataPaths, user_id: int) -> LongTermMemory:
    with paths.lock(user_id):
        try:
            return LongTermMemory.model_validate_json(read_text(paths.file(user_id, 'memory.json')))
        except FileNotFoundError:
            return LongTermMemory(text='')


def save_memory(paths: UserDataPaths, user_id: int, memory: LongTermMemory) -> None:
    with paths.lock(user_id):
        paths.ensure_directory(user_id)
        path = paths.file(user_id, 'memory.json')
        protect_file(path)
        replace_json(path, memory.model_dump())


def memory_for_chat(paths: UserDataPaths, user_id: int) -> str:
    try:
        return read_memory(paths, user_id).text
    except (OSError, ValueError) as error:
        logger.warning('本轮跳过无法读取的长期记忆 error=%s', type(error).__name__)
        return ''
