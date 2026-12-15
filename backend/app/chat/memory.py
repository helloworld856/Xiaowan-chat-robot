"""多会话存储、单会话上下文缓存与早期历史滚动摘要压缩。"""
import json
import re
from logging import WARNING

from app.chat.errors import ChatNotStarted
from app.chat.emotions import EMOTIONS
from app.llm.output_parser import model_text, replace_invalid_unicode
from app.logger.account_logging import log_event, logger
from app.persona.loader import TEXT_COMPRESS_PERSONA, persona


MAX_CONVERSATIONS_LIST = 200
TURN_PAGE_SIZE = 50
HISTORY_CACHE_LIMIT = 256
HISTORY_COMPRESSION_BATCH_SIZE = 32
MAX_AUTO_TITLE_CHARS = 36

_QUOTE_HEADER_RE = re.compile(r'^【引用 [^：\r\n]{1,40}：[\s\S]+?】\r?\n')


def derive_conversation_title(user_input: str) -> str:
    body = _QUOTE_HEADER_RE.sub('', user_input or '', count=1)
    compact = re.sub(r'\s+', ' ', replace_invalid_unicode(body)).strip()
    if not compact:
        return '新对话'
    if len(compact) > MAX_AUTO_TITLE_CHARS:
        return compact[:MAX_AUTO_TITLE_CHARS].rstrip() + '…'
    return compact


def _row_to_conversation(row) -> dict:
    return {
        'id': int(row[0]),
        'title': row[1],
        'created_at': int(row[2]),
        'updated_at': int(row[3]),
    }


def _decode_parts(raw_parts: str, fallback_answer: str) -> list[dict]:
    try:
        parsed = json.loads(raw_parts) if raw_parts else None
    except ValueError:
        parsed = None
    if isinstance(parsed, list):
        return parsed
    return [{'type': 'text', 'text': fallback_answer}] if fallback_answer else []


def _row_to_turn(row) -> dict:
    answer = row[2] or ''
    return {
        'turn_index': int(row[0]),
        'user': row[1] or '',
        'answer': answer,
        'parts': _decode_parts(row[3], answer),
        'created_at': int(row[4]),
        **({'emotion': row[5]} if row[5] in EMOTIONS else {}),
    }


def _format_tool_part_for_summary(part: dict) -> str:
    name = part.get('name') or 'unknown'
    status = part.get('status') or 'unknown'
    raw_output = part.get('output')
    if status == 'ok' and isinstance(raw_output, str) and '"_xiaowan_music"' in raw_output:
        try:
            parsed = json.loads(raw_output)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get('_xiaowan_music') is True:
            msg = str(parsed.get('message') or '').split('（前端', 1)[0].strip()
            if msg:
                return f'[调用工具 {name} -> {msg}]'
    return f'[调用工具 {name} -> {status}]'


def format_history_dialogue(rows: list[dict], *, bot_name: str = '小晚') -> str:
    """将历史轮次渲染为可读对话文本，供摘要压缩模型输入。"""
    if not rows:
        return '无'
    blocks = []
    for row in rows:
        lines = [f"用户：{row['user']}"]
        tool_summaries = [
            _format_tool_part_for_summary(part)
            for part in row.get('parts', ())
            if isinstance(part, dict) and part.get('type') == 'tool'
        ]
        if tool_summaries:
            lines.append(f"{bot_name}（工具步骤）：{' '.join(tool_summaries)}")
        if row.get('answer'):
            lines.append(f"{bot_name}：{row['answer']}")
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)


def list_conversations(connection, user_id: int, limit: int = MAX_CONVERSATIONS_LIST) -> list[dict]:
    with connection() as db, db.cursor() as cursor:
        cursor.execute(
            'SELECT id, title, created_at, updated_at FROM conversations '
            'WHERE user_id = %s ORDER BY updated_at DESC, id DESC LIMIT %s',
            (user_id, limit),
        )
        return [_row_to_conversation(row) for row in cursor.fetchall()]


def get_conversation_detail(
    connection, user_id: int, conversation_id: int, *, before_turn: int | None = None,
) -> dict | None:
    with connection() as db, db.cursor() as cursor:
        cursor.execute(
            'SELECT id, title, created_at, updated_at FROM conversations WHERE id = %s AND user_id = %s',
            (conversation_id, user_id),
        )
        conv_row = cursor.fetchone()
        if conv_row is None:
            return None
        query = (
            'SELECT turn_index, user, answer, parts, created_at, emotion FROM conversation_turns '
            'WHERE conversation_id = %s AND user_id = %s '
        )
        params = [conversation_id, user_id]
        if before_turn is not None:
            query += 'AND turn_index < %s '
            params.append(before_turn)
        # 倒序多取一条判断是否还有更早的消息，避免翻页时新增消息造成重复。
        cursor.execute(query + 'ORDER BY turn_index DESC LIMIT %s', (*params, TURN_PAGE_SIZE + 1))
        rows = cursor.fetchall()
    return {
        'conversation': _row_to_conversation(conv_row),
        'turns': [_row_to_turn(row) for row in reversed(rows[:TURN_PAGE_SIZE])],
        'has_more': len(rows) > TURN_PAGE_SIZE,
    }


def rename_conversation(connection, user_id: int, conversation_id: int, title: str) -> dict | None:
    cleaned = replace_invalid_unicode(title).strip()
    with connection() as db:
        with db.cursor() as cursor:
            cursor.execute(
                'SELECT id, title, created_at, updated_at FROM conversations WHERE id = %s AND user_id = %s',
                (conversation_id, user_id),
            )
            existing = cursor.fetchone()
            if existing is None:
                return None
            cursor.execute(
                'UPDATE conversations SET title = %s WHERE id = %s AND user_id = %s',
                (cleaned, conversation_id, user_id),
            )
        db.commit()
    return {
        'id': int(existing[0]),
        'title': cleaned,
        'created_at': int(existing[2]),
        'updated_at': int(existing[3]),
    }


def delete_conversation(connection, user_id: int, conversation_id: int) -> bool:
    with connection() as db:
        with db.cursor() as cursor:
            cursor.execute(
                'DELETE FROM conversation_turns WHERE conversation_id = %s AND user_id = %s',
                (conversation_id, user_id),
            )
            removed = cursor.execute(
                'DELETE FROM conversations WHERE id = %s AND user_id = %s',
                (conversation_id, user_id),
            )
        db.commit()
    return bool(removed)


def _cached_turn(turn: dict) -> dict:
    return {
        'turn_index': int(turn['turn_index']),
        'user': turn['user'],
        'answer': turn['answer'],
        'parts': json.loads(json.dumps(turn.get('parts', []), ensure_ascii=False)),
        'created_at': int(turn['created_at']),
        **({'emotion': turn['emotion']} if turn.get('emotion') in EMOTIONS else {}),
    }


def create_conversation_with_turn(
    connection, user_id: int, title: str, turn: dict,
) -> tuple[bool, dict | None, 'ConversationMemory | None']:
    now_ms = int(turn['created_at'])
    cleaned_title = replace_invalid_unicode(title).strip() or '新对话'
    try:
        with connection() as db:
            with db.cursor() as cursor:
                cursor.execute(
                    'INSERT INTO conversations '
                    '(user_id, title, abstract, abstract_through_turn, created_at, updated_at) '
                    'VALUES (%s, %s, %s, %s, %s, %s)',
                    (user_id, cleaned_title, '', -1, now_ms, now_ms),
                )
                conversation_id = int(cursor.lastrowid)
                cursor.execute(
                    'INSERT INTO conversation_turns '
                    '(conversation_id, user_id, turn_index, user, answer, parts, created_at, emotion) '
                    'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
                    (
                        conversation_id,
                        user_id,
                        0,
                        turn['user'],
                        turn['answer'],
                        json.dumps(turn.get('parts', []), ensure_ascii=False),
                        now_ms,
                        turn.get('emotion'),
                    ),
                )
            db.commit()
    except Exception as error:
        logger.warning('conversation create failed: %s', type(error).__name__)
        return False, None, None

    conversation = {
        'id': conversation_id,
        'title': cleaned_title,
        'created_at': now_ms,
        'updated_at': now_ms,
    }
    first_turn = {**_cached_turn(turn), 'turn_index': 0}
    memory = ConversationMemory._from_created(user_id, conversation, first_turn, connection)
    return True, conversation, memory


class ConversationNotFound(LookupError):
    pass


class ConversationMemory:
    """缓存单个会话的未压缩轮次与早期摘要，保证多账号与多会话严格隔离。"""

    def __init__(self, user_id: int, conversation_id: int, connection, *, _preload: bool = True):
        self.user_id = user_id
        self.conversation_id = conversation_id
        self._connection = connection
        self.title = ''
        self.created_at = 0
        self.updated_at = 0
        self.abstract_cache = ''
        self.abstract_through_turn = -1
        self.history_cache: list[dict] = []
        self.token_counts: dict[int, int] = {}
        self.abstract_tokens: int | None = None
        self.has_older_history = False
        self._stale = True
        if _preload:
            self.refresh_if_needed()

    @classmethod
    def _from_created(cls, user_id: int, conversation: dict, first_turn: dict, connection) -> 'ConversationMemory':
        instance = cls(user_id, conversation['id'], connection, _preload=False)
        instance.title = conversation['title']
        instance.created_at = conversation['created_at']
        instance.updated_at = conversation['updated_at']
        instance.abstract_cache = ''
        instance.abstract_through_turn = -1
        instance.history_cache = [first_turn]
        instance.has_older_history = False
        instance._stale = False
        return instance

    def mark_stale(self) -> None:
        self._stale = True

    def conversation_dict(self) -> dict:
        return {
            'id': self.conversation_id,
            'title': self.title,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }

    def _read_recent_uncompressed(self, cursor, through_turn: int):
        cursor.execute(
            'SELECT turn_index, user, answer, parts, created_at, emotion FROM conversation_turns '
            'WHERE conversation_id = %s AND user_id = %s AND turn_index > %s '
            'ORDER BY turn_index DESC LIMIT %s',
            (self.conversation_id, self.user_id, through_turn, HISTORY_CACHE_LIMIT + 1),
        )
        newest_first = [_row_to_turn(row) for row in cursor.fetchall()]
        has_older = len(newest_first) > HISTORY_CACHE_LIMIT
        return list(reversed(newest_first[:HISTORY_CACHE_LIMIT])), has_older

    def refresh_if_needed(self) -> None:
        if not self._stale:
            return
        with self._connection() as db, db.cursor() as cursor:
            cursor.execute(
                'SELECT title, abstract, abstract_through_turn, created_at, updated_at '
                'FROM conversations WHERE id = %s AND user_id = %s',
                (self.conversation_id, self.user_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise ConversationNotFound(f'conversation {self.conversation_id} not found')
            through_turn = int(row[2])
            history, has_older = self._read_recent_uncompressed(cursor, through_turn)
        self.title = row[0]
        self.abstract_cache = row[1] or ''
        self.abstract_through_turn = through_turn
        self.created_at = int(row[3])
        self.updated_at = int(row[4])
        self.history_cache = history
        self.token_counts.clear()
        self.abstract_tokens = None
        self.has_older_history = has_older
        self._stale = False

    def _commit(self, db) -> None:
        try:
            db.commit()
        except Exception:
            # 提交确认丢失时数据库可能已提交成功，下次读取强制刷新缓存。
            self._stale = True
            raise

    @property
    def next_turn_index(self) -> int:
        if self.history_cache:
            return self.history_cache[-1]['turn_index'] + 1
        return self.abstract_through_turn + 1

    def record_turn(self, turn: dict) -> tuple[bool, dict | None]:
        now_ms = int(turn['created_at'])
        turn_index = int(turn['turn_index'])
        try:
            with self._connection() as db:
                with db.cursor() as cursor:
                    updated = cursor.execute(
                        'UPDATE conversations SET updated_at = %s WHERE id = %s AND user_id = %s',
                        (now_ms, self.conversation_id, self.user_id),
                    )
                    if updated != 1:
                        self._stale = True
                        return False, None
                    cursor.execute(
                        'INSERT INTO conversation_turns '
                        '(conversation_id, user_id, turn_index, user, answer, parts, created_at, emotion) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
                        (
                            self.conversation_id,
                            self.user_id,
                            turn_index,
                            turn['user'],
                            turn['answer'],
                            json.dumps(turn.get('parts', []), ensure_ascii=False),
                            now_ms,
                            turn.get('emotion'),
                        ),
                    )
                self._commit(db)
        except Exception as error:
            self._stale = True
            logger.warning('history write failed: %s', type(error).__name__)
            return False, None

        self.updated_at = now_ms
        self.history_cache.append(_cached_turn(turn))
        if len(self.history_cache) > HISTORY_CACHE_LIMIT:
            dropped = self.history_cache.pop(0)
            self.token_counts.pop(dropped['turn_index'], None)
            self.has_older_history = True
        return True, self.conversation_dict()

    @staticmethod
    def _invoke_summary_model(summary_model, prompt: str, *, meter=None) -> str:
        payload = [
            {'role': 'system', 'content': TEXT_COMPRESS_PERSONA},
            {'role': 'user', 'content': prompt},
        ]
        if meter is not None:
            meter.check_access()
        try:
            result = summary_model.invoke(payload)
        except TypeError:
            result = summary_model.invoke({'messages': payload})
        if meter is not None:
            meter.record(payload, result)
        if isinstance(result, dict) and 'messages' in result:
            messages = result.get('messages') or []
            return model_text(messages[-1].content) if messages else ''
        return model_text(getattr(result, 'content', result))

    def compress_history(self, summary_model, *, meter=None) -> None:
        # 从数据库读取最早的未压缩轮次，缓存窗口之外的早期轮次也会按序归入摘要。
        count = min(len(self.history_cache) // 2, HISTORY_COMPRESSION_BATCH_SIZE)
        if count == 0:
            return
        previous_through = self.abstract_through_turn
        try:
            with self._connection() as db, db.cursor() as cursor:
                cursor.execute(
                    'SELECT turn_index, user, answer, parts, created_at, emotion FROM conversation_turns '
                    'WHERE conversation_id = %s AND user_id = %s AND turn_index > %s '
                    'ORDER BY turn_index ASC LIMIT %s',
                    (self.conversation_id, self.user_id, previous_through, count),
                )
                older = [_row_to_turn(row) for row in cursor.fetchall()]
            if len(older) != count:
                self._stale = True
                log_event('history_compression', level=WARNING, outcome='skipped', reason='history_changed',
                          expected_rounds=count, available_rounds=len(older))
                return

            prompt = f"""【已有摘要】
{self.abstract_cache or '无'}

【这次归入摘要的对话，按时间顺序】
{format_history_dialogue(older, bot_name=persona.BOT_NAME)}

请合并已有摘要与这批对话，输出完整的更新摘要。若两部分都没有值得保留的信息，写「暂无需要延续的上下文信息。」"""
            summary = self._invoke_summary_model(summary_model, prompt, meter=meter)
            if not summary.strip():
                raise ValueError('模型返回的摘要为空')

            cutoff = older[-1]['turn_index']
            history = [row for row in self.history_cache if row['turn_index'] > cutoff]
            has_older_history = self.has_older_history
            with self._connection() as db:
                with db.cursor() as cursor:
                    updated = cursor.execute(
                        'UPDATE conversations SET abstract = %s, abstract_through_turn = %s '
                        'WHERE id = %s AND user_id = %s AND abstract_through_turn = %s',
                        (summary, cutoff, self.conversation_id, self.user_id, previous_through),
                    )
                    if updated != 1:
                        self._stale = True
                        raise ValueError('会话状态在压缩期间发生变化')
                    if has_older_history:
                        history, has_older_history = self._read_recent_uncompressed(cursor, cutoff)
                self._commit(db)
        except ChatNotStarted:
            raise
        except Exception as error:
            log_event('history_compression', level=WARNING, outcome='failed', error=type(error).__name__,
                      attempted_rounds=count)
            return

        self.abstract_cache = summary
        self.abstract_tokens = None
        self.abstract_through_turn = cutoff
        self.history_cache = history
        self.token_counts = {idx: count for idx, count in self.token_counts.items() if idx > cutoff}
        self.has_older_history = has_older_history
        log_event('history_compression', outcome='succeeded', rounds=count, through_round=cutoff)
