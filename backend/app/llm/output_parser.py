"""模型可见文本提取、流式推理解析过滤与 UTF-8 安全清洗。"""
import re


def replace_invalid_unicode(text: str) -> str:
    # 容错解码会保留缺少配对的代理码点，无法直接写入 UTF-8。
    if re.search(r'[\ud800-\udfff]', text):
        return text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
    return text


def raw_content_text(content: object) -> str:
    if isinstance(content, str):
        return replace_invalid_unicode(content)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
                parts.append(block['text'])
        return replace_invalid_unicode(''.join(parts))
    return ''


def model_text(content: object) -> str:
    text = raw_content_text(content)
    if not text:
        return ''
    # 只保留可见正文，起始处未闭合的推理块也会去除。
    visible = re.sub(r'^\s*(?:<think>.*?(?:</think>|$)\s*)+', '', text, flags=re.IGNORECASE | re.DOTALL)
    return replace_invalid_unicode(visible.strip())


class VisibleStreamFilter:
    """过滤流式输出起始处的 <think>...</think> 推理块，正常正文零缓冲直通。"""

    def __init__(self):
        self._passthrough = False
        self._in_think = False
        self._had_think = False
        self._buffer = ''

    def push(self, content: object) -> str:
        piece = raw_content_text(content)
        if not piece:
            return ''
        if self._passthrough:
            return piece

        self._buffer += piece
        while True:
            if self._in_think:
                lower = self._buffer.lower()
                end = lower.find('</think>')
                if end == -1:
                    if len(self._buffer) > 7:
                        self._buffer = self._buffer[-7:]
                    return ''
                self._buffer = self._buffer[end + 8:]
                self._in_think = False
                continue

            stripped = self._buffer.lstrip()
            if not stripped:
                return ''
            lower = stripped.lower()
            if lower.startswith('<think>'):
                self._buffer = stripped[7:]
                self._in_think = True
                self._had_think = True
                continue
            if '<think>'.startswith(lower):
                return ''

            self._passthrough = True
            out = stripped if self._had_think else self._buffer
            self._buffer = ''
            return out

    def finish(self) -> str:
        if self._passthrough or self._in_think or not self._buffer:
            self._buffer = ''
            return ''
        stripped = self._buffer.lstrip() if self._had_think else self._buffer
        self._buffer = ''
        self._passthrough = True
        return stripped
