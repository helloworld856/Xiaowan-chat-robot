import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import _imports
from langchain_core.messages import AIMessage, AIMessageChunk

from app.accounts.models import User
from app.accounts.preferences import Preferences
from app.chat.scheduler import ChatSessions
from app.chat.workflow import DEFAULT_REPLY, _build_messages, run_agent_turn
from app.persona.loader import persona


class EmotionTests(unittest.TestCase):
    def reply(self, chunks, mode='full'):
        events = []
        model = Mock()
        model.stream.return_value = (AIMessageChunk(content=chunk) for chunk in chunks)
        result = run_agent_turn('你好', None, (None, model), emotion_mode=mode,
                                emit=lambda event, data: events.append((event, data)))
        model.stream.assert_called_once()
        return result['turn'], events, model.stream.call_args.args[0][0].content

    def test_split_prefix_is_filtered_before_first_visible_token(self):
        text = '你好！\n示例 [emotion:angry]'
        for name in ('calm', 'happy', 'shy', 'angry', 'hurt', 'sleepy', 'surprised', 'caring'):
            with self.subTest(name=name):
                turn, events, _ = self.reply(f'<think>隐藏</think>\n[emotion:{name}]\r\n{text}')
                self.assertEqual(turn['emotion'], name)
                self.assertEqual(events[0], ('emotion', {'emotion': name}))
                self.assertEqual(''.join(d['text'] for e, d in events if e == 'token'), text)
                self.assertEqual(turn['answer'], text)
                self.assertEqual(turn['parts'], [{'type': 'text', 'text': text}])
        turn, _, _ = self.reply(['[emotion：SHY] ', '\r', '\n    code'])
        self.assertEqual(turn['emotion'], 'shy')
        self.assertEqual(turn['answer'], '    code')

    def test_missing_or_malformed_prefix_keeps_normal_text_without_emotion_metadata(self):
        for chunks, expected in [
            (['[em', 'oji](link)'], '[emoji](link)'),
            ([' [emotion:made-up]\n', '正文'], '正文'),
            (['[emotion:shy\n正文'], '正文'),
            (['[emotion:happy 今天真是个好日子。'], '今天真是个好日子。'),
            (['[emotion:bad', ' 想听歌吗？\n第二行'], '想听歌吗？\n第二行'),
            (['[emotion:shy [正文](url)'], '[正文](url)'),
            (['[emotion:hap'], DEFAULT_REPLY),
            (['[emotion:happy]'], DEFAULT_REPLY),
            (['正文', '里的 [emotion:shy]'], '正文里的 [emotion:shy]'),
        ]:
            with self.subTest(chunks=chunks):
                turn, events, _ = self.reply(chunks)
                self.assertNotIn('emotion', turn)
                self.assertEqual(turn['answer'], expected)
                self.assertEqual(''.join(data['text'] for _, data in events), expected)

    def test_context_only_uses_recent_expressions_in_the_current_conversation(self):
        history = []
        memory = SimpleNamespace(history_cache=history, abstract_cache='')
        clean = _build_messages('你好', None, 'full')[0].content
        history.append({'user': '夸你', 'answer': '谢谢', 'emotion': 'shy'})
        messages = _build_messages('怎么了', memory, 'full')
        self.assertIn('上一轮为害羞', messages[0].content)
        self.assertEqual(messages[2].content, '谢谢')
        history.append({'user': '怎么了', 'answer': '没什么', 'emotion': 'shy'})
        self.assertIn('回到平静', _build_messages('继续', memory, 'full')[0].content)
        history.append({'user': '换话题', 'answer': '好的'})
        self.assertEqual(_build_messages('你好', memory, 'full')[0].content, clean)
        self.assertEqual(_build_messages('你好', None, 'full')[0].content, clean)

    def test_off_does_not_change_prompt_or_strip_literal_text(self):
        literal = '[emotion:happy] 示例'
        turn, events, system = self.reply([literal], 'off')
        self.assertEqual(system, persona.SYSTEM_PROMPT)
        self.assertNotIn('emotion', turn)
        self.assertEqual(events, [('token', {'text': literal})])

    def test_invoke_fallback_and_multiple_tool_steps_never_leak_the_marker(self):
        model = Mock(spec=['invoke'])
        model.invoke.side_effect = [
            AIMessage(content='[emotion:calm]', tool_calls=[{'name': 'calculate', 'args': {'expression': '2+3'}, 'id': 'c1'}]),
            AIMessage(content='[emotion:happy]\n5'),
        ]
        events = []
        turn = run_agent_turn('2+3', None, (None, model), emotion_mode='avatar',
                              emit=lambda e, d: events.append((e, d)))['turn']
        self.assertEqual(turn['answer'], '5')
        self.assertEqual(turn['parts'][0]['status'], 'ok')
        self.assertEqual(turn['emotion'], 'happy')
        self.assertEqual([e for e, d in events], ['tool_start', 'tool_end', 'emotion', 'token'])
        self.assertEqual(model.invoke.call_args.args[0][-2].content, '')


class EmotionSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_uses_each_accounts_saved_mode_and_reloads_it_between_turns(self):
        store = Mock()
        modes = {1: 'avatar', 2: 'full'}
        store.get.side_effect = lambda uid: Preferences(emotion_mode=modes[uid])
        prompts = []

        def stream(messages):
            prompts.append(messages[0].content)
            yield AIMessageChunk(content='[emotion:shy]嗯' if '[emotion:' in prompts[-1] else '嗯')

        model = SimpleNamespace(stream=stream)
        sessions = ChatSessions(None, preferences=store, admin_model=SimpleNamespace(snapshot=lambda: (1, (None, model))))
        self.addAsyncCleanup(sessions.drain)
        for uid in (1, 2, 1):
            result = await sessions.send(User(uid, f'test{uid}', 'admin'), '你好')
            self.assertEqual(result['turn']['answer'], '嗯')
            if uid == 2:
                modes[1] = 'off'
        self.assertIn('保持原有', prompts[0])
        self.assertNotEqual(prompts[0], prompts[1])
        self.assertEqual(prompts[2], persona.SYSTEM_PROMPT)
