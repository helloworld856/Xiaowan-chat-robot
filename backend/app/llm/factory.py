"""模型工厂 - 动态创建不同厂商的摘要模型与绑定工具的 Agent 模型。"""
import json
from os import getenv

import httpx
from app.llm.catalog import ModelAdapter
from app.llm.public_endpoint import public_http_clients
from app.llm.schemas import DEFAULT_AGENT_TEMPERATURE
from app.logger.account_logging import logger
from app.tools.registry import CHAT_TOOLS

CHAT_MODEL_TIMEOUT_SECONDS = 60
_SAFE_TONGYI_CLASSES: dict[type, type] = {}


def _subtract_prefix(curr: str, prev: str) -> str:
    if prev and curr.startswith(prev):
        return curr[len(prev):]
    return curr


def _safe_tongyi_class(base_cls: type) -> type:
    """修补 ChatTongyi 在多工具并行流式输出时的增量差分越界与前缀替换缺陷。"""
    cached = _SAFE_TONGYI_CLASSES.get(base_cls)
    if cached is not None:
        return cached

    class _SafeChatTongyi(base_cls):
        def subtract_client_response(self, resp, prev_resp):
            resp_copy = json.loads(json.dumps(resp))
            choices = (resp_copy.get('output') or {}).get('choices') or []
            prev_resp_copy = json.loads(json.dumps(prev_resp))
            prev_choices = (prev_resp_copy.get('output') or {}).get('choices') or []
            if not choices or not prev_choices:
                return resp_copy

            message = choices[0].get('message') or {}
            prev_message = prev_choices[0].get('message') or {}

            if isinstance(message.get('content'), str) and isinstance(prev_message.get('content'), str):
                message['content'] = _subtract_prefix(message['content'], prev_message['content'])
            if isinstance(message.get('reasoning_content'), str) and isinstance(prev_message.get('reasoning_content'), str):
                message['reasoning_content'] = _subtract_prefix(
                    message['reasoning_content'],
                    prev_message['reasoning_content'],
                )

            tool_calls = message.get('tool_calls')
            prev_tool_calls = prev_message.get('tool_calls') or []
            if isinstance(tool_calls, list):
                for index, tool_call in enumerate(tool_calls):
                    if not isinstance(tool_call, dict):
                        continue
                    function = tool_call.get('function')
                    if not isinstance(function, dict) or index >= len(prev_tool_calls):
                        continue
                    prev_call = prev_tool_calls[index]
                    prev_function = prev_call.get('function') if isinstance(prev_call, dict) else None
                    if not isinstance(prev_function, dict):
                        continue
                    if isinstance(function.get('name'), str) and isinstance(prev_function.get('name'), str):
                        function['name'] = _subtract_prefix(function['name'], prev_function['name'])
                    if isinstance(function.get('arguments'), str) and isinstance(prev_function.get('arguments'), str):
                        function['arguments'] = _subtract_prefix(function['arguments'], prev_function['arguments'])

            return resp_copy

    _SAFE_TONGYI_CLASSES[base_cls] = _SafeChatTongyi
    return _SafeChatTongyi


def create_model(model_merchant, api_key, model_name, temperature, max_tokens=None, *, base_url: str,
                 adapter: ModelAdapter, validation_timeout=None, public_only: bool = False):
    if public_only and adapter != 'openai':
        raise ValueError('公网自定义地址须使用 OpenAI 兼容接口')
    options = {"temperature": temperature}
    if max_tokens is not None:
        options["max_tokens"] = max_tokens

    if adapter == 'openai':
        from langchain_openai import ChatOpenAI
        if validation_timeout is not None:
            options.update(timeout=validation_timeout, max_retries=0)
        timeout = validation_timeout or CHAT_MODEL_TIMEOUT_SECONDS
        if public_only:
            options.update(public_http_clients(base_url, timeout))
        else:
            # 模型请求携带密钥，禁止 OpenAI 客户端自动跟随重定向。
            http_options = {'timeout': timeout, 'follow_redirects': False, 'proxy': getenv('OPENAI_PROXY') or None}
            options.update(http_client=httpx.Client(**http_options),
                           http_async_client=httpx.AsyncClient(**http_options), openai_proxy='')
        return ChatOpenAI(
            model=model_name,
            stream_usage=True,
            api_key=api_key,
            base_url=base_url,
            # 基础压缩由标准库支持，避免运行环境中可选 Brotli 解码器不兼容。
            default_headers={'Accept-Encoding': 'gzip, deflate'},
            **options,
        )
    if adapter == 'dashscope':
        from langchain_community.chat_models import ChatTongyi
        tongyi_cls = _safe_tongyi_class(ChatTongyi) if isinstance(ChatTongyi, type) else ChatTongyi
        client_options = {}
        options['base_address'] = base_url
        if validation_timeout is not None:
            options['request_timeout'] = validation_timeout
            client_options['max_retries'] = 1
        return tongyi_cls(model=model_name, dashscope_api_key=api_key, model_kwargs=options,
                          **client_options)
    raise ValueError('不支持的模型接口协议')


def create_agents(model_merchant: str, api_key: str, model_name: str, *, base_url: str, adapter: ModelAdapter,
                  public_only: bool = False, temperature: float = DEFAULT_AGENT_TEMPERATURE,
                  max_tokens: int | None = None):
    """根据厂商配置创建摘要模型与绑定工具的主 Agent 模型。"""
    try:
        logger.info('初始化模型代理')
        summary_model = create_model(
            model_merchant,
            api_key,
            model_name,
            0.1,
            base_url=base_url,
            validation_timeout=CHAT_MODEL_TIMEOUT_SECONDS,
            adapter=adapter,
            public_only=public_only,
        )
        agent_base = create_model(
            model_merchant,
            api_key,
            model_name,
            temperature,
            max_tokens=max_tokens,
            base_url=base_url,
            validation_timeout=CHAT_MODEL_TIMEOUT_SECONDS,
            adapter=adapter,
            public_only=public_only,
        )
        agent_model = agent_base.bind_tools(CHAT_TOOLS) if CHAT_TOOLS else agent_base
        logger.info('模型代理初始化成功')
        return (summary_model, agent_model)
    except Exception as e:
        logger.error(f'初始化代理时出现错误: {type(e).__name__}')
        raise
