// Маленькие бейджи: ветка графа (router) и число проходов ретрива (цикл refine).

const ROUTE_LABEL: Record<string, string> = {
  knowledge: "Знание",
  scope: "Scope-разбор",
  meta: "Об ассистенте",
};

const ROUTE_STYLE: Record<string, string> = {
  knowledge:
    "bg-brand-50 text-brand-700 dark:bg-brand-700/20 dark:text-brand-100",
  scope:
    "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-200",
  meta: "bg-neutral-100 text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300",
};

export function RouteBadge({ route }: { route: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
        ROUTE_STYLE[route] ?? ROUTE_STYLE.meta
      }`}
    >
      {ROUTE_LABEL[route] ?? route}
    </span>
  );
}

export function AttemptsBadge({ attempts }: { attempts: number }) {
  if (!attempts || attempts <= 1) return null;
  return (
    <span className="inline-flex items-center rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] font-medium text-neutral-500 dark:bg-neutral-800 dark:text-neutral-400">
      доретрив ×{attempts}
    </span>
  );
}
