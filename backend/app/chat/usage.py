"""在同一账号的串行聊天任务里按模型调用计量，包括摘要和工具后的续答。"""
import json

from app.chat.errors import ChatNotStarted
from app.llm.token_counter import count_tokens
from app.logger.account_logging import logger


def _text(message) -> str:
    if isinstance(message, dict):
        return str(message.get('content', ''))
    content = getattr(message, 'content', message if isinstance(message, str) else '')
    calls = getattr(message, 'tool_calls', None)
    return str(content) + (json.dumps(calls, ensure_ascii=False, default=str) if calls else '')


def token_counts(messages, result) -> tuple[int, int, bool]:
    if isinstance(result, dict) and result.get('messages'):
        result = result['messages'][-1]
    metadata = getattr(result, 'response_metadata', None) or {}
    usage = getattr(result, 'usage_metadata', None)
    if not usage and isinstance(metadata, dict):
        usage = metadata.get('token_usage') or metadata.get('usage')
    usage = usage if isinstance(usage, dict) else {}

    def read(*keys):
        for key in keys:
            value = usage.get(key)
            if type(value) is int and 0 <= value <= 2**31 - 1:
                return value
        return None

    inputs = read('input_tokens', 'prompt_tokens')
    outputs = read('output_tokens', 'completion_tokens')
    total = read('total_tokens')
    if inputs is not None and outputs is not None and inputs + outputs > 0:
        return inputs, outputs, False
    if total:
        if inputs is not None and inputs <= total:
            return inputs, total - inputs, False
        if outputs is not None and outputs <= total:
            return total - outputs, outputs, False
        outputs = min(total, count_tokens(_text(result)))
        return total - outputs, outputs, True
    return (inputs or sum(count_tokens(_text(message)) for message in messages),
            outputs or count_tokens(_text(result)), True)


class UsageMeter:
    def __init__(self, store, user_id: int):
        self.store = store
        self.user_id = user_id
        self._checked = False

    def select(self, model):
        self.provider = model.model_merchant
        self.model = model.model_name

    def check_access(self):
        # 排队后、发出 SSE 响应头前预检。每次入账后下一次调用重新检查。
        if self._checked:
            return
        enabled, limit, used = self.store.access(self.user_id)
        if not enabled:
            raise ChatNotStarted(403, '账号已停用，请联系管理员')
        if limit is not None and used >= limit:
            raise ChatNotStarted(429, '今日 Token 额度已用完，请于北京时间次日零点后重试或联系管理员')
        self._checked = True

    def record(self, messages, result):
        self._checked = False
        try:
            counts = token_counts(messages, result)
            self.store.record(self.user_id, self.provider, self.model, *counts)
        except Exception as error:
            logger.error('usage recording failed: %s', type(error).__name__)
            raise ChatNotStarted(503, '用量记录失败，请稍后重试') from None
