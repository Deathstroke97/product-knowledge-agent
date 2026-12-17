import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Product Knowledge Agent",
  description:
    "RAG-ассистент по продуктовой документации: статусы, правила, экраны — со ссылкой на источник.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ru">
      <body className="font-sans">{children}</body>
    </html>
  );
}
