import { useEffect, useRef } from "react";
import type { Message } from "../types";
import MessageBubble from "./MessageBubble";

interface Props {
  messages: Message[];
  onOptionSelect: (value: string) => void;
  onPolicySelect: (policyNo: string) => void;
  disabled: boolean;
}

export default function MessageList({
  messages,
  onOptionSelect,
  onPolicySelect,
  disabled,
}: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  if (messages.length === 0) {
    return (
      <div className="message-list empty">
        <p>发送消息开始对话</p>
      </div>
    );
  }

  return (
    <div className="message-list">
      {messages.map((msg, i) => (
        <MessageBubble
          key={i}
          message={msg}
          onOptionSelect={onOptionSelect}
          onPolicySelect={onPolicySelect}
          disabled={disabled}
        />
      ))}
      <div ref={bottomRef} />
    </div>
  );
}