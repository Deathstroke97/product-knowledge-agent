"use client";

import { useState } from "react";
import type { ScopeStatus } from "@/lib/types";

// HITL-панель scope-разбора: черновик уже отрендерен выше как текст сообщения,
// здесь — статус и управление (Approve / отправить правки). Цикл revise виден глазами.
export default function ScopeReview({
  status,
  onApprove,
  onRevise,
}: {
  status: ScopeStatus;
  onApprove: () => void;
  onRevise: (feedback: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [feedback, setFeedback] = useState("");

  if (status === "approved") {
    return (
      <div className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none">
          <path
            d="M20 6L9 17l-5-5"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        Принято ревьюером
      </div>
    );
  }

  const working = status === "working";

  return (
    <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/60 p-3 dark:border-amber-500/25 dark:bg-amber-500/5">
      <div className="mb-2 flex items-center gap-2 text-xs font-medium text-amber-700 dark:text-amber-300">
        <span className="relative flex h-2 w-2">
          <span
            className={`absolute inline-flex h-full w-full rounded-full bg-amber-400 ${
              working ? "animate-ping opacity-75" : ""
            }`}
          />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-500" />
        </span>
        {working ? "Пересобираю с учётом правок…" : "Нужно подтверждение (human-in-the-loop)"}
      </div>

      {!editing ? (
        <div className="flex flex-wrap gap-2">
          <button
            disabled={working}
            onClick={onApprove}
            className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-50"
          >
            Принять
          </button>
          <button
            disabled={working}
            onClick={() => setEditing(true)}
            className="rounded-lg border border-neutral-300 bg-white px-3 py-1.5 text-xs font-medium text-neutral-700 transition hover:bg-neutral-50 disabled:opacity-50 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-200 dark:hover:bg-neutral-800"
          >
            Внести правки
          </button>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <textarea
            autoFocus
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            placeholder="Напр.: добавь раздел про тестирование и зависимости от биллинга"
            className="min-h-[64px] w-full resize-y rounded-lg border border-neutral-300 bg-white p-2 text-xs outline-none focus:border-brand-400 dark:border-neutral-700 dark:bg-neutral-900"
          />
          <div className="flex gap-2">
            <button
              disabled={working || !feedback.trim()}
              onClick={() => {
                onRevise(feedback.trim());
                setEditing(false);
                setFeedback("");
              }}
              className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-brand-700 disabled:opacity-50"
            >
              Отправить правки
            </button>
            <button
              onClick={() => setEditing(false)}
              className="rounded-lg px-3 py-1.5 text-xs font-medium text-neutral-500 transition hover:text-neutral-700 dark:hover:text-neutral-300"
            >
              Отмена
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
