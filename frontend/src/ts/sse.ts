export interface SSEFrame {
    event: string;
    data: string;
}

// 增量解析 SSE 文本帧，兼容跨分块拆分、\r\n、多行 data 与心跳注释行。
export function createSSEParser(onFrame: (frame: SSEFrame) => void) {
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
        onFrame(frame);
    }

    function processLine(line: string) {
        if (line === '') {
            dispatch();
            return;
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
            processLine(line);
        }
    }

    return {feed};
}

export async function readSSEStream(
    stream: ReadableStream<Uint8Array>,
    onFrame: (frame: SSEFrame) => void,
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
            if (value) {
                parser.feed(decoder.decode(value, {stream: true}), false);
            }
        }
    } finally {
        if (!completed) {
            await reader.cancel().catch(() => {});
        }
        reader.releaseLock();
    }
}
