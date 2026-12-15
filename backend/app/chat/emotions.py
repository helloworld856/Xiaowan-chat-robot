"""当前会话的助手表情提示和流式正文前缀解析。"""
import re

from app.accounts.preferences import EmotionMode


EMOTIONS = {
    'calm': '平静', 'happy': '开心', 'shy': '害羞', 'angry': '生气',
    'hurt': '委屈', 'sleepy': '困倦', 'surprised': '惊讶', 'caring': '关心',
}
_CHOICES = '、'.join(f'{key}（{name}）' for key, name in EMOTIONS.items())
_PREFIX = '[emotion:'


def emotion_prompt(mode: EmotionMode, history: list[dict]) -> str:
    if mode == 'off':
        return ''
    style = ('正文保持原有语气与风格，表情只用于头像。' if mode == 'avatar' else
             '闲聊时让语气跟着心情走，开心时可以雀跃，害羞时可以嘴硬一句，关心时放轻语气。'
             '不必说出情绪名称。只在双方玩笑中轻微生气或委屈，不责怪对方。认真办事时以准确清晰为先。')
    previous = history[-1].get('emotion') if history else None
    continuity = ''
    if previous in EMOTIONS and previous != 'calm':
        if len(history) > 1 and history[-2].get('emotion') == previous:
            continuity = f'连续两轮为{EMOTIONS[previous]}，无新触发请回到平静。'
        else:
            continuity = f'上一轮为{EMOTIONS[previous]}，同一话题可自然延续，转移话题后回到平静。'
    return (
        '\n\n【本轮表情】历史回复中不显示表情标记，本轮仍要根据刚才聊的内容选择你自己的反应。'
        f'可选 {_CHOICES}。{continuity}{style}\n'
        '有正文时，第一行只写一个表情标记，第二行开始正常回复。'
        '例如被夸时可以写 [emotion:shy]，听到好消息用 [emotion:happy]，对方难过时用 [emotion:caring]。'
        '没有明显情绪时选 calm。工具调用本身不写标记，正文不解释标记。'
    )


class EmotionPrefix:
    """只解析每次模型输出开头的标记，正文开始后原样透传 Markdown。"""

    def __init__(self):
        self.emotion: str | None = None
        self._pending = ''
        self._done = False

    def push(self, text: str, *, final: bool = False) -> str:
        if self._done:
            return text
        self._pending += text
        start = self._pending.lstrip()
        prefix = start[:len(_PREFIX)].lower().replace('：', ':')
        if _PREFIX.startswith(prefix) and len(prefix) < len(_PREFIX):
            if not final and len(self._pending) < 64:
                return ''
        elif prefix == _PREFIX:
            # 未闭合时只去掉标记名，保留同一行的正文，也避免误吞后面的 Markdown 链接。
            tail = start[len(_PREFIX):]
            value, close, body = tail.partition(']')
            interrupted = '\n' in value or '[' in value
            if not close and not interrupted and not final and len(start) < 64:
                return ''
            if not close or interrupted:
                self._pending = re.sub(r'^[ \t]*[a-zA-Z0-9_-]+[ \t]*(?:\r?\n)?', '', tail)
            else:
                value = value.strip().lower()
                if not final and len(body) < 64 and not body.strip(' \t\r'):
                    return ''
                if value in EMOTIONS:
                    self.emotion = value
                self._pending = re.sub(r'^[ \t]*\r?\n', '', body)
        self._done = True
        result, self._pending = self._pending, ''
        return result
