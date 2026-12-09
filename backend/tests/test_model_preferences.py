import json
import sys
import types
import unittest
from unittest.mock import patch

import _imports
import httpx
from app.llm import factory


class FakeClient(dict):
    def bind_tools(self, tools):
        return FakeClient({**self, 'bound_tools': tools})


class ModelSettingsTests(unittest.TestCase):
    def test_create_agents_builds_summary_and_tool_bound_agent_without_forced_json_mode(self):
        with patch.dict(sys.modules, {
            'langchain_openai': types.SimpleNamespace(ChatOpenAI=lambda **options: FakeClient(options)),
        }):
            for base_url in ('https://api.deepseek.com', 'https://api.deepseek.com/v1/', 'https://example.com/v1'):
                with self.subTest(base_url=base_url):
                    summary, agent = factory.create_agents(
                        'deepseek', 'test-placeholder', 'deepseek-v4-flash', base_url=base_url, adapter='openai',
                    )
                    self.assertNotIn('extra_body', summary)
                    self.assertNotIn('bound_tools', summary)
                    self.assertEqual(summary['temperature'], 0.1)
                    self.assertNotIn('extra_body', agent)
                    self.assertEqual(agent['temperature'], 0.3)
                    self.assertIs(agent['bound_tools'], factory.CHAT_TOOLS)

    def test_agent_model_sends_bound_tools_for_markdown_output(self):
        requests = []

        def complete(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={
                'id': 'test-completion', 'created': 1, 'object': 'chat.completion', 'model': 'deepseek-v4-flash',
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': '## 结论\n直接输出 Markdown。'}}],
            })

        with httpx.Client(transport=httpx.MockTransport(complete), trust_env=False) as client:
            clients = types.SimpleNamespace(Client=lambda **_: client, AsyncClient=httpx.AsyncClient)
            with patch.object(factory, 'httpx', clients):
                _, agent = factory.create_agents('deepseek', 'test-placeholder', 'deepseek-v4-flash',
                                                 base_url='https://api.deepseek.com', adapter='openai')
            result = agent.invoke([{'role': 'user', 'content': '给一份简短结论。'}])

        request, = requests
        self.assertNotIn('response_format', request)
        self.assertIn('get_current_time', {tool['function']['name'] for tool in request['tools']})
        self.assertIn('get_weather', {tool['function']['name'] for tool in request['tools']})
        self.assertIn('Markdown', result.content)

    def test_admin_model_switch_leaves_other_runtime_and_existing_snapshot_unchanged(self):
        from app.llm.schemas import ModelSettings
        from app.llm.runtime import AdminModelRuntime

        active = AdminModelRuntime()
        other = AdminModelRuntime()
        previous = ModelSettings(model_merchant='deepseek', model_name='previous')
        replacement = ModelSettings(model_merchant='deepseek', model_name='replacement')
        first_agents = (object(), object())
        next_agents = (object(), object())
        active.publish(previous, first_agents)
        in_flight = active.snapshot()

        active.publish(replacement, next_agents)

        self.assertEqual(in_flight, (previous, first_agents))
        self.assertEqual(active.snapshot(), (replacement, next_agents))
        self.assertIsNone(other.snapshot())

    def test_validation_clients_have_network_timeout_and_limited_retries(self):
        def client(**options):
            return FakeClient(options)

        with patch.dict(sys.modules, {
            'langchain_openai': types.SimpleNamespace(ChatOpenAI=client),
            'langchain_community.chat_models': types.SimpleNamespace(ChatTongyi=client),
        }):
            openai = factory.create_model('deepseek', 'test-placeholder', 'M', 0.1, validation_timeout=8,
                                          base_url='https://api.deepseek.com', adapter='openai')
            native = factory.create_model('tongyi', 'test-placeholder', 'M', 0.1, max_tokens=10,
                                          validation_timeout=8, base_url='https://dashscope.aliyuncs.com/api/v1',
                                          adapter='dashscope')
            custom = factory.create_agents('tongyi', 'test-placeholder', 'Custom-V2',
                                           base_url='https://example.com/v1', adapter='openai')
        self.assertEqual(openai['timeout'], 8)
        self.assertEqual(openai['max_retries'], 0)
        self.assertFalse(openai['http_client'].follow_redirects)
        self.assertFalse(openai['http_async_client'].follow_redirects)
        self.assertEqual(openai['default_headers']['Accept-Encoding'], 'gzip, deflate')
        self.assertEqual(native['max_retries'], 1)
        self.assertEqual(native['model_kwargs']['request_timeout'], 8)
        self.assertEqual(native['model_kwargs']['temperature'], 0.1)
        self.assertEqual(native['model_kwargs']['max_tokens'], 10)
        self.assertEqual(native['model_kwargs']['base_address'], 'https://dashscope.aliyuncs.com/api/v1')
        self.assertEqual(len(custom), 2)
        for model in custom:
            self.assertEqual(model['base_url'], 'https://example.com/v1')
            self.assertEqual(model['model'], 'Custom-V2')
            self.assertFalse(model['http_client'].follow_redirects)
            self.assertFalse(model['http_async_client'].follow_redirects)
