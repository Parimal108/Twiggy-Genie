export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

/**
 * Shared fetch()-based SSE reader supporting POST/GET, HttpOnly cookies,
 * AbortController cancellation, and partial chunk buffering (zero ?token= query leaks).
 */
export async function streamSse(
  url: string,
  options: RequestInit,
  onEvent: (ev: SseEvent) => void
): Promise<void> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("Accept", "text/event-stream");

  const res = await fetch(url, {
    ...options,
    headers,
    credentials: "include",
  });

  if (!res.ok) {
    let message = `Stream request failed (${res.status})`;
    try {
      const errBody = (await res.json()) as { error?: { message?: string } };
      if (errBody.error?.message) message = errBody.error.message;
    } catch {
      // keep default message
    }
    throw new Error(message);
  }

  const reader = res.body?.getReader();
  if (!reader) {
    throw new Error("Streaming response body is unavailable.");
  }

  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushBlock = (block: string): void => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(":") || rawLine.startsWith("retry:")) continue;
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawData) as Record<string, unknown>;
      onEvent({ event: eventName, data: parsed });
    } catch {
      onEvent({ event: eventName, data: { raw: rawData } });
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let separatorIdx = buffer.search(/\r?\n\r?\n/);
    while (separatorIdx !== -1) {
      const match = buffer.slice(separatorIdx).match(/^\r?\n\r?\n/);
      const sepLen = match ? match[0].length : 2;
      const block = buffer.slice(0, separatorIdx);
      buffer = buffer.slice(separatorIdx + sepLen);
      if (block.trim()) flushBlock(block);
      separatorIdx = buffer.search(/\r?\n\r?\n/);
    }
  }
  if (buffer.trim()) {
    flushBlock(buffer);
  }
}
