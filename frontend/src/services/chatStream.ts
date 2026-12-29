import type { ChatStreamEvent } from "../types/api";

const BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export class ChatStreamError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ChatStreamError";
  }
}

/** One SSE block ("event: x\ndata: {...}") -> an event; null for comments or keep-alives. */
export function parseEvent(block: string): ChatStreamEvent | null {
  let name = "";
  let data = "";
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!name || !data) return null;
  return { event: name, data: JSON.parse(data) } as ChatStreamEvent;
}

interface StreamArgs {
  message: string;
  threadId: string | null;
  token: string;
  signal?: AbortSignal;
}

/** POST /chat/stream and call onEvent for every event, in order, as it arrives. */
export async function streamChat(
  { message, threadId, token, signal }: StreamArgs,
  onEvent: (event: ChatStreamEvent) => void,
): Promise<void> {
  const res = await fetch(`${BASE}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(
      threadId ? { message, thread_id: threadId } : { message },
    ),
    signal,
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new ChatStreamError(
      res.status,
      body.detail ?? "The assistant is not available.",
    );
  }

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    // A network chunk can hold half an event, or several: only cut at a blank line.
    let end = buffer.indexOf("\n\n");
    while (end !== -1) {
      const event = parseEvent(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      if (event) onEvent(event);
      end = buffer.indexOf("\n\n");
    }
  }
}
