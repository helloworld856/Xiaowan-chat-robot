"""工具管理中心。只读写登录账号的工具设置。"""
from fastapi import APIRouter, HTTPException, Request

from app.logger.account_logging import logger
from app.tools.access import ToolSelection, read_enabled, save_enabled
from app.tools.registry import CONFIGURABLE_TOOLS


router = APIRouter()


def _catalog(enabled: frozenset[str] | None) -> dict:
    return {'tools': [
        {'name': tool.name, 'title': tool.metadata['title'], 'description': tool.metadata['summary'],
         'enabled': enabled is None or tool.name in enabled}
        for tool in CONFIGURABLE_TOOLS
    ]}


@router.get('/tools')
def get_tools(request: Request):
    try:
        return _catalog(read_enabled(request.app.state.user_data_paths, request.state.user.id))
    except ValueError:
        return {**_catalog(frozenset()), 'warning': '工具设置格式异常，已暂停所有可选工具。请重新选择并保存。'}
    except OSError as error:
        logger.warning('读取工具设置失败 error=%s', type(error).__name__)
        raise HTTPException(500, '读取工具设置失败，请稍后重试') from None


@router.put('/tools')
def set_tools(selection: ToolSelection, request: Request):
    enabled = frozenset(selection.enabled)
    if len(enabled) != len(selection.enabled) or not enabled.issubset(tool.name for tool in CONFIGURABLE_TOOLS):
        raise HTTPException(422, '工具列表包含未知或重复的名称，请重新打开工具管理中心')
    try:
        save_enabled(request.app.state.user_data_paths, request.state.user.id, selection)
        return _catalog(enabled)
    except (OSError, ValueError) as error:
        logger.warning('保存工具设置失败 error=%s', type(error).__name__)
        raise HTTPException(500, '保存工具设置失败，请重试') from None
