from functools import wraps

from langchain_core.tools import StructuredTool
from pydantic import ValidationError, validate_call

from app.chat.progress import check_cancelled
from app.logger.account_logging import log_event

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


def _register(spec, handler):
    function = spec["function"]
    validate = validate_call(handler)

    @wraps(handler)
    def invoke(*args, **kwargs):
        check_cancelled()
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
        infer_schema=False,
    )


CHAT_TOOLS = [
    _register(CURRENT_TIME_SPEC, get_current_time),
    _register(WEATHER_SPEC, get_weather),
    _register(SEARCH_MUSIC_SPEC, search_music),
    _register(PLAY_MUSIC_SPEC, play_music),
    _register(CREATE_PLAYLIST_SPEC, create_playlist),
    _register(CONTROL_PLAYER_SPEC, control_player),
]
