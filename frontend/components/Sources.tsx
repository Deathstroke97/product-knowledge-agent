"use client";

import { useState } from "react";
import type { Source } from "@/lib/api";

// Карточки источников (page_title + ссылка на Confluence). Сворачиваемо.
export default function Sources({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState(true);
  if (!sources?.length) return null;

  return (
    <div className="mt-3 border-t border-neutral-200/70 pt-2 dark:border-neutral-800">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1 text-xs font-medium text-neutral-500 transition hover:text-neutral-700 dark:hover:text-neutral-300"
      >
        <svg
          width="12"
          height="12"
          viewBox="0 0 24 24"
          fill="none"
          className={`transition-transform ${open ? "rotate-90" : ""}`}
        >
          <path
            d="M9 6l6 6-6 6"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        Источники · {sources.length}
      </button>

      {open && (
        <div className="mt-2 flex flex-col gap-1.5">
          {sources.map((s) => (
            <a
              key={`${s.page_id}-${s.url}`}
              href={s.url}
              target="_blank"
              rel="noopener noreferrer"
              className="group flex items-start gap-2 rounded-lg border border-neutral-200 bg-white px-3 py-2 text-xs transition hover:border-brand-300 hover:bg-brand-50/40 dark:border-neutral-800 dark:bg-neutral-900 dark:hover:border-brand-700/50 dark:hover:bg-neutral-800/60"
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                className="mt-0.5 shrink-0 text-neutral-400 group-hover:text-brand-500"
              >
                <path
                  d="M14 5h5v5M19 5l-9 9M11 5H6a1 1 0 00-1 1v12a1 1 0 001 1h12a1 1 0 001-1v-5"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span className="text-neutral-700 group-hover:text-brand-700 dark:text-neutral-200 dark:group-hover:text-brand-100">
                {s.page_title}
              </span>
            </a>
          ))}
        </div>
      )}
    </div>
  );
}
