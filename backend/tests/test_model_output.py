import json
import unittest
from types import SimpleNamespace

import _imports
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.tools import StructuredTool

from app.chat import workflow
from app.llm import output_parser as parser


class StreamModelStub:
    """按预设轮次依次流式产出 AIMessageChunk 序列。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = []

    def stream(self, messages):
        self.calls.append(list(messages))
        chunks = self.turns.pop(0)
        for chunk in chunks:
            yield chunk


class ModelOutputTests(unittest.TestCase):
    def test_structured_content_extracts_only_visible_text(self):
        content = [
            {'type': 'reasoning', 'reasoning': 'hidden reasoning'},
            {'type': 'text', 'text': '## 标题\n'},
            {'type': 'text', 'text': '正文内容'},
        ]
        self.assertEqual(parser.model_text(content), '## 标题\n正文内容')

    def test_stream_filter_strips_split_and_unclosed_think_blocks_with_zero_lag_after(self):
        flt = parser.VisibleStreamFilter()
        chunks = ['  <th', 'ink>内部推理', '跨块</th', 'ink>\n\n# 结论', '\n- 第一项']
        emitted = [flt.push(c) for c in chunks]
        emitted.append(flt.finish())
        self.assertEqual(''.join(emitted), '# 结论\n- 第一项')
        self.assertEqual(emitted[3], '# 结论')
        self.assertEqual(emitted[4], '\n- 第一项')

        unclosed = parser.VisibleStreamFilter()
        self.assertEqual(unclosed.push('<think>未结束的私密推理'), '')
        self.assertEqual(unclosed.finish(), '')

        normal = parser.VisibleStreamFilter()
        self.assertEqual(normal.push('直接输出'), '直接输出')
        self.assertEqual(normal.push('第二块'), '第二块')

    def test_invalid_surrogates_are_repaired_for_utf8_json(self):
        repaired = parser.replace_invalid_unicode('hello\ud800 world \U0001f642')
        self.assertEqual(repaired, 'hello\ufffd world \U0001f642')
        self.assertEqual(json.loads(json.dumps(repaired, ensure_ascii=False).encode('utf-8')), repaired)

    def test_react_loop_interleaves_text_and_tools_and_recovers_from_tool_errors(self):
        events = []

        def lookup_city(city: str) -> str:
            if city == '不存在市':
                raise ValueError('未收录该城市')
            return f'{city}：晴，22°C'

        weather_tool = StructuredTool.from_function(func=lookup_city, name='lookup_city', description='查天气')

        agent_model = StreamModelStub([
            [
                AIMessageChunk(content='<think>先查两座城市</think>正在查询天气：\n'),
                AIMessageChunk(
                    content='',
                    tool_calls=[
                        {'id': 'call_1', 'name': 'lookup_city', 'args': {'city': '杭州'}, 'type': 'tool_call'},
                        {'id': 'call_2', 'name': 'lookup_city', 'args': {'city': '不存在市'}, 'type': 'tool_call'},
                    ],
                    usage_metadata={'input_tokens': 10, 'output_tokens': 8, 'total_tokens': 18},
                ),
            ],
            [
                AIMessageChunk(content='查询结果：\n- 杭州晴 22°C\n'),
                AIMessageChunk(
                    content='- 另一城市未收录',
                    usage_metadata={'input_tokens': 20, 'output_tokens': 12, 'total_tokens': 32},
                ),
            ],
        ])
        summary_model = StreamModelStub([])

        result = workflow.run_agent_turn(
            '帮我查杭州和不存在市的天气',
            None,
            (summary_model, agent_model),
            emit=lambda event, data: events.append((event, data)),
            tools=[weather_tool],
        )

        self.assertEqual(result['total_tokens'], 50)
        turn = result['turn']
        self.assertEqual(turn['turn_index'], 0)
        self.assertNotIn('先查两座城市', turn['answer'])
        self.assertEqual(
            turn['parts'],
            [
                {'type': 'text', 'text': '正在查询天气：\n'},
                {
                    'type': 'tool',
                    'id': 'call_1',
                    'name': 'lookup_city',
                    'args': {'city': '杭州'},
                    'status': 'ok',
                    'output': '杭州：晴，22°C',
                },
                {
                    'type': 'tool',
                    'id': 'call_2',
                    'name': 'lookup_city',
                    'args': {'city': '不存在市'},
                    'status': 'error',
                    'output': '工具执行失败：未收录该城市',
                },
                {'type': 'text', 'text': '查询结果：\n- 杭州晴 22°C\n- 另一城市未收录'},
            ],
        )
        event_names = [name for name, _ in events]
        self.assertEqual(
            event_names,
            ['token', 'tool_start', 'tool_end', 'tool_start', 'tool_end', 'token', 'token'],
        )
        # 第二轮模型调用收到了上一轮两个 ToolMessage，且 AIMessage 兼容 OpenAI 与通义 DashScope，不包含 <think>。
        second_call_messages = agent_model.calls[1]
        assistant_step_msg = next(m for m in second_call_messages if getattr(m, 'type', '') == 'ai')
        self.assertEqual(assistant_step_msg.content, '正在查询天气：\n')
        self.assertNotIn('<think>', assistant_step_msg.content)
        from langchain_community.chat_models import tongyi
        tongyi_dict = tongyi.convert_message_to_dict(assistant_step_msg)
        self.assertEqual(len(tongyi_dict.get('tool_calls', [])), 2)
        self.assertEqual(tongyi_dict['tool_calls'][0]['function']['name'], 'lookup_city')

        tool_messages = [m for m in second_call_messages if getattr(m, 'type', '') == 'tool']
        self.assertEqual(len(tool_messages), 2)
        self.assertIn('杭州：晴，22°C', tool_messages[0].content)
        self.assertIn('工具执行失败', tool_messages[1].content)

    def test_invalid_tool_call_json_is_reported_and_allows_self_correction(self):
        agent_model = StreamModelStub([
            [AIMessage(
                content='',
                tool_calls=[],
                invalid_tool_calls=[{'id': 'bad_1', 'name': 'get_weather', 'args': '{"city":', 'error': 'EOF'}],
            )],
            [AIMessageChunk(content='参数修正后的最终回答。')],
        ])
        summary_model = StreamModelStub([])
        result = workflow.run_agent_turn('查天气', None, (summary_model, agent_model), tools=[])
        self.assertEqual(result['turn']['parts'][0]['status'], 'error')
        self.assertIn('JSON', result['turn']['parts'][0]['output'])
        self.assertEqual(result['turn']['answer'], '参数修正后的最终回答。')

    def test_empty_or_unclosed_reasoning_output_falls_back_to_default_reply(self):
        agent_model = StreamModelStub([[AIMessageChunk(content='<think>未结束的思考')]])
        summary_model = StreamModelStub([])
        result = workflow.run_agent_turn('你好', None, (summary_model, agent_model), tools=[])
        self.assertEqual(result['turn']['answer'], workflow.DEFAULT_REPLY)
        self.assertEqual(result['turn']['parts'], [{'type': 'text', 'text': workflow.DEFAULT_REPLY}])

    def test_exhausted_tool_rounds_synthesizes_final_answer_with_summary_model(self):
        ping_tool = StructuredTool.from_function(func=lambda: 'pong', name='ping', description='ping')
        agent_turns = [
            [AIMessageChunk(content='', tool_calls=[{'id': f'c_{i}', 'name': 'ping', 'args': {}, 'type': 'tool_call'}])]
            for i in range(workflow.MAX_TOOL_ROUNDS)
        ]
        agent_model = StreamModelStub(agent_turns)
        summary_model = StreamModelStub([[AIMessageChunk(content='已达工具上限，综合结论如下。')]])
        result = workflow.run_agent_turn('连续调用测试', None, (summary_model, agent_model), tools=[ping_tool])
        self.assertIn('综合结论如下', result['turn']['answer'])
        self.assertEqual(len(summary_model.calls), 1)
        self.assertEqual(
            len([p for p in result['turn']['parts'] if p['type'] == 'tool']),
            workflow.MAX_TOOL_ROUNDS,
        )

    def test_tongyi_parallel_tool_call_stream_subtraction_does_not_raise_index_error(self):
        from langchain_community.chat_models import tongyi
        from app.llm.factory import create_model

        model = create_model(
            'tongyi',
            'sk-test',
            'qwen3-max',
            0.3,
            base_url='https://dashscope.aliyuncs.com/api/v1',
            adapter='dashscope',
        )
        raw_responses = [
            {
                'output': {
                    'choices': [{
                        'finish_reason': 'null',
                        'message': {
                            'role': 'assistant',
                            'content': '哈哈',
                            'tool_calls': [
                                {
                                    'id': 'call_bj',
                                    'type': 'function',
                                    'function': {'name': 'weather_query', 'arguments': '{"location": "北'},
                                },
                            ],
                        },
                    }],
                },
            },
            {
                'output': {
                    'choices': [{
                        'finish_reason': 'null',
                        'message': {
                            'role': 'assistant',
                            'content': '哈哈哈',
                            'tool_calls': [
                                {
                                    'id': 'call_bj',
                                    'type': 'function',
                                    'function': {'name': 'weather_query', 'arguments': '{"location": "北京", "day_offset": 1}'},
                                },
                                {
                                    'id': 'call_sh',
                                    'type': 'function',
                                    'function': {'name': 'weather_query', 'arguments': '{"location": "上'},
                                },
                            ],
                        },
                    }],
                },
            },
            {
                'output': {
                    'choices': [{
                        'finish_reason': 'tool_calls',
                        'message': {
                            'role': 'assistant',
                            'content': '哈哈哈',
                            'tool_calls': [
                                {
                                    'id': 'call_bj',
                                    'type': 'function',
                                    'function': {'name': 'weather_query', 'arguments': '{"location": "北京", "day_offset": 1}'},
                                },
                                {
                                    'id': 'call_sh',
                                    'type': 'function',
                                    'function': {'name': 'weather_query', 'arguments': '{"location": "上海", "day_offset": 1}'},
                                },
                            ],
                        },
                    }],
                },
            },
        ]

        accumulated = None
        prev = None
        for resp in raw_responses:
            delta = resp if prev is None else model.subtract_client_response(resp, prev)
            prev = resp
            chunk = tongyi.convert_dict_to_message(delta['output']['choices'][0]['message'], is_chunk=True)
            accumulated = chunk if accumulated is None else accumulated + chunk

        self.assertIsNotNone(accumulated)
        self.assertEqual(accumulated.content, '哈哈哈')
        self.assertEqual(len(accumulated.tool_calls), 2)
        self.assertEqual(accumulated.tool_calls[0]['id'], 'call_bj')
        self.assertEqual(accumulated.tool_calls[0]['name'], 'weather_query')
        self.assertEqual(accumulated.tool_calls[0]['args'], {'location': '北京', 'day_offset': 1})
        self.assertEqual(accumulated.tool_calls[1]['id'], 'call_sh')
        self.assertEqual(accumulated.tool_calls[1]['name'], 'weather_query')
        self.assertEqual(accumulated.tool_calls[1]['args'], {'location': '上海', 'day_offset': 1})
