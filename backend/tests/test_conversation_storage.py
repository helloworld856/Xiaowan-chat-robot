import importlib.util
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from _imports import BACKEND_ROOT as ROOT
from app.chat.memory import (
    ConversationMemory,
    ConversationNotFound,
    create_conversation_with_turn,
    delete_conversation,
    derive_conversation_title,
    get_conversation_detail,
    list_conversations,
    rename_conversation,
)


class TestCursor:
    def __init__(self, cursor, pool):
        self.cursor = cursor
        self.pool = pool

    @property
    def lastrowid(self):
        return self.cursor.lastrowid

    def execute(self, statement, params=()):
        if statement.startswith('DELETE') and self.pool.fail_delete:
            raise OSError('simulated delete failure')
        if statement.startswith('INSERT INTO conversation_turns') and self.pool.fail_insert:
            raise OSError('simulated insert failure')
        if statement.startswith('UPDATE conversations SET abstract') and self.pool.fail_summary_update:
            raise OSError('simulated summary update failure')
        return self.cursor.execute(statement.replace('%s', '?'), params).rowcount

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()


class SQLitePool:
    """用隔离的 SQLite 库验证多会话 SQL 过滤、事务原子性与故障恢复。"""

    def __init__(self, path):
        self.path = path
        self.in_use = 0
        self.fail_delete = False
        self.fail_insert = False
        self.fail_summary_update = False
        self.lose_commit_ack = False
        with closing(sqlite3.connect(path)) as db:
            db.executescript('''
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    abstract TEXT NOT NULL,
                    abstract_through_turn INTEGER NOT NULL DEFAULT -1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE conversation_turns (
                    conversation_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    turn_index INTEGER NOT NULL,
                    user TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    parts TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    emotion TEXT,
                    PRIMARY KEY (conversation_id, turn_index)
                );
            ''')

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.in_use += 1

            @contextmanager
            def cursor():
                with closing(db.cursor()) as value:
                    yield TestCursor(value, self)

            def commit():
                db.commit()
                if self.lose_commit_ack:
                    self.lose_commit_ack = False
                    raise OSError('simulated loss of commit acknowledgement')

            try:
                yield SimpleNamespace(cursor=cursor, commit=commit)
            finally:
                db.rollback()
                self.in_use -= 1


def make_turn(turn_index: int, user_text: str, answer_text: str = '助手答复', created_at: int = 1764150000000) -> dict:
    return {
        'turn_index': turn_index,
        'user': user_text,
        'answer': answer_text,
        'parts': [{'type': 'text', 'text': answer_text}],
        'created_at': created_at + turn_index * 1000,
    }


class ConversationStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pool = SQLitePool(Path(folder.name) / 'conversations.sqlite')

    def test_derive_conversation_title_strips_quote_header_and_truncates(self):
        quoted = '【引用 小晚：杭州今天晴 18°C】\n请帮我写一份三天两夜的杭州西湖与良渚出行清单，越详细越好，涵盖交通接驳、住宿与餐饮建议'
        title = derive_conversation_title(quoted)
        self.assertFalse(title.startswith('【引用'))
        self.assertTrue(title.endswith('…'))
        self.assertLessEqual(len(title), 37)
        self.assertEqual(derive_conversation_title('   \n\t '), '新对话')

    def test_multi_conversation_crud_and_cross_account_isolation(self):
        saved_a1, conv_a1, mem_a1 = create_conversation_with_turn(
            self.pool.connection, 1, '第一个任务', make_turn(0, 'A1 首问', created_at=1000),
        )
        saved_a2, conv_a2, _ = create_conversation_with_turn(
            self.pool.connection, 1, '第二个任务', make_turn(0, 'A2 首问', created_at=2000),
        )
        saved_b1, conv_b1, _ = create_conversation_with_turn(
            self.pool.connection, 2, 'B 的任务', make_turn(0, 'B1 首问', created_at=3000),
        )
        self.assertTrue(saved_a1 and saved_a2 and saved_b1)

        # 按 updated_at 降序排列；A1 新增第二轮后升至列表首位。
        self.assertEqual([c['id'] for c in list_conversations(self.pool.connection, 1)], [conv_a2['id'], conv_a1['id']])
        ok, updated_a1 = mem_a1.record_turn(make_turn(1, 'A1 追问', created_at=5000))
        self.assertTrue(ok)
        self.assertEqual(updated_a1['updated_at'], 6000)
        self.assertEqual([c['id'] for c in list_conversations(self.pool.connection, 1)], [conv_a1['id'], conv_a2['id']])

        # 跨账号严格隔离：账号 2 无法读取、重命名、加载或删除账号 1 的会话。
        self.assertIsNone(get_conversation_detail(self.pool.connection, 2, conv_a1['id']))
        self.assertIsNone(rename_conversation(self.pool.connection, 2, conv_a1['id'], '越权改名'))
        self.assertFalse(delete_conversation(self.pool.connection, 2, conv_a1['id']))
        with self.assertRaises(ConversationNotFound):
            ConversationMemory(2, conv_a1['id'], self.pool.connection)

        renamed = rename_conversation(self.pool.connection, 1, conv_a1['id'], '  已重命名任务  ')
        self.assertEqual(renamed['title'], '已重命名任务')
        detail = get_conversation_detail(self.pool.connection, 1, conv_a1['id'])
        self.assertEqual(detail['conversation']['title'], '已重命名任务')
        self.assertEqual([t['user'] for t in detail['turns']], ['A1 首问', 'A1 追问'])

        self.assertTrue(delete_conversation(self.pool.connection, 1, conv_a1['id']))
        self.assertIsNone(get_conversation_detail(self.pool.connection, 1, conv_a1['id']))
        self.assertEqual([c['id'] for c in list_conversations(self.pool.connection, 2)], [conv_b1['id']])

    def test_emotion_is_scoped_to_each_turn_and_survives_cache_reload_and_pagination(self):
        first = {**make_turn(0, '第一句'), 'emotion': 'shy'}
        _, conv, memory = create_conversation_with_turn(self.pool.connection, 1, '闲聊', first)
        second = {**make_turn(1, '第二句'), 'emotion': 'happy'}
        self.assertTrue(memory.record_turn(second)[0])
        legacy = make_turn(2, '第三句')
        self.assertTrue(memory.record_turn(legacy)[0])
        expected = [first, second, legacy]
        self.assertEqual(memory.history_cache, expected)
        loaded = ConversationMemory(1, conv['id'], self.pool.connection)
        self.assertEqual(loaded.history_cache, expected)
        page = get_conversation_detail(self.pool.connection, 1, conv['id'], before_turn=2)
        self.assertEqual(page['turns'], expected[:2])
        self.assertIsNone(get_conversation_detail(self.pool.connection, 2, conv['id']))

    def test_long_history_pages_backwards_without_losing_newest_or_duplicating_turns(self):
        _, conv, _ = create_conversation_with_turn(self.pool.connection, 1, '长会话', make_turn(0, 'first'))
        with closing(sqlite3.connect(self.pool.path)) as db:
            db.executemany(
                "INSERT INTO conversation_turns VALUES (?, 1, ?, 'user', 'answer', '[]', ?, NULL)",
                ((conv['id'], i, i) for i in range(1, 2001)),
            )
            db.commit()
        latest = get_conversation_detail(self.pool.connection, 1, conv['id'])
        self.assertEqual([t['turn_index'] for t in latest['turns']], list(range(1951, 2001)))
        self.assertTrue(latest['has_more'])
        older = get_conversation_detail(self.pool.connection, 1, conv['id'], before_turn=1951)
        self.assertEqual([t['turn_index'] for t in older['turns']], list(range(1901, 1951)))
        first = get_conversation_detail(self.pool.connection, 1, conv['id'], before_turn=50)
        self.assertEqual([t['turn_index'] for t in first['turns']], list(range(50)))
        self.assertFalse(first['has_more'])
        self.assertIsNone(get_conversation_detail(self.pool.connection, 2, conv['id'], before_turn=50))

    def test_tokenizer_only_sees_new_turns_and_updated_summary(self):
        from app.chat.workflow import _estimate_context_tokens

        _, conv, memory = create_conversation_with_turn(self.pool.connection, 1, '计数', make_turn(0, 'A', 'B'))
        encoded = []

        def measure(text):
            encoded.append(text)
            return len(text)

        with patch('app.chat.workflow.count_tokens', side_effect=measure):
            self.assertEqual(_estimate_context_tokens(memory), 7)
            memory.record_turn(make_turn(1, 'CD', 'E'))
            self.assertEqual(_estimate_context_tokens(memory), 15)
            self.assertEqual(encoded, ['A\nB', 'CD\nE'])
            memory.compress_history(SimpleNamespace(invoke=lambda _: SimpleNamespace(content='摘要')))
            self.assertEqual(_estimate_context_tokens(memory), 10)
            self.assertEqual(_estimate_context_tokens(memory), 10)
            self.assertEqual(encoded, ['A\nB', 'CD\nE', '摘要'])
            # 重新读取时即使轮次编号相同，也必须以数据库里的内容为准。
            with closing(sqlite3.connect(self.pool.path)) as db:
                db.execute("UPDATE conversation_turns SET answer = 'EFG' WHERE turn_index = 1")
                db.commit()
            memory.mark_stale()
            memory.refresh_if_needed()
            self.assertEqual(_estimate_context_tokens(memory), 12)
            detail = get_conversation_detail(self.pool.connection, 1, conv['id'])
            self.assertEqual(set(detail['turns'][1]), {'turn_index', 'user', 'answer', 'parts', 'created_at'})

    def test_rolling_compression_summarizes_oldest_turns_while_preserving_full_ui_turns(self):
        prompts = []

        def summarize(messages):
            prompts.append(messages[-1]['content'])
            return SimpleNamespace(content=[
                {'type': 'reasoning', 'reasoning': 'private reasoning'},
                {'type': 'text', 'text': f'累计摘要-{len(prompts)}'},
            ])

        with (
            patch('app.chat.memory.HISTORY_CACHE_LIMIT', 4),
            patch('app.chat.memory.HISTORY_COMPRESSION_BATCH_SIZE', 2),
        ):
            _, conv, memory = create_conversation_with_turn(
                self.pool.connection, 1, '长会话', make_turn(0, 'round-0'),
            )
            for idx in range(1, 6):
                self.assertTrue(memory.record_turn(make_turn(idx, f'round-{idx}'))[0])

            reloaded = ConversationMemory(1, conv['id'], self.pool.connection)
            self.assertTrue(reloaded.has_older_history)
            self.assertEqual([t['turn_index'] for t in reloaded.history_cache], [2, 3, 4, 5])

            # 压缩库里最早的 0、1 两轮；界面读取会话详情仍保留完整 6 轮。
            reloaded.compress_history(SimpleNamespace(invoke=summarize))
            self.assertIn('round-0', prompts[0])
            self.assertIn('round-1', prompts[0])
            self.assertNotIn('round-2', prompts[0])
            self.assertEqual(reloaded.abstract_cache, '累计摘要-1')
            self.assertEqual(reloaded.abstract_through_turn, 1)
            self.assertFalse(reloaded.has_older_history)
            self.assertEqual([t['turn_index'] for t in reloaded.history_cache], [2, 3, 4, 5])

            ui_detail = get_conversation_detail(self.pool.connection, 1, conv['id'])
            self.assertEqual(len(ui_detail['turns']), 6)

            # 模拟提交确认丢失：下次 refresh 自动同步数据库里已更新的摘要与游标。
            self.pool.lose_commit_ack = True
            reloaded.compress_history(SimpleNamespace(invoke=summarize))
            reloaded.refresh_if_needed()
            self.assertEqual(reloaded.abstract_cache, '累计摘要-2')
            self.assertEqual(reloaded.abstract_through_turn, 3)
            self.assertEqual([t['turn_index'] for t in reloaded.history_cache], [4, 5])
            self.assertEqual(reloaded.next_turn_index, 6)


class ConversationsAPITests(unittest.IsolatedAsyncioTestCase):
    async def test_conversations_http_endpoints_validate_and_isolate_accounts(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from app.accounts.models import User
        from app.api.conversations import router as conversations_router
        from app.chat.scheduler import ChatSessions
        from app.database.schema import reset_chat_history

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pool = SQLitePool(Path(folder.name) / 'api.sqlite')
        sessions = ChatSessions(pool.connection)
        self.addAsyncCleanup(sessions.drain)

        _, conv_a, _ = create_conversation_with_turn(pool.connection, 1, '会话 A', make_turn(0, 'A 问题'))
        _, conv_b, _ = create_conversation_with_turn(pool.connection, 2, '会话 B', make_turn(0, 'B 问题'))

        app = FastAPI()
        app.state.db = pool
        app.state.chat = sessions
        app.include_router(conversations_router)
        current_user = User(1, 'Alice', 'user')

        @app.middleware('http')
        async def auth_stub(request, call_next):
            request.state.user = current_user
            return await call_next(request)

        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            listed = await client.get('/conversations')
            self.assertEqual(listed.status_code, 200)
            self.assertEqual([c['id'] for c in listed.json()['conversations']], [conv_a['id']])

            detail = await client.get(f"/conversations/{conv_a['id']}")
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.json()['turns'][0]['user'], 'A 问题')
            self.assertFalse(detail.json()['has_more'])
            before = await client.get(f"/conversations/{conv_a['id']}?before_turn=0")
            self.assertEqual(before.json()['turns'], [])
            self.assertEqual((await client.get(f"/conversations/{conv_a['id']}?before_turn=-1")).status_code, 422)

            self.assertEqual((await client.get(f"/conversations/{conv_b['id']}")).status_code, 404)
            self.assertEqual((await client.patch(f"/conversations/{conv_a['id']}", json={'title': '   '})).status_code, 422)

            patched = await client.patch(f"/conversations/{conv_a['id']}", json={'title': '  新标题  '})
            self.assertEqual(patched.status_code, 200)
            self.assertEqual(patched.json()['conversation']['title'], '新标题')

            self.assertEqual((await client.delete(f"/conversations/{conv_b['id']}")).status_code, 404)
            self.assertEqual((await client.delete(f"/conversations/{conv_a['id']}")).status_code, 200)
            self.assertEqual((await client.get('/conversations')).json()['conversations'], [])

            # DELETE /conversations 仅清空当前登录账号，不影响账号 2。
            create_conversation_with_turn(pool.connection, 1, '待清空', make_turn(0, '内容'))
            self.assertEqual((await client.delete('/conversations')).status_code, 200)
            self.assertEqual(list_conversations(pool.connection, 1), [])
            self.assertEqual([c['id'] for c in list_conversations(pool.connection, 2)], [conv_b['id']])


@unittest.skipUnless(importlib.util.find_spec('langchain_core'), 'requires langchain_core')
class MultiConversationAgentIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_enabling_emotions_after_first_reply_in_same_conversation(self):
        from langchain_core.messages import AIMessageChunk
        from app.accounts.models import User
        from app.accounts.preferences import Preferences
        from app.chat.scheduler import ChatSessions

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pool = SQLitePool(Path(folder.name) / 'toggle.sqlite')
        requests = []

        def stream(messages):
            requests.append(messages)
            enabled = '[emotion:' in messages[0].content
            yield AIMessageChunk(content='[emotion:shy]\n哪有啦。' if enabled else '在呢。')

        mode = 'off'
        store = SimpleNamespace(get=lambda uid: Preferences(emotion_mode=mode))
        runtime = SimpleNamespace(snapshot=lambda: (1, (None, SimpleNamespace(stream=stream))))
        sessions = ChatSessions(pool.connection, preferences=store, admin_model=runtime)
        self.addAsyncCleanup(sessions.drain)
        user = User(1, 'Alice', 'admin')
        with patch('app.chat.workflow.count_tokens', return_value=1):
            first = await sessions.send(user, '小晚？')
            cid = first['conversation']['id']
            mode = 'full'
            second = await sessions.send(user, '你真可爱', conversation_id=cid)

        self.assertEqual(len(requests), 2)
        self.assertNotIn('[emotion:', requests[0][0].content)
        self.assertNotIn('emotion', first['turn'])
        self.assertEqual([m.content for m in requests[1][1:]], ['小晚？', '在呢。', '你真可爱'])
        self.assertIn('[emotion:', requests[1][0].content)
        self.assertEqual(second['turn']['emotion'], 'shy')
        self.assertEqual(second['turn']['answer'], '哪有啦。')
        self.assertEqual(get_conversation_detail(pool.connection, 1, cid)['turns'], [first['turn'], second['turn']])

    def test_token_usage_accepts_standard_metadata_and_ignores_invalid_values(self):
        from app.chat.workflow import get_total_tokens

        self.assertEqual(get_total_tokens(SimpleNamespace(
            usage_metadata={'total_tokens': 42},
            response_metadata={'token_usage': {'total_tokens': None}},
        )), 42)
        self.assertEqual(get_total_tokens(SimpleNamespace(
            response_metadata={'token_usage': {'total_tokens': 23}},
        )), 23)
        for invalid in (None, '23', {}, True, -1):
            with self.subTest(invalid=invalid):
                self.assertEqual(get_total_tokens(SimpleNamespace(
                    usage_metadata={'total_tokens': invalid},
                )), 0)

    async def test_conversations_and_accounts_keep_isolated_contexts_and_skip_failed_saves(self):
        from langchain_core.messages import AIMessageChunk
        from app.accounts.models import User
        from app.chat.scheduler import ChatSessions

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pool = SQLitePool(Path(folder.name) / 'isolated.sqlite')
        sessions = ChatSessions(pool.connection)
        self.addAsyncCleanup(sessions.drain)

        observed_histories = []

        class InspectingModel:
            def stream(self, messages):
                texts = [m.content for m in messages if getattr(m, 'type', '') in ('human', 'ai')]
                observed_histories.append(texts)
                yield AIMessageChunk(content=f'reply:{texts[-1]}')

        agents = (InspectingModel(), InspectingModel())
        user_a = User(1, 'Alice', 'admin')
        user_b = User(2, 'Bob', 'admin')

        with (
            patch.object(ChatSessions, '_snapshot_agents', return_value=agents),
            patch('app.chat.workflow.count_tokens', return_value=1),
        ):
            r_a1 = await sessions.send(user_a, 'A-conv1-turn0')
            cid_a1 = r_a1['conversation']['id']

            # 模拟本轮落库失败：下一轮不应把未落库的消息放进上下文。
            pool.fail_insert = True
            failed = await sessions.send(user_a, 'A-unsaved', conversation_id=cid_a1)
            self.assertFalse(failed['saved'])
            pool.fail_insert = False

            r_a1_next = await sessions.send(user_a, 'A-conv1-turn1', conversation_id=cid_a1)
            self.assertTrue(r_a1_next['saved'])
            self.assertEqual(r_a1_next['turn']['turn_index'], 1)

            # 同一账号新建第二个会话：不应携带第一个会话的上下文。
            r_a2 = await sessions.send(user_a, 'A-conv2-turn0', conversation_id=None)
            self.assertNotEqual(r_a2['conversation']['id'], cid_a1)

            # 另一账号发送消息：完全隔离。
            r_b1 = await sessions.send(user_b, 'B-conv1-turn0')
            self.assertTrue(r_b1['saved'])

        # 核对模型实际收到的上下文序列。
        self.assertEqual(observed_histories[0], ['A-conv1-turn0'])
        self.assertEqual(observed_histories[2], ['A-conv1-turn0', 'reply:A-conv1-turn0', 'A-conv1-turn1'])
        self.assertEqual(observed_histories[3], ['A-conv2-turn0'])
        self.assertEqual(observed_histories[4], ['B-conv1-turn0'])
