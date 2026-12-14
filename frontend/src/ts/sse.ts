export interface SSEFrame {
    event: string;
    data: string;
}

// 返回 false 时停止读取，连同一分块中剩余的帧也不再分发。
type FrameHandler = (frame: SSEFrame) => boolean | void;

// 增量解析 SSE 文本帧，兼容跨分块拆分、\r\n、多行 data 与心跳注释行。
export function createSSEParser(onFrame: FrameHandler) {
    let buffer = '';
    let eventName = 'message';
    let dataLines: string[] = [];

    function dispatch() {
        if (dataLines.length === 0) {
            eventName = 'message';
            return;
        }
        const frame: SSEFrame = {
            event: eventName,
            data: dataLines.join('\n'),
        };
        eventName = 'message';
        dataLines = [];
        return onFrame(frame);
    }

    function processLine(line: string) {
        if (line === '') {
            return dispatch();
        }
        if (line.startsWith(':')) return;
        const colon = line.indexOf(':');
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? '' : line.slice(colon + 1);
        if (value.startsWith(' ')) value = value.slice(1);

        if (field === 'event') {
            eventName = value.trim() || 'message';
        } else if (field === 'data') {
            dataLines.push(value);
        }
    }

    function feed(chunk: string, flush = false) {
        if (chunk) buffer += chunk;
        // 若分块末尾恰好是 \r，暂留等待下一分块的 \n，避免把 \r\n 误判为两行。
        const holdTrailingCR = !flush && buffer.endsWith('\r');
        const work = holdTrailingCR ? buffer.slice(0, -1) : buffer;
        const lines = work.split(/\r\n|\r|\n/);
        const remainder = lines.pop() ?? '';
        buffer = holdTrailingCR ? `${remainder}\r` : remainder;
        for (const line of lines) {
            if (processLine(line) === false) return false;
        }
        return true;
    }

    return {feed};
}

export async function readSSEStream(
    stream: ReadableStream<Uint8Array>,
    onFrame: FrameHandler,
): Promise<void> {
    const reader = stream.getReader();
    const decoder = new TextDecoder('utf-8');
    const parser = createSSEParser(onFrame);
    let completed = false;
    try {
        while (true) {
            const {value, done} = await reader.read();
            if (done) {
                parser.feed(decoder.decode(), true);
                completed = true;
                break;
            }
            if (value && !parser.feed(decoder.decode(value, {stream: true}))) break;
        }
    } finally {
        if (!completed) {
            // 终态已送达，网络层的异步清理不应阻塞界面解锁。
            void reader.cancel().catch(() => {});
        }
        reader.releaseLock();
    }
}
