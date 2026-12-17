// SSE-клиент к Python-API (web/app.py). Бэк отдаёт кадры `data: {json}\n\n`
// с полем type ∈ {meta, token, scope_review, done, error}.

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export type Source = { page_title: string; url: string; page_id: string };

export type SSEEvent =
  | { type: "meta"; thread_id: string; route: string }
  | { type: "token"; text: string }
  | { type: "scope_review"; thread_id: string; draft: string }
  | {
      type: "done";
      route: string;
      attempts: number;
      sources: Source[];
      answer: string;
    }
  | { type: "error"; message: string };

async function* readSSE(res: Response): AsyncGenerator<SSEEvent> {
  if (!res.body) throw new Error("Пустой ответ сервера");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const line = frame.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      try {
        yield JSON.parse(line.slice(5).trim()) as SSEEvent;
      } catch {
        /* пропускаем битый кадр */
      }
    }
  }
}

export async function* streamAsk(
  question: string,
  image: File | null,
): AsyncGenerator<SSEEvent> {
  const fd = new FormData();
  fd.append("question", question);
  if (image) fd.append("image", image);
  const res = await fetch(`${API_BASE}/api/ask`, { method: "POST", body: fd });
  if (!res.ok) throw new Error(`API ${res.status}`);
  yield* readSSE(res);
}

export async function* streamResume(
  threadId: string,
  decision: string,
): AsyncGenerator<SSEEvent> {
  const res = await fetch(`${API_BASE}/api/scope/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ thread_id: threadId, decision }),
  });
  if (!res.ok) throw new Error(`API ${res.status}`);
  yield* readSSE(res);
}

export async function fetchHealth(): Promise<{
  answer_model: string;
  retrieval_mode: string;
} | null> {
  try {
    const res = await fetch(`${API_BASE}/api/health`, { cache: "no-store" });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}
