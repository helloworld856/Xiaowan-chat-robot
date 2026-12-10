SEARCH_MUSIC_SPEC = {
    "type": "function",
    "function": {
        "name": "search_music",
        "description": (
            "在本地音乐文件夹（backend/music）中搜索或列出可播放的音频文件，并在对话气泡内展示音乐卡片。"
            "传入空字符串或“全部”可列出本地曲库中的歌曲。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "歌曲名、歌手名、文件夹名或关键词；留空则列出本地音乐库中的全部歌曲。",
                    "default": "",
                },
                "limit": {
                    "type": "integer",
                    "description": "单次返回曲目数量，范围 1 到 20，默认 6（避免列表过长）。",
                    "minimum": 1,
                    "maximum": 20,
                    "default": 6,
                },
                "offset": {
                    "type": "integer",
                    "description": "分页起始偏移量，默认 0；用户想看“下一批/更多歌曲”时可递增。",
                    "minimum": 0,
                    "default": 0,
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
}

PLAY_MUSIC_SPEC = {
    "type": "function",
    "function": {
        "name": "play_music",
        "description": (
            "在对话气泡内的音乐卡片中立即播放本地音乐文件夹里的一首歌曲。"
            "可传入 search_music 返回的 track_id，或传歌名/歌手关键词；"
            "若用户说“来首音乐”“随便放一首”“换一首”“换首歌”“切歌”“再来一首”，直接调用本工具并将 query 留空，"
            "系统会自动避开本会话刚播放过的曲目随机切换新歌，切勿同时叠加调用 control_player。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "本地曲库中的歌名、歌手名或关键词；随机播放或“换一首/切歌”时请留空。",
                },
                "track_id": {
                    "type": "string",
                    "description": "search_music 返回的 16 位曲目编号，优先精确匹配。",
                },
                "append": {
                    "type": "boolean",
                    "description": "设为 true 时仅加入当前歌单队列，不打断正在播放的歌曲；默认 false 立即播放。",
                    "default": False,
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
}

CREATE_PLAYLIST_SPEC = {
    "type": "function",
    "function": {
        "name": "create_playlist",
        "description": (
            "从本地音乐文件夹中筛选多首歌曲组成歌单卡片并在气泡内连续播放。"
            "若 queries 留空，则直接将本地曲库中的歌曲整理为歌单。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "歌单标题，例如“本地精选”“深夜专注”。",
                },
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选的歌名或歌手关键词列表，每条从本地曲库匹配一首；留空则收录本地曲库歌曲。",
                    "maxItems": 20,
                },
                "autoplay": {
                    "type": "boolean",
                    "description": "生成歌单后是否自动播放第一首，默认 true。",
                    "default": True,
                },
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
}

CONTROL_PLAYER_SPEC = {
    "type": "function",
    "function": {
        "name": "control_player",
        "description": (
            "控制当前正在播放的气泡音乐卡片状态：暂停（pause）、继续播放（resume）、停止（stop），"
            "或在已创建的歌单列表内切到下一首（next）/上一首（prev）。"
            "注意：单曲播放时若用户说“换一首/切歌/再来一首”，请直接调用 play_music 随机切换新歌，不要同时调用 control_player 与 play_music。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["pause", "resume", "next", "prev", "stop"],
                    "description": "要执行的播放器控制动作。",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}
