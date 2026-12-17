"use client";

import { useRef, useState } from "react";

// Поле ввода: автоувеличение, attach скриншота (мультимодальность), Enter — отправка.
export default function Composer({
  disabled,
  onSend,
}: {
  disabled: boolean;
  onSend: (question: string, image: File | null) => void;
}) {
  const [text, setText] = useState("");
  const [image, setImage] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  function pickImage(f: File | null) {
    setImage(f);
    setPreview((old) => {
      if (old) URL.revokeObjectURL(old);
      return f ? URL.createObjectURL(f) : null;
    });
  }

  function submit() {
    const q = text.trim();
    if (!q || disabled) return;
    onSend(q, image);
    setText("");
    pickImage(null);
    if (fileRef.current) fileRef.current.value = "";
    if (taRef.current) taRef.current.style.height = "auto";
  }

  return (
    <div className="rounded-2xl border border-neutral-200 bg-white p-2 shadow-sm focus-within:border-brand-400 dark:border-neutral-800 dark:bg-neutral-900">
      {preview && (
        <div className="mb-2 flex items-center gap-2 px-1">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={preview}
            alt="превью"
            className="h-12 w-12 rounded-lg border border-neutral-200 object-cover dark:border-neutral-700"
          />
          <span className="truncate text-xs text-neutral-500">
            {image?.name}
          </span>
          <button
            onClick={() => {
              pickImage(null);
              if (fileRef.current) fileRef.current.value = "";
            }}
            className="ml-auto text-xs text-neutral-400 hover:text-red-500"
          >
            убрать
          </button>
        </div>
      )}

      <div className="flex items-end gap-2">
        <button
          onClick={() => fileRef.current?.click()}
          disabled={disabled}
          title="Приложить скриншот"
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-neutral-500 transition hover:bg-neutral-100 disabled:opacity-40 dark:hover:bg-neutral-800"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
            <path
              d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => pickImage(e.target.files?.[0] ?? null)}
        />

        <textarea
          ref={taRef}
          rows={1}
          value={text}
          disabled={disabled}
          placeholder="Спросите, как работает продукт — статусы, коды, правила, экраны…"
          onChange={(e) => {
            setText(e.target.value);
            e.target.style.height = "auto";
            e.target.style.height = `${Math.min(e.target.scrollHeight, 200)}px`;
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          className="max-h-52 min-h-[36px] flex-1 resize-none bg-transparent px-1 py-2 text-sm outline-none placeholder:text-neutral-400 disabled:opacity-60"
        />

        <button
          onClick={submit}
          disabled={disabled || !text.trim()}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-brand-600 text-white transition hover:bg-brand-700 disabled:opacity-40"
          title="Отправить (Enter)"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
            <path
              d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>
    </div>
  );
}
