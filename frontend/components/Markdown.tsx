import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

// Рендер ответа: markdown + GFM-таблицы (ответы про статусы часто таблицами).
// Стилизация через @tailwindcss/typography (prose), ссылки открываются в новой вкладке.
export default function Markdown({ children }: { children: string }) {
  return (
    <div className="prose prose-sm prose-neutral max-w-none dark:prose-invert prose-pre:bg-neutral-900 prose-pre:text-neutral-100 prose-a:text-brand-600 dark:prose-a:text-brand-100 prose-table:text-xs">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: (props) => (
            <a {...props} target="_blank" rel="noopener noreferrer" />
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
