"""多会话列表、详情、重命名、单会话删除与全量清空接口。"""
import re

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, field_validator
from starlette.concurrency import run_in_threadpool

from app.chat.errors import ChatNotStarted
from app.chat.memory import (
    delete_conversation,
    get_conversation_detail,
    list_conversations,
    rename_conversation,
)
from app.database.schema import reset_chat_history
from app.logger.account_logging import logger


MAX_TITLE_CHARS = 100


class RenameConversationRequest(BaseModel):
    title: str

    @field_validator('title')
    @classmethod
    def _validate_title(cls, value: str) -> str:
        cleaned = re.sub(r'[\r\n\t]+', ' ', value).strip()
        if not cleaned or len(cleaned) > MAX_TITLE_CHARS:
            raise ValueError(f'会话标题需为 1–{MAX_TITLE_CHARS} 个字符')
        return cleaned


router = APIRouter()


@router.get('/conversations')
def get_conversations(request: Request):
    try:
        items = list_conversations(request.app.state.db.connection, request.state.user.id)
    except Exception as error:
        logger.error('conversations list failed: %s', type(error).__name__)
        raise HTTPException(500, '读取会话列表失败，请稍后重试') from None
    return {'conversations': items}


@router.get('/conversations/{conversation_id}')
def get_single_conversation(
    request: Request, conversation_id: int = Path(ge=1),
    before_turn: int | None = Query(default=None, ge=0, le=2_147_483_647),
):
    try:
        detail = get_conversation_detail(
            request.app.state.db.connection, request.state.user.id, conversation_id, before_turn=before_turn,
        )
    except Exception as error:
        logger.error('conversation read failed: %s', type(error).__name__)
        raise HTTPException(500, '读取会话内容失败，请稍后重试') from None
    if detail is None:
        raise HTTPException(404, '会话不存在或已删除')
    return detail


@router.patch('/conversations/{conversation_id}')
async def patch_conversation(
    req: RenameConversationRequest,
    request: Request,
    conversation_id: int = Path(ge=1),
):
    user_id = request.state.user.id
    try:
        updated = await run_in_threadpool(
            rename_conversation, request.app.state.db.connection, user_id, conversation_id, req.title,
        )
    except Exception as error:
        logger.error('conversation rename failed: %s', type(error).__name__)
        raise HTTPException(500, '重命名会话失败，请稍后重试') from None
    if updated is None:
        raise HTTPException(404, '会话不存在或已删除')
    request.app.state.chat.sync_conversation_title(user_id, conversation_id, updated['title'])
    return {'conversation': updated}


@router.delete('/conversations/{conversation_id}')
async def remove_conversation(request: Request, conversation_id: int = Path(ge=1)):
    user_id = request.state.user.id
    try:
        async with request.app.state.chat.maintenance(user_id):
            removed = await run_in_threadpool(
                delete_conversation, request.app.state.db.connection, user_id, conversation_id,
            )
    except ChatNotStarted as error:
        raise HTTPException(error.status_code, str(error)) from None
    except Exception as error:
        logger.error('conversation delete failed: %s', type(error).__name__)
        raise HTTPException(500, '删除会话失败，请稍后重试') from None
    if not removed:
        raise HTTPException(404, '会话不存在或已删除')
    return {'ok': True}


@router.delete('/conversations')
async def clear_all_conversations(request: Request):
    user_id = request.state.user.id
    try:
        async with request.app.state.chat.maintenance(user_id):
            await run_in_threadpool(reset_chat_history, request.app.state.db, user_id)
    except ChatNotStarted as error:
        raise HTTPException(error.status_code, str(error)) from None
    except Exception as error:
        logger.error('conversations clear failed: %s', type(error).__name__)
        raise HTTPException(500, '清空会话记录失败，请稍后重试') from None
    return {'ok': True}
