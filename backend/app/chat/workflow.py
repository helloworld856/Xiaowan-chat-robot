"""ReAct 工具调用循环、流式事件输出与单轮结果落库。"""
import json
from collections.abc import Callable
from time import time

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from app.accounts.preferences import EmotionMode
from app.chat.emotions import EmotionPrefix, emotion_prompt
from app.chat.memory import (
    ConversationMemory,
    create_conversation_with_turn,
    derive_conversation_title,
)
from app.chat.progress import ChatCancelled, check_cancelled
from app.chat.usage import UsageMeter
from app.config.system_config import ChatConfig
from app.llm.output_parser import (
    VisibleStreamFilter,
    model_text,
    replace_invalid_unicode,
)
from app.llm.token_counter import count_tokens
from app.logger.account_logging import logger
from app.persona.loader import persona
from app.tools.access import current_enabled
from app.tools.music_tool import (
    apply_music_output,
    bind_music_turn_context,
    extract_music_turn_context,
    is_random_play,
    parse_music_payload,
)
from app.tools.registry import CHAT_TOOLS, is_builtin_tool


DEFAULT_COMPRESSION_TOKENS = ChatConfig().history_compression_tokens
DEFAULT_REPLY = '抱歉，本轮未能生成有效内容，请调整描述后再试一次。'
MAX_TOOL_ROUNDS = 6
MAX_TOOL_DISPLAY_CHARS = 8000
MAX_TOOL_CONTEXT_CHARS = 8000


def get_total_tokens(message) -> int:
    metadata = getattr(message, 'response_metadata', None)
    legacy_usage = metadata.get('token_usage') if isinstance(metadata, dict) else None
    for usage in (getattr(message, 'usage_metadata', None), legacy_usage):
        if isinstance(usage, dict):
            tokens = usage.get('total_tokens')
            if type(tokens) is int and tokens >= 0:
                return tokens
    return 0


def _summarize_tool_only_parts(tool_parts: list[dict]) -> str:
    summaries: list[str] = []
    for part in tool_parts:
        raw_output = str(part.get('output') or '')
        parsed = parse_music_payload(raw_output)
        if parsed is not None:
            msg = str(parsed.get('message') or '').split('（前端', 1)[0].strip()
            if msg:
                summaries.append(msg)
                continue
        name = str(part.get('name') or 'tool')
        summaries.append(f'已完成 {name}')
    return '；'.join(summaries) if summaries else '已完成工具操作。'


def _estimate_turn_tokens(turn: dict) -> int:
    segments = [turn['user']]
    answer = turn.get('answer') or ''
    if answer.strip():
        segments.append(answer)
    else:
        for part in turn.get('parts', ()):
            if isinstance(part, dict) and part.get('type') == 'tool':
                segments.append(_tool_context_output(str(part.get('output') or '')))
    return count_tokens('\n'.join(segments)) + 4


def _estimate_context_tokens(memory: ConversationMemory) -> int:
    # 已保存的轮次不会原地编辑。分词结果仅随对应会话缓存保留，不写入历史记录。
    total = 0
    if memory.abstract_cache:
        if memory.abstract_tokens is None:
            memory.abstract_tokens = count_tokens(memory.abstract_cache)
        total = memory.abstract_tokens
    for turn in memory.history_cache:
        idx = turn['turn_index']
        if idx not in memory.token_counts:
            memory.token_counts[idx] = _estimate_turn_tokens(turn)
        total += memory.token_counts[idx]
    return total


def _append_history_turn_messages(messages: list, turn: dict) -> None:
    messages.append(HumanMessage(content=turn['user']))
    answer = turn.get('answer') or ''
    tool_parts = [
        part for part in turn.get('parts', ())
        if isinstance(part, dict) and part.get('type') == 'tool'
    ]
    if not answer.strip() and tool_parts:
        turn_idx = turn.get('turn_index', 0)
        normalized_calls = []
        openai_raw_calls = []
        tool_messages = []
        for index, part in enumerate(tool_parts):
            raw_id = str(part.get('id') or f'tool_{index}')
            call_id = f'h{turn_idx}_{raw_id}'[:128]
            tool_name = str(part.get('name') or 'unknown_tool')
            raw_args = part.get('args')
            tool_args = raw_args if isinstance(raw_args, dict) else {}
            output = _tool_context_output(str(part.get('output') or ''))
            normalized_calls.append({'id': call_id, 'name': tool_name, 'args': tool_args, 'type': 'tool_call'})
            openai_raw_calls.append({
                'id': call_id,
                'type': 'function',
                'function': {
                    'name': tool_name,
                    'arguments': json.dumps(tool_args, ensure_ascii=False),
                },
            })
            tool_messages.append(ToolMessage(content=output, tool_call_id=call_id, name=tool_name))
        messages.append(AIMessage(
            content='',
            tool_calls=normalized_calls,
            additional_kwargs={'tool_calls': openai_raw_calls},
        ))
        messages.extend(tool_messages)
        messages.append(AIMessage(content=_summarize_tool_only_parts(tool_parts)))
        return

    messages.append(AIMessage(content=answer))


def _build_messages(user_input: str, memory: ConversationMemory | None, emotion_mode: EmotionMode = 'off') -> list:
    system_prompt = persona.SYSTEM_PROMPT
    if memory is not None and memory.abstract_cache:
        system_prompt = f'{system_prompt}\n\n【当前会话早期摘要】\n{memory.abstract_cache}'
    system_prompt += emotion_prompt(emotion_mode, memory.history_cache if memory is not None else [])
    messages: list = [SystemMessage(content=system_prompt)]
    if memory is not None:
        for turn in memory.history_cache:
            _append_history_turn_messages(messages, turn)
    messages.append(HumanMessage(content=user_input))
    return messages


def _iter_completed_tool_outputs(memory: ConversationMemory | None):
    if memory is not None:
        for hist_turn in memory.history_cache:
            for part in hist_turn.get('parts', ()):
                if isinstance(part, dict) and part.get('type') == 'tool' and part.get('status') == 'ok':
                    output = part.get('output')
                    if isinstance(output, str) and output:
                        yield output


def _normalize_tool_args(raw_args) -> tuple[dict, bool]:
    if raw_args is None:
        return {}, True
    if isinstance(raw_args, dict):
        return raw_args, True
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return {}, True
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed, True
        except ValueError:
            pass
    return {}, False


def _tool_context_output(raw_output: str) -> str:
    music = parse_music_payload(raw_output)
    if music is None:
        return raw_output[:MAX_TOOL_CONTEXT_CHARS]

    # 完整卡片留给前端。模型需要按顺序点播的编号和歌名，无需重复的播放器曲目列表。
    summary = {
        '_xiaowan_music': True,
        'kind': music['kind'],
        'message': str(music.get('message') or '').split('（前端', 1)[0][:200],
    }
    if isinstance(music.get('total'), int):
        summary['total'] = music['total']
    command = music.get('player_command')
    if isinstance(command, dict):
        summary['action'] = str(command.get('action') or '')[:32]
        if 'autoplay' in command:
            summary['autoplay'] = bool(command['autoplay'])
    tracks = music.get('tracks')
    if isinstance(tracks, list):
        summary['tracks'] = [
            {
                'id': str(track.get('id') or '')[:16],
                'title': str(track.get('title') or '')[:80],
                'artist': str(track.get('artist') or '')[:40],
            }
            for track in tracks if isinstance(track, dict)
        ]
    output = json.dumps(summary, ensure_ascii=False, separators=(',', ':'))
    if len(output) > MAX_TOOL_CONTEXT_CHARS:
        # 文件名含大量需转义的字符时，仍须返回完整 JSON，并保留点播编号。
        summary['tracks'] = [{'id': track['id']} for track in summary.get('tracks', ())]
        output = json.dumps(summary, ensure_ascii=False, separators=(',', ':'))
    return output


def run_agent_turn(
    user_input: str,
    memory: ConversationMemory | None,
    agents,
    *,
    connection=None,
    user_id: int | None = None,
    emit: Callable[[str, dict], None] | None = None,
    before_commit: Callable[[], None] | None = None,
    compression_tokens: int = DEFAULT_COMPRESSION_TOKENS,
    tools=None,
    meter: UsageMeter | None = None,
    emotion_mode: EmotionMode = 'off',
) -> dict:
    check_cancelled()
    start_time = time()
    summary_model, agent_model = agents
    cleaned_input = replace_invalid_unicode(user_input)

    if memory is not None:
        memory.refresh_if_needed()
        if memory.has_older_history or _estimate_context_tokens(memory) > compression_tokens:
            if meter is None:
                memory.compress_history(summary_model)
            else:
                memory.compress_history(summary_model, meter=meter)
            check_cancelled()

    messages = _build_messages(cleaned_input, memory, emotion_mode)
    system_prompt = messages[0].content
    enabled = None
    available_tools = CHAT_TOOLS if tools is None else tools
    all_tool_map = {tool.name: tool for tool in available_tools}
    tool_map = dict(all_tool_map)

    parts: list[dict] = []
    answer_chunks: list[str] = []
    emotion = None
    total_tokens = 0
    tool_call_count = 0
    music_ctx = None

    def append_text(delta: str) -> None:
        if not delta:
            return
        answer_chunks.append(delta)
        if parts and parts[-1]['type'] == 'text':
            parts[-1]['text'] += delta
        else:
            parts.append({'type': 'text', 'text': delta})
        if emit is not None:
            emit('token', {'text': delta})

    def invoke_step(model, step_messages) -> tuple[object, str]:
        if meter is not None:
            meter.check_access()
        step_chunks: list[str] = []
        stream_filter = VisibleStreamFilter()
        prefix = EmotionPrefix() if emotion_mode != 'off' else None

        def write_step(text: str, *, final: bool = False) -> None:
            nonlocal emotion
            if prefix is not None:
                text = prefix.push(text, final=final)
            if not text:
                return
            # 工具前的空标记不决定表情。只在真正有正文时通知前端，每轮至多一次。
            if prefix is not None and prefix.emotion and emotion is None and text.strip():
                emotion = prefix.emotion
                if emit is not None:
                    emit('emotion', {'emotion': emotion})
            step_chunks.append(text)
            append_text(text)

        if hasattr(model, 'stream'):
            accumulated = None
            try:
                for chunk in model.stream(step_messages):
                    accumulated = chunk if accumulated is None else accumulated + chunk
                    check_cancelled()
                    write_step(stream_filter.push(getattr(chunk, 'content', '')))
            finally:
                if meter is not None and accumulated is not None:
                    meter.record(step_messages, accumulated)
            write_step(stream_filter.finish(), final=True)
            return accumulated, ''.join(step_chunks)

        response = model.invoke(step_messages)
        if meter is not None:
            meter.record(step_messages, response)
        check_cancelled()
        ai_message = (
            response['messages'][-1]
            if isinstance(response, dict) and response.get('messages')
            else response
        )
        write_step(model_text(getattr(ai_message, 'content', '')), final=True)
        return ai_message, ''.join(step_chunks)

    exhausted_tools = True
    for step in range(MAX_TOOL_ROUNDS):
        check_cancelled()
        # 工具偏好在生成期间也可能改变。只为当前对话重新绑定，缓存的模型和连接保持不变。
        latest = current_enabled()
        if latest != enabled:
            enabled = latest
            selected = [tool for tool in available_tools if is_builtin_tool(tool) or enabled is None or tool.name in enabled]
            tool_map = {tool.name: tool for tool in selected}
            base = getattr(agents[1], 'bound', agents[1])
            agent_model = base.bind_tools(selected) if selected and hasattr(base, 'bind_tools') else base
            allowed = '、'.join(tool_map) or '无'
            messages[0] = SystemMessage(content=f'{system_prompt}\n\n当前允许使用的工具：{allowed}。请遵守当前权限。')
        ai_message, step_visible_text = invoke_step(agent_model, messages)
        if ai_message is not None:
            total_tokens += get_total_tokens(ai_message)

        raw_calls = getattr(ai_message, 'tool_calls', None) if ai_message is not None else None
        raw_invalid = getattr(ai_message, 'invalid_tool_calls', None) if ai_message is not None else None
        tool_calls = list(raw_calls) if isinstance(raw_calls, (list, tuple)) else []
        invalid_calls = list(raw_invalid) if isinstance(raw_invalid, (list, tuple)) else []
        if not tool_calls and not invalid_calls:
            exhausted_tools = False
            break

        normalized_calls = []
        openai_raw_calls = []
        pending_executions = []
        parsed_valid_calls = []

        for index, call in enumerate(tool_calls):
            call_dict = call if isinstance(call, dict) else {
                'id': getattr(call, 'id', None),
                'name': getattr(call, 'name', ''),
                'args': getattr(call, 'args', {}),
            }
            call_id = str(call_dict.get('id') or f'tool_{step}_{index}')[:128]
            tool_name = str(call_dict.get('name') or '')
            tool_args, args_valid = _normalize_tool_args(call_dict.get('args'))
            parsed_valid_calls.append((call_id, tool_name, tool_args, args_valid))

        if music_ctx is None and any(
            name in tool_map and name in ('control_player', 'play_music', 'create_playlist')
            for _, name, _, _ in parsed_valid_calls
        ):
            music_ctx = extract_music_turn_context(_iter_completed_tool_outputs(memory))
        # 模型有时同时发出随机点播和切歌指令。有队列时只保留切歌，避免随机点播覆盖队列。
        if music_ctx and music_ctx.has_active_playlist and any(
            name in tool_map and name == 'control_player' and valid and args.get('action') in ('next', 'prev')
            for _, name, args, valid in parsed_valid_calls
        ):
            parsed_valid_calls = [
                entry for entry in parsed_valid_calls
                if not (entry[1] == 'play_music' and entry[3] and is_random_play(entry[2]))
            ]

        # 当同一轮并行调用了立即播放的新曲目/歌单时，剔除冗余的切歌/停止/恢复指令，
        # 避免双重触发播放器控制并破坏纯音乐卡片直出早退。
        has_immediate_music_play = any(
            name in tool_map and args_valid and (
                name == 'play_music'
                or (name == 'create_playlist' and args.get('autoplay', True) is not False)
            )
            for _, name, args, args_valid in parsed_valid_calls
        )
        if has_immediate_music_play:
            parsed_valid_calls = [
                entry for entry in parsed_valid_calls
                if not (entry[1] == 'control_player' and entry[3] and entry[2].get('action') != 'pause')
            ]

        for call_id, tool_name, tool_args, args_valid in parsed_valid_calls:
            normalized_calls.append({'id': call_id, 'name': tool_name, 'args': tool_args, 'type': 'tool_call'})
            openai_raw_calls.append({
                'id': call_id,
                'type': 'function',
                'function': {
                    'name': tool_name,
                    'arguments': json.dumps(tool_args, ensure_ascii=False),
                },
            })
            pending_executions.append((call_id, tool_name, tool_args, None if args_valid else '工具参数 JSON 格式无效'))

        offset = len(pending_executions)
        for index, bad in enumerate(invalid_calls):
            bad_dict = bad if isinstance(bad, dict) else {
                'id': getattr(bad, 'id', None),
                'name': getattr(bad, 'name', ''),
                'args': getattr(bad, 'args', ''),
                'error': getattr(bad, 'error', ''),
            }
            call_id = str(bad_dict.get('id') or f'tool_{step}_{offset + index}')[:128]
            tool_name = str(bad_dict.get('name') or 'unknown_tool')
            normalized_calls.append({'id': call_id, 'name': tool_name, 'args': {}, 'type': 'tool_call'})
            openai_raw_calls.append({
                'id': call_id,
                'type': 'function',
                'function': {'name': tool_name, 'arguments': '{}'},
            })
            pending_executions.append((call_id, tool_name, {}, '工具参数 JSON 解析失败，请按参数规格重新调用'))

        # 同时写入标准 tool_calls 与 additional_kwargs['tool_calls']，兼容 OpenAI 与通义 DashScope 适配器。
        # content 仅保留剥离 <think> 后的可见文本，避免将推理块回传给后续轮次。
        messages.append(AIMessage(
            content=step_visible_text,
            tool_calls=normalized_calls,
            additional_kwargs={'tool_calls': openai_raw_calls},
        ))

        all_music_cards = bool(pending_executions)
        for call_id, tool_name, tool_args, parse_error in pending_executions:
            check_cancelled()
            tool_call_count += 1
            tool_part = {
                'type': 'tool',
                'id': call_id,
                'name': tool_name,
                'args': tool_args,
                'status': 'running',
                'output': '',
            }
            parts.append(tool_part)
            if emit is not None:
                emit('tool_start', {'id': call_id, 'name': tool_name, 'args': tool_args})

            if parse_error is not None:
                status = 'error'
                raw_output = parse_error
            else:
                tool = tool_map.get(tool_name)
                if enabled is not None and tool_name not in enabled and not is_builtin_tool(all_tool_map.get(tool_name)):
                    status = 'error'
                    raw_output = f'工具已停用，请勿再次调用 {tool_name}'
                elif tool is None:
                    status = 'error'
                    raw_output = f'未找到工具：{tool_name}'
                else:
                    try:
                        with bind_music_turn_context(music_ctx):
                            raw_result = tool.invoke(tool_args)
                        status = 'ok'
                        raw_output = (
                            raw_result if isinstance(raw_result, str)
                            else json.dumps(raw_result, ensure_ascii=False)
                        )
                    except ChatCancelled:
                        raise
                    except Exception as error:
                        logger.warning('tool invoke failed tool=%s error=%s', tool_name, type(error).__name__)
                        status = 'error'
                        raw_output = f'工具执行失败：{error}'

            check_cancelled()
            raw_output = replace_invalid_unicode(raw_output)
            music = parse_music_payload(raw_output) if status == 'ok' else None
            if music is not None and music_ctx is not None:
                music_ctx = apply_music_output(music_ctx, music)
            display_output = raw_output if music is not None else raw_output[:MAX_TOOL_DISPLAY_CHARS]
            context_output = _tool_context_output(raw_output)
            tool_part['status'] = status
            tool_part['output'] = display_output
            if emit is not None:
                emit('tool_end', {
                    'id': call_id,
                    'name': tool_name,
                    'status': status,
                    'output': display_output,
                })
                command = music.get('player_command') if music else None
                if isinstance(command, dict) and isinstance(command.get('action'), str):
                    emit('music_action', command)
            tracks = music.get('tracks') if music else None
            if not isinstance(tracks, list) or not tracks:
                all_music_cards = False
            messages.append(ToolMessage(content=context_output, tool_call_id=call_id, name=tool_name))

        if all_music_cards:
            exhausted_tools = False
            break

    if exhausted_tools:
        check_cancelled()
        final_prompt = messages + [HumanMessage(content='工具调用次数已达上限，请基于已有结果直接给出最终答复。')]
        final_message, _ = invoke_step(summary_model, final_prompt)
        if final_message is not None:
            total_tokens += get_total_tokens(final_message)

    answer = ''.join(answer_chunks)
    if not answer.strip() and not any(part['type'] == 'tool' for part in parts):
        logger.warning('Agent 回复为空，使用兜底回复')
        append_text(DEFAULT_REPLY)
        answer = DEFAULT_REPLY

    if before_commit is not None:
        before_commit()
    else:
        check_cancelled()

    created_at = int(time() * 1000)
    turn_index = memory.next_turn_index if memory is not None else 0
    turn = {
        'turn_index': turn_index,
        'user': cleaned_input,
        'answer': answer,
        'parts': parts,
        'created_at': created_at,
    }
    if emotion:
        turn['emotion'] = emotion

    saved = False
    conversation = None
    active_memory = memory
    if memory is not None:
        saved, conversation = memory.record_turn(turn)
    elif connection is not None and user_id is not None:
        title = derive_conversation_title(cleaned_input)
        saved, conversation, active_memory = create_conversation_with_turn(
            connection, user_id, title, turn,
        )

    conv_label = conversation['id'] if conversation is not None else (
        memory.conversation_id if memory is not None else 'new'
    )
    logger.info(
        '会话 %s 第 %d 轮：工具 %d 次，Token %s，耗时 %.2f 秒，保存%s',
        conv_label, turn_index + 1, tool_call_count,
        total_tokens or '未返回', time() - start_time,
        '成功' if saved else '失败',
    )
    return {
        'saved': saved,
        'conversation': conversation,
        'turn': turn,
        'memory': active_memory,
        'total_tokens': total_tokens,
    }
