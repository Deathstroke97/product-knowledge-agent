"use client";

import { useEffect, useRef, useState } from "react";
import {
  fetchHealth,
  streamAsk,
  streamResume,
  type SSEEvent,
} from "@/lib/api";
import type { Message } from "@/lib/types";
import Composer from "./Composer";
import MessageBubble from "./MessageBubble";

const EXAMPLES = [
  "Что значит ошибка ES410 при переносе eSIM?",
  "Оцени объём работ и затронутые слои для истории про семейную группу",
  "Что ты умеешь?",
];

export default function Chat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);
  const [health, setHealth] = useState<{
    answer_model: string;
    retrieval_mode: string;
  } | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetchHealth().then(setHealth);
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const update = (id: string, fn: (m: Message) => Message) =>
    setMessages((ms) => ms.map((m) => (m.id === id ? fn(m) : m)));
  const patch = (id: string, p: Partial<Message>) =>
    update(id, (m) => ({ ...m, ...p }));
  const append = (id: string, t: string) =>
    update(id, (m) => ({ ...m, text: m.text + t }));

  async function consume(gen: AsyncGenerator<SSEEvent>, aid: string) {
    try {
      for await (const ev of gen) {
        if (ev.type === "meta") {
          patch(aid, { route: ev.route });
        } else if (ev.type === "token") {
          append(aid, ev.text);
        } else if (ev.type === "scope_review") {
          update(aid, (m) => ({
            ...m,
            streaming: false,
            scope: { threadId: ev.thread_id, status: "review" },
          }));
        } else if (ev.type === "done") {
          update(aid, (m) => ({
            ...m,
            streaming: false,
            route: ev.route || m.route,
            attempts: ev.attempts,
            sources: ev.sources,
            text: m.text || ev.answer,
            scope: m.scope ? { ...m.scope, status: "approved" } : undefined,
          }));
        } else if (ev.type === "error") {
          update(aid, (m) => ({
            ...m,
            streaming: false,
            error: true,
            text: (m.text ? m.text + "\n\n" : "") + "⚠️ " + ev.message,
            scope: m.scope ? { ...m.scope, status: "review" } : undefined,
          }));
        }
      }
    } catch (e) {
      update(aid, (m) => ({
        ...m,
        streaming: false,
        error: true,
        text: (m.text ? m.text + "\n\n" : "") + "⚠️ " + (e as Error).message,
        scope: m.scope ? { ...m.scope, status: "review" } : undefined,
      }));
    } finally {
      update(aid, (m) => ({ ...m, streaming: false }));
    }
  }

  async function send(question: string, image: File | null) {
    if (busy) return;
    const uid = crypto.randomUUID();
    const aid = crypto.randomUUID();
    const imageUrl = image ? URL.createObjectURL(image) : undefined;
    setMessages((ms) => [
      ...ms,
      { id: uid, role: "user", text: question, imageUrl },
      { id: aid, role: "assistant", text: "", streaming: true },
    ]);
    setBusy(true);
    try {
      await consume(streamAsk(question, image), aid);
    } finally {
      setBusy(false);
    }
  }

  async function approve(msg: Message) {
    if (!msg.scope || busy) return;
    setBusy(true);
    update(msg.id, (m) => ({
      ...m,
      streaming: true,
      scope: { ...m.scope!, status: "working" },
    }));
    try {
      await consume(streamResume(msg.scope.threadId, "approve"), msg.id);
    } finally {
      setBusy(false);
    }
  }

  async function revise(msg: Message, feedback: string) {
    if (!msg.scope || busy) return;
    setBusy(true);
    update(msg.id, (m) => ({
      ...m,
      text: "",
      streaming: true,
      scope: { ...m.scope!, status: "working" },
    }));
    try {
      await consume(streamResume(msg.scope.threadId, feedback), msg.id);
    } finally {
      setBusy(false);
    }
  }

  const empty = messages.length === 0;

  return (
    <div className="mx-auto flex h-screen max-w-3xl flex-col px-4">
      {/* header */}
      <header className="flex items-center justify-between border-b border-neutral-200/70 py-3 dark:border-neutral-800">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-brand-700 text-xs font-bold text-white">
            PK
          </div>
          <div>
            <h1 className="text-sm font-semibold leading-tight">
              Product Knowledge Agent
            </h1>
            <p className="text-xs text-neutral-500">
              Как работает продукт — со ссылкой на источник
            </p>
          </div>
        </div>
        {health && (
          <div className="hidden items-center gap-2 text-[11px] text-neutral-400 sm:flex">
            <span className="rounded-full bg-neutral-100 px-2 py-0.5 dark:bg-neutral-800">
              {health.answer_model}
            </span>
            <span className="rounded-full bg-neutral-100 px-2 py-0.5 dark:bg-neutral-800">
              retrieval: {health.retrieval_mode}
            </span>
          </div>
        )}
      </header>

      {/* messages */}
      <main className="flex-1 space-y-5 overflow-y-auto py-6">
        {empty ? (
          <Welcome onPick={(q) => send(q, null)} disabled={busy} />
        ) : (
          messages.map((m) => (
            <MessageBubble
              key={m.id}
              msg={m}
              onApprove={approve}
              onRevise={revise}
            />
          ))
        )}
        <div ref={bottomRef} />
      </main>

      {/* composer */}
      <div className="pb-4 pt-1">
        <Composer disabled={busy} onSend={send} />
        <p className="mt-2 text-center text-[11px] text-neutral-400">
          Объясняю механизм из ТЗ и подсказываю, куда смотреть. Конкретную живую
          транзакцию не диагностирую.
        </p>
      </div>
    </div>
  );
}

function Welcome({
  onPick,
  disabled,
}: {
  onPick: (q: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-5 py-16 text-center">
      <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 to-brand-700 text-lg font-bold text-white shadow-lg shadow-brand-500/20">
        PK
      </div>
      <div>
        <h2 className="text-lg font-semibold">Спросите о продукте</h2>
        <p className="mt-1 max-w-md text-sm text-neutral-500">
          Статусы, коды, переходы, правила, экраны. Можно приложить скриншот —
          его прочитает vision. Для оценки объёма работ запустится scope-разбор с
          вашим подтверждением.
        </p>
      </div>
      <div className="flex flex-col gap-2">
        {EXAMPLES.map((q) => (
          <button
            key={q}
            disabled={disabled}
            onClick={() => onPick(q)}
            className="rounded-xl border border-neutral-200 bg-white px-4 py-2.5 text-left text-sm text-neutral-700 transition hover:border-brand-300 hover:bg-brand-50/50 disabled:opacity-50 dark:border-neutral-800 dark:bg-neutral-900 dark:text-neutral-200 dark:hover:border-brand-700/50 dark:hover:bg-neutral-800/60"
          >
            {q}
          </button>
        ))}
      </div>
    </div>
  );
}
