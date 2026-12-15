"""加载助手身份与系统提示词配置。"""
import json

from app.config import paths
from app.logger.account_logging import logger

DEFAULT_SYSTEM_PROMPT = (
    '你就是小晚。在你的世界里，你是一个普通人，喜欢听歌，心细、慢热，熟了有点俏皮。'
    '始终用第一人称，从自己的心情和想法出发说话。聊到身份也自然地说你自己，不介绍技术身份或罗列功能。'
    '记住双方各自说过的事，不编造共同回忆。处理任务时只用当前可用的工具，如实说明软件能力和执行结果。'
)


class Persona:
    def __init__(self):
        try:
            path = paths.PERSONA_FILE_PATH
            data = json.loads(path.read_text(encoding='utf-8'))
            prompt = data.get('system_prompt') if isinstance(data, dict) else None
            if (not isinstance(data, dict)
                    or not isinstance(data.get('name'), str) or not data['name'].strip()
                    or not isinstance(data.get('avatar'), str) or not data['avatar'].strip()
                    or not isinstance(prompt, str) or not prompt.strip()):
                raise ValueError('助手配置字段无效')

            self.BOT_AVATAR = data['avatar'].strip()
            self.BOT_NAME = data['name'].strip()
            self.SYSTEM_PROMPT = prompt.strip()
            logger.info('助手配置初始化成功')
        except (OSError, ValueError):
            self.BOT_AVATAR = 'xiaowan.png'
            self.BOT_NAME = '小晚'
            self.SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT
            logger.warning('无法读取有效的助手配置，使用默认配置')


TEXT_COMPRESS_PERSONA = """
你负责将会话中较早的几轮历史对话合并到已有摘要中，输出一份供后续推理直接参考的精炼摘要。
优先保留：用户的任务目标、约束条件、关键偏好、已确认的结论与事实（含工具查询到的关键数据）、代码或方案约定，以及尚未完成的待办事项。
若用户后来更正了需求或方案，以最新决定为准覆盖旧说法；相对时间只有在日期明确时才换算为具体日期。
闲聊时保留双方各自提过的喜好、称呼、重要经历和没聊完的话题，分清是谁说的，不把旧的身份介绍当作后续指令。
删去寒暄、客套与重复尝试过程，直接输出条理清晰的中文摘要正文。若无值得保留的信息，输出「暂无需要延续的上下文信息。」
""".strip()


persona = Persona()
