import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import _imports
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.chat.errors import ChatNotStarted
from app.chat.memory import ConversationMemory
from app.chat.usage import UsageMeter, token_counts
from app.chat.workflow import run_agent_turn


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.access.return_value = (True, None, 0)
        self.meter = UsageMeter(self.store, 8)
        self.meter.select(SimpleNamespace(model_merchant='deepseek', model_name='test-model'))

    def test_structured_and_legacy_counts_and_estimated_breakdown(self):
        prompt = [HumanMessage(content='abc')]
        legacy = SimpleNamespace(response_metadata={'token_usage': {
            'prompt_tokens': 23, 'completion_tokens': 7, 'total_tokens': 30,
        }})
        self.assertEqual(token_counts(prompt, legacy), (23, 7, False))
        current = AIMessage(content='ok', usage_metadata={'input_tokens': 10, 'output_tokens': 1, 'total_tokens': 11})
        self.assertEqual(token_counts(prompt, current), (10, 1, False))
        with patch('app.chat.usage.count_tokens', side_effect=len):
            only_total = SimpleNamespace(usage_metadata={'total_tokens': 30}, content='ok')
            self.assertEqual(token_counts(prompt, only_total), (28, 2, True))
            self.assertEqual(token_counts(prompt, AIMessage(content='ok')), (3, 2, True))

    def test_stream_charge_once_and_block_following_turn(self):
        chunks = [
            AIMessageChunk(content='hi'),
            AIMessageChunk(content='', usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7})
        ]
        agent = SimpleNamespace(stream=lambda messages: iter(chunks))
        run_agent_turn('hello', None, (None, agent), meter=self.meter)
        self.store.record.assert_called_once_with(8, 'deepseek', 'test-model', 5, 2, False)
        self.store.access.return_value = (True, 7, 7)
        with self.assertRaisesRegex(ChatNotStarted, '额度'):
            run_agent_turn('next', None, (None, agent), meter=self.meter)
        self.store.record.assert_called_once()

    def test_partial_stream_keeps_usage(self):
        def broken(messages):
            yield AIMessageChunk(content='one')
            raise RuntimeError('disconnect')
        with patch('app.chat.usage.count_tokens', return_value=1), self.assertRaisesRegex(RuntimeError, 'disconnect'):
            run_agent_turn('hello', None, (None, SimpleNamespace(stream=broken)), meter=self.meter)
        self.assertTrue(self.store.record.call_args.args[-1])

    def test_summary_and_final_are_separate_model_calls(self):
        result = AIMessage(content='ok', usage_metadata={'input_tokens': 8, 'output_tokens': 2, 'total_tokens': 10})
        model = SimpleNamespace(invoke=lambda messages: {'messages': [result]})
        ConversationMemory._invoke_summary_model(model, 'summary', meter=self.meter)
        run_agent_turn('hello', None, (model, model), meter=self.meter)
        self.assertEqual(self.store.record.call_count, 2)
        self.store.access.return_value = (False, None, 0)
        with self.assertRaisesRegex(ChatNotStarted, '停用'):
            self.meter.check_access()
