"""模型工厂 - 动态创建不同厂商的摘要模型与绑定工具的 Agent 模型。"""
from os import getenv

import httpx
from app.llm.catalog import ModelAdapter
from app.llm.public_endpoint import public_http_clients
from app.logger.account_logging import logger
from app.tools.registry import CHAT_TOOLS

CHAT_MODEL_TIMEOUT_SECONDS = 60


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
            api_key=api_key,
            base_url=base_url,
            # 基础压缩由标准库支持，避免运行环境中可选 Brotli 解码器不兼容。
            default_headers={'Accept-Encoding': 'gzip, deflate'},
            **options,
        )
    if adapter == 'dashscope':
        from langchain_community.chat_models import ChatTongyi
        client_options = {}
        options['base_address'] = base_url
        if validation_timeout is not None:
            options['request_timeout'] = validation_timeout
            client_options['max_retries'] = 1
        return ChatTongyi(model=model_name, dashscope_api_key=api_key, model_kwargs=options,
                          **client_options)
    raise ValueError('不支持的模型接口协议')


def create_agents(model_merchant: str, api_key: str, model_name: str, *, base_url: str, adapter: ModelAdapter,
                  public_only: bool = False):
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
            0.3,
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
