from pathlib import Path


# 从文件位置定位部署资源，使启动入口不依赖终端的工作目录。
BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent
SOFTWARE_NAME = "小晚智能 Agent 助手"
VERSION = "1.0.0"
SYSTEM_LOG_PATH = BACKEND_ROOT / 'app.log'
SYSTEM_CONFIG_PATH = BACKEND_ROOT / 'app' / 'config' / 'system_config.json'
PERSONA_FILE_PATH = BACKEND_ROOT / 'app' / 'persona' / 'persona.json'
TOKENIZER_PATH = BACKEND_ROOT / 'app' / 'llm' / 'tokenizer' / 'tokenizer.json'
MUSIC_DIR = BACKEND_ROOT / 'music'
