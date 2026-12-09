from .music import control_player, create_playlist, play_music, search_music
from .music_spec import (
    CONTROL_PLAYER_SPEC,
    CREATE_PLAYLIST_SPEC,
    PLAY_MUSIC_SPEC,
    SEARCH_MUSIC_SPEC,
)

__all__ = [
    'search_music',
    'play_music',
    'create_playlist',
    'control_player',
    'SEARCH_MUSIC_SPEC',
    'PLAY_MUSIC_SPEC',
    'CREATE_PLAYLIST_SPEC',
    'CONTROL_PLAYER_SPEC',
]
