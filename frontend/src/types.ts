/* 退保系统前端 — TypeScript 类型定义（与后端 schemas/chat.py 对齐） */

export type MessageRole = "user" | "assistant" | "system";

export type MessageType =
  | "text"
  | "options"
  | "policy_cards"
  | "surrender_link"
  | "escalation";

export interface PolicyCardData {
  policy_no: string;
  product_name: string;
  insurance_type: string;
  status: string;
}

export interface OptionItem {
  label: string;
  value: string;
}

export interface Message {
  role: MessageRole;
  type: MessageType;
  content: string;
  timestamp: string; // ISO datetime
  payload?: Record<string, unknown>;
}

export interface ChatRequest {
  message: string;
}

export interface ChatResponse {
  session_id: string;
  messages: Message[];
  state: SessionStateSummary;
}

export interface SessionStateSummary {
  status: string;
  intent: string | null;
  policy_no: string | null;
  needs_selection: boolean;
  offer_options: boolean;
}

export interface SessionState {
  session_id: string;
  status: string;
  intent: string | null;
  policy_no: string | null;
  needs_selection: boolean;
  offer_options: boolean;
  messages: Message[];
  created_at: string;
}

export interface CreateSessionResponse {
  session_id: string;
  created_at: string;
}

/** 状态标签中文映射 */
export const STATUS_LABELS: Record<string, string> = {
  IDLE: "待命中",
  INTENT: "意图识别",
  POLICY_CHECK: "保单核验",
  REASON_COLLECT: "原因收集",
  COMPLIANCE: "合规闸门",
  SURRENDER: "退保办理",
  ESCALATED: "已转人工",
};