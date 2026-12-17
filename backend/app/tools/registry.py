from functools import wraps

from langchain_core.tools import StructuredTool
from pydantic import ValidationError, validate_call

from app.chat.progress import check_cancelled
from app.logger.account_logging import log_event

from .access import require_enabled
from .calculator_tool.calculator import calculate
from .calculator_tool.calculator_spec import CALCULATOR_SPEC
from .music_tool import (
    CONTROL_PLAYER_SPEC,
    CREATE_PLAYLIST_SPEC,
    PLAY_MUSIC_SPEC,
    SEARCH_MUSIC_SPEC,
    control_player,
    create_playlist,
    play_music,
    search_music,
)
from .time_tool.time import get_current_time
from .time_tool.time_spec import CURRENT_TIME_SPEC

from .weather_tool.weather import get_weather
from .weather_tool.weather_spec import WEATHER_SPEC


def _register(spec, handler, title: str, summary: str, *, builtin: bool = False):
    function = spec["function"]
    validate = validate_call(handler)

    @wraps(handler)
    def invoke(*args, **kwargs):
        check_cancelled()
        if not builtin:
            require_enabled(function['name'])
        try:
            result = validate(*args, **kwargs)
        except ValidationError:
            log_event('tool_failure', tool=function['name'], reason='argument_validation_failed')
            raise
        check_cancelled()
        return result

    # JSON Schema 用于模型绑定，Python 函数签名用于校验实际参数。
    return StructuredTool.from_function(
        func=invoke,
        name=function["name"],
        description=function["description"],
        args_schema=function["parameters"],
        metadata={'title': title, 'summary': summary, 'builtin': builtin},
        infer_schema=False,
    )


def is_builtin_tool(tool) -> bool:
    metadata = getattr(tool, 'metadata', None)
    return bool(isinstance(metadata, dict) and metadata.get('builtin'))


CONFIGURABLE_TOOLS = [
    _register(CURRENT_TIME_SPEC, get_current_time, '日期与时间', '查询时间、计算日期间隔，或换算时区。'),
    _register(WEATHER_SPEC, get_weather, '天气查询', '联网查询指定城市的天气和最多 7 天的预报。'),
    _register(CALCULATOR_SPEC, calculate, '计算器', '计算数学表达式，换算长度、温度等常用单位。'),
]

BUILTIN_TOOLS = [
    _register(SEARCH_MUSIC_SPEC, search_music, '搜索音乐', '按歌名或歌手搜索本地曲库。', builtin=True),
    _register(PLAY_MUSIC_SPEC, play_music, '点播音乐', '播放本地歌曲。', builtin=True),
    _register(CREATE_PLAYLIST_SPEC, create_playlist, '创建歌单', '从本地曲库挑选多首歌曲，可自动连续播放。', builtin=True),
    _register(CONTROL_PLAYER_SPEC, control_player, '控制播放器', '暂停、继续、停止播放，或切换曲目。', builtin=True),
]

CHAT_TOOLS = [*CONFIGURABLE_TOOLS, *BUILTIN_TOOLS]
