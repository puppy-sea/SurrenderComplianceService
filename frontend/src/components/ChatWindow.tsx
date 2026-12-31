import { useState, useEffect, useCallback } from "react";
import type { Message, SessionStateSummary } from "../types";
import { createSession, getSession, sendMessage } from "../api";
import StatusBar from "./StatusBar";
import MessageList from "./MessageList";
import ChatInput from "./ChatInput";

export default function ChatWindow() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [state, setState] = useState<SessionStateSummary>({
    status: "IDLE",
    intent: null,
    policy_no: null,
    needs_selection: false,
    offer_options: false,
  });
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 初始化会话
  useEffect(() => {
    createSession()
      .then((res) => {
        setSessionId(res.session_id);
        return getSession(res.session_id);
      })
      .then((s) => {
        setMessages(s.messages);
        setState({
          status: s.status,
          intent: s.intent,
          policy_no: s.policy_no,
          needs_selection: s.needs_selection,
          offer_options: s.offer_options,
        });
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  const handleSend = useCallback(
    async (text: string) => {
      if (!sessionId || sending) return;
      setSending(true);
      setError(null);

      try {
        const res = await sendMessage(sessionId, { message: text });
        setMessages((prev) => [...prev, ...res.messages]);
        setState(res.state);
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setSending(false);
      }
    },
    [sessionId, sending]
  );

  const handleOptionSelect = useCallback(
    (value: string) => {
      handleSend(value);
    },
    [handleSend]
  );

  const handlePolicySelect = useCallback(
    (policyNo: string) => {
      handleSend(policyNo);
    },
    [handleSend]
  );

  if (loading) {
    return <div className="chat-loading">正在连接客服…</div>;
  }

  return (
    <div className="chat-window">
      <header className="chat-header">
        <h2>退保合规客服</h2>
        <span className="session-id">会话: {sessionId?.slice(0, 8)}…</span>
      </header>

      <StatusBar status={state.status} policyNo={state.policy_no} />

      {error && (
        <div className="chat-error">
          {error}
          <button onClick={() => setError(null)}>✕</button>
        </div>
      )}

      <MessageList
        messages={messages}
        onOptionSelect={handleOptionSelect}
        onPolicySelect={handlePolicySelect}
        disabled={sending}
      />

      <ChatInput onSend={handleSend} disabled={sending} />
    </div>
  );
}