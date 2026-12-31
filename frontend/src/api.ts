/* API 客户端 — 当前指向 localhost:8000 mock 后端 */

const BASE_URL = "http://localhost:8000/api/v1";

import type {
  ChatRequest,
  ChatResponse,
  CreateSessionResponse,
  SessionState,
} from "./types";

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${url}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(
      (detail as { detail?: string }).detail || `HTTP ${res.status}`
    );
  }
  return res.json();
}

export function createSession(userId = "anonymous"): Promise<CreateSessionResponse> {
  return request<CreateSessionResponse>("/sessions", {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export function getSession(sessionId: string): Promise<SessionState> {
  return request<SessionState>(`/sessions/${sessionId}`);
}

export function sendMessage(
  sessionId: string,
  body: ChatRequest
): Promise<ChatResponse> {
  return request<ChatResponse>(`/sessions/${sessionId}/chat`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}