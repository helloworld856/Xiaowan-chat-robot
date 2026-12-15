# 小晚智能 Agent 助手

版本 `1.0.0`。小晚是支持多账号的实用型智能 Agent 应用。前端使用 Vue 3、TypeScript 和 Vite，后端使用 FastAPI、LangChain / LangGraph 和 MySQL，通过外部 API 调用 DeepSeek、通义千问或兼容 OpenAI 接口的模型。每个账号拥有独立的多会话工作台，支持流式输出、ReAct 多步工具调用与可视化步骤卡片，单会话历史过长时自动将早期轮次压缩为上下文摘要。

## 主要功能

- 基于 ReAct 循环执行多步工具调用与结果推理，实时通过 SSE 流式输出过程与结论
- 助手回复支持 Markdown 富文本、表格、代码语法高亮与一键复制代码，工具调用参数与结果以可折叠卡片展示
- 左侧多会话管理：支持新建对话、按标题筛选、切换会话、重命名、删除单个会话及一键清空全部会话
- 管理员和普通账号可分别配置自己的 DeepSeek、通义或自定义兼容模型
- 支持默认白、三套彩色主题和晚风夜色深色主题，助手身份与系统提示词通过 `backend/app/persona/persona.json` 修改
- 支持消息时间分隔条、单条复制、引用追问。切换会话时分别保留草稿和引用，刷新页面或退出账号后清除
- 计算器支持数学表达式与单位换算。账号可以独立设置 Agent 能调用的工具
- 本地音乐支持聊天点播、跨会话迷你播放器和个人歌单。聊天切歌跟随当前播放器队列，单曲时会尝试从曲库换一首
- 按天、模型和账号查看 Token 用量与预估费用。管理员可以查看运行状态、管理账号、设置每日额度与模型单价
- 加载失败或超时会显示提示；对话保存失败时仍显示回复并告知未保存

## 项目结构

```text
小晚/
├── backend/
│   ├── run_serve.py                # 后端启动入口
│   ├── app/
│   │   ├── main.py                 # 创建应用并托管前端构建产物
│   │   ├── application.py          # 装配路由、账号服务和启动流程
│   │   ├── config/                 # 路径常量与全局配置校验/迁移
│   │   ├── logger/                 # 系统日志与按账号隔离轮转日志
│   │   ├── database/               # MySQL 连接池和表结构初始化
│   │   ├── accounts/               # 账号、会话、个人目录、个人资料与偏好
│   │   ├── persona/                # 助手身份与系统提示词配置
│   │   ├── tools/                  # Agent 工具规格、实现与注册表
│   │   ├── llm/                    # 厂商目录、模型配置、连接验证、分词器与模型工厂
│   │   ├── chat/                   # 并发调度、ReAct 工具循环、流式输出与多会话摘要记忆
│   │   ├── api/                    # HTTP 路由、认证中间件和静态资源缓存策略
│   │   └── utils/                  # 安全文件检查、原子写入与 JSONC 解析工具
│   ├── tests/                      # 后端测试
│   └── .env.example                # 运行环境变量模板
├── frontend/
│   ├── index.html                  # 前端页面入口
│   ├── src/main.ts                 # Vue 应用入口
│   ├── src/components/             # 聊天、登录、设置和个人资料组件
│   ├── src/composables/            # 会话和聊天状态
│   ├── src/ts/                     # API 客户端、类型和共享工具
│   ├── src/styles/                 # 页面样式和主题
│   ├── public/                     # 头像、网站图标等静态资源
│   ├── tests/                      # 前端测试
│   └── vite.config.mts             # Vite 构建和开发代理配置
├── requirements.in                # Python 直接依赖
└── requirements.txt               # Python 依赖锁，供本地、CI 和部署安装
```

实际运行凭据 `backend/.env`、账号目录 `backend/user_data/`，以及生成的系统日志 `backend/app.log` 和前端产物 `frontend/dist/` 由各环境自行维护；全局配置 `backend/app/config/system_config.json` 与人设 `backend/app/persona/persona.json` 随仓库维护。部署文件 `deploy/`、部署手册 `docs/DEPLOY.md` 和配置说明 `docs/CONFIG.md` 在本地工作区维护（不随 Git 提交）。

## 环境要求

- Python 3.10+
- Node.js 20.x（至少 20.19）或 22.12 及以上，以及 npm
- MySQL 8+
- DeepSeek 或通义千问 API Key

## 安装与配置

先安装并启动 MySQL，再在项目根目录执行：

```bash
python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
```

修改 Python 依赖时，编辑 `requirements.in`，再运行 `uv pip compile --universal --python-version 3.10 --no-annotate requirements.in -o requirements.txt` 生成锁文件。升级整个锁文件时加 `--upgrade`。部署根据 `requirements.txt` 的变化重新安装依赖。

首次运行需要构建一次：后端启动时会检查 `frontend/dist`，即使使用Vite开发也需要该目录。构建产物不随仓库提交。

首次安装时复制 `backend/.env.example` 为 `backend/.env`，填写 `MYSQL_PASSWORD` 和管理员初始密码。`backend/app/config/system_config.json` 缺失时会在后端首次启动时自动生成（自带默认值与 `//` 中文行注释说明）；如需修改 MySQL 地址、用户名、库名或其他规则，编辑 `backend/app/config/system_config.json` 后重启后端生效。后端启动时会创建数据库和所需表，登录后可在网页设置中保存模型和 API Key。

已有部署升级时，保留原来的 `backend/app/config/system_config.json`、`backend/.env` 和 `backend/user_data/`。首次启动会给旧版纯 JSON 全局配置补齐默认项和字段说明。MySQL 密码会迁移到 `.env` 的 `MYSQL_PASSWORD`，并从旧全局配置移除。已经设置的 `MYSQL_PASSWORD` 优先。如果全局配置尚未创建，旧 `.env` 中的并发参数仍可迁入。

如果服务器已有自定义的 `backend/settings.json`，更新前请保留一份本地副本供迁移。这个文件由 Git 忽略，启动时仍可读取。旧管理员模型会迁入 `.env` 的 `ADMIN_PROVIDERS`，新安装从全局配置读取默认模型。

`auth` 管理会话有效期、密码长度和认证限流，`profile` 管理昵称长度，`defaults` 设定新账号的初始主题、聊天字号、快捷键和头像。`chat` 管理并发、消息长度、历史压缩和启动时的历史清理。`model_runtime` 管理模型连接验证并发，`logging` 管理日志轮转和启动清理。

## 聊天设置

管理员和普通用户都可以在网页设置中查看和更改厂商的 API 基础地址。模型选项来自 `system_config.json`，后端用同一份列表校验测试和保存请求。自定义地址须兼容 OpenAI 聊天接口，并包含所需的 `/v1` 等基础路径。普通用户的自定义地址还须使用公网 HTTPS。清空地址并保存可恢复全局配置中的厂商地址和协议。

管理员可以使用厂商默认地址，以及服务器在 `models.providers.<厂商>.admin_allowed_base_urls` 中批准的完整地址。修改批准列表后重启后端。已有管理员自定义地址也须先经批准，才能在启动时加载。管理员更换地址时须为目标地址填写 API Key。

“测试连接”只验证连接，不保存或切换；“保存并切换”验证成功后保存配置，并更新主 Agent 模型与历史摘要模型。验证或保存失败时保留当前模型。

输入习惯支持多行输入与 Enter / Ctrl+Enter 发送；Shift+Enter 始终换行，中文输入法确认文字不会触发发送。每条消息最多 8000 个字符。

管理员在 `backend/.env` 的 `ADMIN_PROVIDERS` 中按厂商各保存一条 `base_url`、`model_name` 和 `api_key`。普通用户的 `backend/user_data/<账号目录名>/model.json` 也按厂商保存这三个字段。同厂商在同一地址切换模型时，可以沿用已保存的密钥。更换接口地址时需重新填写该地址的 API Key。旧普通用户文件在首次读取时迁移。真实配置文件由 Git 忽略。

在“设置 → 偏好”中修改主题、聊天字号或发送快捷键后，点击“保存偏好”使修改生效。主题支持默认白、海阔天空、夏日海岸、樱雨绵绵和晚风夜色（深色）。聊天字号有小、标准、大三档，对历史消息和新消息都生效。偏好保存到当前账号的 `backend/user_data/<账号目录名>/preferences.json`，刷新、换浏览器和重启后都能恢复。旧偏好文件缺少主题字段时使用默认白，缺少字号字段时使用标准字号。

`POST /chat/stream` 使用 Server-Sent Events（SSE）推送 `start`、`token`、`tool_start`、`tool_end`，以及可选的 `music_action`。收到 `done`、`cancelled` 或 `error` 即结束本轮。新建会话时请求 `conversation_id: null`，首轮成功完成时自动创建会话并生成标题。可选的 `music_state` 仅包含队列长度 `queue_size` 和当前曲目编号 `current_track_id`（空队列为 `null`）。

点击停止会调用 `POST /chat/cancel`。确认取消后恢复原文和引用，本轮不写入聊天历史。已收到的模型输出仍计入用量。若已开始保存，页面继续等待本轮结果，避免将已保存的消息重复填入草稿。

会话管理接口包括 `GET /conversations`（按更新时间降序返回最近 200 条会话）、`GET /conversations/{id}`（读取会话详情及最近 50 轮）、`PATCH /conversations/{id}`（重命名会话标题，1–100 字符）、`DELETE /conversations/{id}`（删除单条会话）和 `DELETE /conversations`（清空当前账号全部会话）。

会话详情中的 `turns` 按时间正序返回，包含文本块与工具调用卡片。当 `has_more` 为 `true` 时，向上滚动或点击“加载更早的消息”即可继续查看。下一页的 `before_turn` 取当前最早一轮的 `turn_index`。例如 `GET /conversations/7?before_turn=100` 返回第 100 号轮次之前的最多 50 轮，不含第 100 号轮次。

推理时每个会话最多向模型传入最近 256 轮未压缩对话原文与更早轮次的累计摘要。超过 `chat.history_compression_tokens` 或存在更早未压缩轮次时，系统按序每次最多将 32 轮早期对话合并进 `conversations.abstract` 并推进摘要游标，同时保留 `conversation_turns` 中的完整历史供界面查阅。

历史 Token 数按轮估算并随会话缓存。账号聊天缓存默认最多保留 128 个账号，个人模型缓存默认最多保留 32 组。空闲 30 分钟后，在后续访问或请求结束时回收。正在使用的缓存会保留到请求完成，繁忙时允许临时超过上限。回收缓存不会删除数据库里的会话记录。

## 背景动效与聊天彩蛋

在「设置 → 偏好 → 背景动效」选择并保存。动效默认关闭，按账号保存。花瓣、浮光、流萤、星光、细雨和飘雪都可以搭配任意主题。开启后仅在背景叠加轻量动效，原主题的底色、聊天气泡、文字和控件配色保持不变。

在输入框单独发送以下指令即可触发彩蛋。彩蛋不需要开启背景动效，也不会调用模型、消耗 Token 或写入聊天记录。带引用的消息仍会正常发送。

| 指令 | 也可以说 | 效果 |
| --- | --- | --- |
| `/烟花` | 小晚，放烟花 | 夜空烟花 |
| `/撒花` | 小晚，撒花 | 花瓣飘落 |
| `/流星雨` | 小晚，来场流星雨 | 流星划过 |
| `/比心` | 小晚，比心 | 花瓣聚成爱心 |

按 Esc 可以提前结束彩蛋。切到后台时背景动效暂停，彩蛋结束。启用系统「减少动态效果」后显示静止的背景粒子和短暂的彩蛋定格画面。

## 工具管理与计算器

打开右上角菜单中的“工具管理”，勾选允许 Agent 调用的工具后保存。未设置过的账号默认启用全部工具。保存后按账号目录下的 `tools.json` 白名单执行，以后增加的新工具须手动开启。文件损坏时暂停工具调用，可在页面重新选择并保存。模型生成期间撤销权限也会在下一次执行工具时生效。

计算器工具 `calculate` 支持分数、四则运算、乘方、平方根、对数和取整等，近似结果会有标记。可以在聊天中说“用计算器算一下 (1/3 + 2/3) × 12”或“把 72 km/h 换算成 m/s”。支持长度、面积、体积、质量、时间、速度、温度和数据大小的同类单位换算。

## 播放器与个人歌单

本地音乐放在 `backend/music/`。搜索、点播、歌单、音频和封面共用曲库索引。根目录修改时间变化后，下次访问会刷新索引。子目录中的文件变动可能需要等待最多 30 秒。直接点播一首歌会替换当前队列，要求加入队列则保留已有歌曲并去重。

播放后，输入框上方的迷你播放器会随你切换会话。打开队列可调整音量、播放模式，或将当前队列保存为歌单。退出账号后清空当前队列。通过菜单中的“我的歌单”可新建、编辑、排序、删除和播放歌单，也可以从聊天中的音乐卡片添加歌曲。

每个账号最多保存 100 张歌单，每张最多 500 首，名称最多 60 字。歌单保存在账号目录下的 `playlists.json`，只记录曲目编号和歌单信息。曲库中缺失的曲目保留原位置，播放时自动跳过。多个页面同时编辑时，保存冲突会提示重新打开歌单。

## 用量统计与管理员控制台

“用量统计”支持今天、近 7 天、30 天和 90 天，按北京时间分日。普通用户只能查看个人用量，管理员可切换单个账号或全部账号。每次聊天模型调用单独计数，包含历史摘要和工具调用后的续答。优先采用模型返回的输入与输出 Token 数，缺失时按可见的请求和响应内容估算并标记。连接测试不计入聊天用量。

管理员在“管理员控制台”可查看本次运行时长、运行中的聊天任务和排队情况，也可停用或恢复普通账号、修改每日 Token 额度、设置模型单价。停用会撤销该账号的登录会话并禁止重新登录。管理员账号不能停用。每日额度默认不限，按账号累计所有模型的输入和输出，在每次模型调用前检查。已开始的调用可以完成并超出额度，达到上限后暂停后续调用，北京时间次日零点恢复。

输入与输出单价分别按人民币元／百万 Token 填写。历史用量按当前单价重新估算，零单价表示免费，未定价模型不计入费用合计。实际收费以模型服务商账单为准。

启动时自动创建 `account_limits`、`token_usage_daily` 和 `model_prices` 三张 MySQL 表。从升级后开始记录用量，不回填旧聊天。用量表仅保存账号、日期、厂商、模型和汇总数字。清空会话或启动清理不会清除额度及用量，注销账号会一并删除该账号的额度和统计。

## 测试

检查命令为 `python -m unittest discover -s backend/tests -v`、`npm --prefix frontend test`、`npm --prefix frontend run typecheck` 和 `npm --prefix frontend run build`。CI 使用独立的 MySQL 8.4 容器运行数据库集成测试。本地运行数据库用例时，将 `XIAOWAN_TEST_MYSQL_PORT` 和 `XIAOWAN_TEST_MYSQL_PASSWORD` 指向 `127.0.0.1` 上的独立测试实例及其 `root` 密码。未配置端口时本地跳过这组用例。

## 账户和启动

打开登录页可用用户名和密码注册普通账号。用户名支持 3–32 个英文字母、数字或下划线，唯一性检查不区分大小写，`admin` 及其大小写变体为保留用户名。注册和设置新密码时使用 6–15 个字符。账户和密码哈希保存在 MySQL。

首次安装或使用空数据库时，在 `backend/.env` 的 `ADMIN_INITIAL_PASSWORD` 填写自己设置的 6–18 字符密码，然后正常启动后端。服务会创建用户名为 `admin` 的账号，并在 MySQL 中保存加盐哈希。确认登录成功后可从 `.env` 移除这一项。已有管理员的部署沿用 MySQL 中的账号和密码，改密在网页的个人资料中完成。

如果旧部署仍有自定义的 `backend/auth_config/profile.json`，升级前可保留本地副本。服务启动时会把它导入尚未创建的管理员资料。

登录 Cookie 默认有效期为 8 小时，可在 `auth.session_ttl_seconds` 修改。刷新页面可恢复登录，后端重启后需重新登录。退出只撤销当前登录，改密码后该账号的所有会话都会失效。同一浏览器配置下的标签页共享 Cookie。

菜单的“个人资料”可以修改昵称和选择六张系统头像，默认使用小猫。注册时创建 `backend/user_data/<用户名>/profile.json`，目录名保留注册时的大小写。纯数字用户名和 Windows 保留设备名的目录加 `~` 前缀，例如 `~123`。后端启动时会把已有账号的数字目录整体改为用户名目录。目标目录已存在时会记录冲突并保留原来的数字目录。头像素材位于 `frontend/public/avatars/system/`。

已认证账号的运行日志写入 `backend/user_data/<账号目录名>/logs/app.log`，以 `[账号 admin]` 这样的用户名标签记录请求结果、每轮聊天的节点执行、回复条数、Token 和耗时。启动、匿名请求、认证审计、全局模型切换和数据库连接池事件写入 `backend/app.log`。日志使用 UTC 时间，访问记录使用路由模板并省略查询参数。系统级告警和错误也写到标准错误，通过 systemd 启动时可在 `journalctl` 查阅。默认每个文件约 2 MB 时轮转，最多保留三份归档，重启时保留归档。

聊天、历史、人设、模型和设置接口均需要登录。开发环境使用下述 Vite 同源代理，生产使用后端托管前端；跨来源写请求会被拒绝。

开发时先启动后端：

```bash
cd backend
python run_serve.py
```

再在另一个终端启动前端：

```bash
cd frontend
npm run dev
```

访问 `http://localhost:5173`。Vite 会将 API 请求代理到 `127.0.0.1:8000`。如果修改了 `backend/app/config/system_config.json` 的 `server.port`，请同步更新 `frontend/vite.config.mts` 的代理端口。

如果只想启动一个服务，先构建前端：

```bash
npm --prefix frontend run build
cd backend
python run_serve.py
```

然后访问 `http://127.0.0.1:8000`。首次打开后，在页面设置中选择模型。

> 默认启动时清空历史对话、摘要和当前日志。需要保留时，可在 `backend/app/config/system_config.json` 中分别关闭 `chat.clear_history_on_startup` 和 `logging.clear_on_startup`。

后端使用单个 Uvicorn worker。每个账号首次发消息时创建自己的 LangGraph 和记忆管理器，不同账号可并行，同一账号逐轮处理。`system_config.json` 的 `chat.concurrency`、`chat.queue_size` 和 `chat.queue_timeout` 控制最多同时执行数、等待名额和排队秒数，默认分别为 4、8、2。排队失败时可以从原消息重试。

使用Vite开发时，前端修改会自动刷新；访问 `8000` 时，修改前端后需重新执行 `npm --prefix frontend run build`（在项目根目录）。修改后端后需重启后端服务。

## 升级已有账号的独立目录

升级已有服务器时，一并备份 MySQL、`backend/user_data/` 和服务端配置。保留现有账号目录的名称。

升级后正常启动后端。新注册账号会自动创建个人文件。已有账号首次读取缺失的偏好文件时，后端会从 MySQL 导入旧快捷键。已有个人文件优先使用。
