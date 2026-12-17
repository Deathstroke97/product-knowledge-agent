import type { Source } from "./api";

export type Role = "user" | "assistant";

// статус scope-разбора в HITL: ждёт решения / возобновляется / принят
export type ScopeStatus = "review" | "working" | "approved";

export type Message = {
  id: string;
  role: Role;
  text: string;
  imageUrl?: string; // object URL приложенного скриншота (для превью)
  route?: string; // knowledge | scope | meta
  attempts?: number; // проходов ретрива (цикл refine)
  sources?: Source[];
  scope?: { threadId: string; status: ScopeStatus };
  streaming?: boolean;
  error?: boolean;
};
