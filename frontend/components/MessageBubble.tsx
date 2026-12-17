"use client";

import type { Message } from "@/lib/types";
import Markdown from "./Markdown";
import Sources from "./Sources";
import ScopeReview from "./ScopeReview";
import { AttemptsBadge, RouteBadge } from "./badges";

export default function MessageBubble({
  msg,
  onApprove,
  onRevise,
}: {
  msg: Message;
  onApprove: (msg: Message) => void;
  onRevise: (msg: Message, feedback: string) => void;
}) {
  if (msg.role === "user") {
    return (
      <div className="flex animate-fade-in justify-end">
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-brand-600 px-4 py-2.5 text-sm text-white shadow-sm">
          {msg.imageUrl && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={msg.imageUrl}
              alt="скриншот"
              className="mb-2 max-h-44 rounded-lg border border-white/20"
            />
          )}
          <span className="whitespace-pre-wrap">{msg.text}</span>
        </div>
      </div>
    );
  }

  const isScope = !!msg.scope;
  const thinking = msg.streaming && !msg.text;

  return (
    <div className="flex animate-fade-in gap-3">
      <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-brand-700 text-[11px] font-bold text-white">
        PK
      </div>
      <div className="min-w-0 flex-1">
        {(msg.route || msg.attempts) && (
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            {msg.route && <RouteBadge route={msg.route} />}
            {msg.attempts != null && <AttemptsBadge attempts={msg.attempts} />}
          </div>
        )}

        <div
          className={`rounded-2xl rounded-tl-md border px-4 py-3 shadow-sm ${
            msg.error
              ? "border-red-200 bg-red-50 dark:border-red-500/30 dark:bg-red-500/10"
              : isScope
                ? "border-amber-200/70 bg-white dark:border-amber-500/20 dark:bg-neutral-900"
                : "border-neutral-200 bg-white dark:border-neutral-800 dark:bg-neutral-900"
          }`}
        >
          {thinking ? (
            <Thinking />
          ) : (
            <>
              <Markdown>{msg.text || ""}</Markdown>
              {msg.streaming && (
                <span className="ml-0.5 inline-block h-4 w-1.5 translate-y-0.5 animate-blink bg-neutral-400" />
              )}
            </>
          )}

          {isScope && !msg.streaming && (
            <ScopeReview
              status={msg.scope!.status}
              onApprove={() => onApprove(msg)}
              onRevise={(fb) => onRevise(msg, fb)}
            />
          )}

          {!isScope && msg.sources && <Sources sources={msg.sources} />}
        </div>
      </div>
    </div>
  );
}

function Thinking() {
  return (
    <div className="flex items-center gap-1 py-0.5 text-neutral-400">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          className="h-2 w-2 animate-bounce rounded-full bg-neutral-300 dark:bg-neutral-600"
          style={{ animationDelay: `${i * 0.15}s` }}
        />
      ))}
    </div>
  );
}
