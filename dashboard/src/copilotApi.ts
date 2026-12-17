import { getJson, postJson } from "./api";
import { ensureFreshSession } from "./auth";

export const COPILOT_OPEN_KEY = "undercover-copilot-open";

export const SUGGESTIONS = [
  "Work the queue with 10 agents and tell me what needs me",
  "Why does CLM-1002 need me?",
  "Send it back with a note",
  "Sign off on another one",
  "Are we meeting the success criteria we agreed?",
];

export type CopilotTurnStatus =
  "working" | "waiting_for_confirmation" | "done" | "failed" | "stopped";

export interface ConfirmationCard {
  claim_id: string | null;
  customer_name: string | null;
  amount: number | null;
  reason: string | null;
}

export interface CopilotTurn {
  turn_id: string;
  status: CopilotTurnStatus;
  turn_started_at: string;
  confirmation_answered_at: string | null;
  finished_at: string | null;
  answer: string | null;
  model_calls: number | null;
  cost: number | null;
  seconds: number | null;
  confirmation: ConfirmationCard | null;
}

export interface CopilotMessage {
  role: "handler" | "copilot";
  body: string;
  turn_id: string;
  created_at: string;
}

export interface CopilotStep {
  step_id: string;
  turn_id: string;
  name: string;
  category: string;
  input: string;
  state: "working" | "done" | "refused" | "failed";
  result: unknown;
  started_at: string;
  finished_at: string | null;
}

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  created_at: string;
  status: string | null;
}

export interface Conversation {
  conversation_id: string;
  handler_id?: string;
  title: string;
  created_at: string;
  messages: CopilotMessage[];
  turn: CopilotTurn | null;
  steps: CopilotStep[];
}

export function firstName(name: string): string {
  return name.split(" ")[0] ?? name;
}

export function sidebarOpen(): boolean {
  return localStorage.getItem(COPILOT_OPEN_KEY) !== "false";
}

export function storeSidebarOpen(open: boolean): void {
  localStorage.setItem(COPILOT_OPEN_KEY, open ? "true" : "false");
}

export function stepCaption(step: CopilotStep): string {
  return step.input ? `${step.name} ${step.input}` : step.name;
}

export function elapsedSeconds(
  startedAt: string,
  finishedAt?: string | null,
): number {
  const start = Date.parse(startedAt);
  const end = finishedAt ? Date.parse(finishedAt) : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return 0;
  return Math.max(0, Math.round((end - start) / 1000));
}

export function parsedResult(result: unknown): unknown {
  if (typeof result !== "string") return result;
  try {
    return JSON.parse(result) as unknown;
  } catch {
    return result;
  }
}

export function trimmedResult(result: unknown, limit = 400): string {
  const parsed = parsedResult(result);
  const text =
    typeof parsed === "string" ? parsed : JSON.stringify(parsed, null, 2);
  if (text.length <= limit) return text;
  return `${text.slice(0, limit)}…`;
}

export function contextMeta(result: unknown): {
  file?: string;
  owner?: string;
} {
  const parsed = parsedResult(result);
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return {};
  }
  const record = parsed as Record<string, unknown>;
  return {
    file: typeof record.file === "string" ? record.file : undefined,
    owner: typeof record.owner === "string" ? record.owner : undefined,
  };
}

export function listedConversations(rows: unknown): ConversationSummary[] {
  if (!Array.isArray(rows)) return [];
  return rows.filter(
    (row): row is ConversationSummary =>
      typeof row === "object" &&
      row !== null &&
      typeof (row as ConversationSummary).conversation_id === "string",
  );
}

export async function loadConversations(): Promise<ConversationSummary[]> {
  return listedConversations(await getJson<unknown>("/api/conversations"));
}

export async function loadConversation(
  conversationId: string,
): Promise<Conversation> {
  return getJson<Conversation>(`/api/conversations/${conversationId}`);
}

export async function sendCopilotMessage(
  conversationId: string | null,
  message: string,
): Promise<Conversation | null> {
  if (!(await ensureFreshSession())) return null;
  if (conversationId) {
    return postJson<Conversation>(
      `/api/conversations/${conversationId}/messages`,
      { message },
    );
  }
  return postJson<Conversation>("/api/conversations", { message });
}

export async function answerCopilotConfirmation(
  conversationId: string,
  accepted: boolean,
): Promise<Conversation | null> {
  if (!(await ensureFreshSession())) return null;
  return postJson<Conversation>(
    `/api/conversations/${conversationId}/confirmation`,
    { accepted },
  );
}
