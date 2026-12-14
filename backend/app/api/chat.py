"""Agent 流式对话接口与主动取消接口。"""
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.chat.errors import ChatNotStarted
from app.chat.progress import ChatCancelled
from app.logger.account_logging import logger
from app.tools.access import bind_tool_account
from app.tools.music_tool import MusicPlayerState, bind_music_player_state

TURN_ID_PATTERN = r'^[A-Za-z0-9_-]{1,64}$'


class ChatStreamRequest(BaseModel):
    user_input: str
    conversation_id: int | None = None
    turn_id: str | None = Field(default=None, pattern=TURN_ID_PATTERN)
    music_state: MusicPlayerState | None = None


class CancelChatRequest(BaseModel):
    turn_id: str | None = Field(default=None, pattern=TURN_ID_PATTERN)


router = APIRouter()


def _validate_user_input(request: Request, user_input: str) -> None:
    limit = request.app.state.system_config.chat.max_message_chars
    if len(user_input) > limit:
        raise ChatNotStarted(422, f'消息最多可输入 {limit} 个字符')
    if not user_input.strip():
        raise ChatNotStarted(422, '请输入消息内容')


def _raise_not_started(error: ChatNotStarted):
    raise HTTPException(
        error.status_code,
        detail={'code': 'CHAT_NOT_STARTED', 'message': str(error)},
    ) from None


def _encode_sse(event: str, payload: dict) -> str:
    return f'event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


@router.post('/chat/stream')
async def chat_stream(req: ChatStreamRequest, request: Request):
    try:
        _validate_user_input(request, req.user_input)
        # begin_stream 创建的任务会继承本次请求的上下文，并复制到模型工作线程。
        paths = getattr(request.app.state, 'user_data_paths', None)
        with bind_music_player_state(req.music_state), bind_tool_account(paths, request.state.user.id):
            events = await request.app.state.chat.begin_stream(
                request.state.user,
                req.user_input,
                conversation_id=req.conversation_id,
                turn_id=req.turn_id,
            )
    except ChatCancelled:
        raise HTTPException(499, detail={'code': 'CHAT_CANCELLED', 'message': '已停止本次回复'}) from None
    except ChatNotStarted as error:
        _raise_not_started(error)
    except Exception as error:
        logger.error('chat admission failed: %s', type(error).__name__)
        raise HTTPException(500, 'AI 处理失败，请稍后重试') from None

    async def stream():
        async for event, payload in events:
            yield _encode_sse(event, payload)

    return StreamingResponse(
        stream(),
        media_type='text/event-stream',
        headers={'X-Accel-Buffering': 'no'},
    )


@router.post('/chat/cancel')
async def cancel_chat(req: CancelChatRequest, request: Request):
    cancelled = request.app.state.chat.cancel(request.state.user.id, req.turn_id)
    return {'ok': True, 'cancelled': cancelled}
