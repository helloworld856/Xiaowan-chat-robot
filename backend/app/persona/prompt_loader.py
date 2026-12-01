"""读取并渲染聊天提示词模板。"""

from string import Template

from app.config import paths
from app.logger.account_logging import logger


def load_prompt(name: str, **kwargs) -> str:
    path = paths.PROMPTS_PATH / f'{name}.txt'
    try:
        template = Template(path.read_text(encoding='utf-8'))
        prompt = template.substitute(**kwargs)
    except (OSError, KeyError, ValueError) as error:
        logger.error('提示词文件 %s 加载失败（%s）', name, type(error).__name__)
        raise

    logger.info('提示词文件 %s 加载成功', name)
    return prompt
