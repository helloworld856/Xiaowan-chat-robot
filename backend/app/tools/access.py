"""按账号保存工具白名单，聊天工作线程通过请求上下文获取当前账号。"""
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import BaseModel, ConfigDict

from app.accounts.paths import UserDataPaths
from app.logger.account_logging import logger
from app.utils.files import protect_file, read_text, replace_json


class ToolSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: list[str]


def read_enabled(paths: UserDataPaths, user_id: int) -> frozenset[str] | None:
    """未保存过的账号默认全部开启，显式保存的空名单表示全部停用。"""
    with paths.lock(user_id):
        try:
            data = read_text(paths.file(user_id, 'tools.json'))
        except FileNotFoundError:
            return None
        return frozenset(ToolSelection.model_validate_json(data).enabled)


def save_enabled(paths: UserDataPaths, user_id: int, selection: ToolSelection) -> None:
    with paths.lock(user_id):
        paths.ensure_directory(user_id)
        path = paths.file(user_id, 'tools.json')
        protect_file(path)
        replace_json(path, selection.model_dump())


_ACCOUNT: ContextVar[tuple[UserDataPaths, int] | None] = ContextVar('tool_account', default=None)


@contextmanager
def bind_tool_account(paths: UserDataPaths | None, user_id: int):
    token = _ACCOUNT.set((paths, user_id) if paths is not None else None)
    try:
        yield
    finally:
        _ACCOUNT.reset(token)


def current_enabled() -> frozenset[str] | None:
    account = _ACCOUNT.get()
    if account is None:
        return None
    try:
        return read_enabled(*account)
    except (OSError, ValueError) as error:
        logger.warning('无法读取工具设置，暂停调用所有工具 error=%s', type(error).__name__)
        return frozenset()


def require_enabled(name: str) -> None:
    # 模型生成期间可能刚刚撤销权限，执行前重新检查。工具之间的委托同样受限。
    enabled = current_enabled()
    if enabled is not None and name not in enabled:
        raise PermissionError(f'工具已停用，无法调用 {name}')
