import type { Message, OptionItem, PolicyCardData } from "../types";
import OptionsMenu from "./OptionsMenu";
import PolicyCards from "./PolicyCards";
import SurrenderLink from "./SurrenderLink";
import EscalationNotice from "./EscalationNotice";

interface Props {
  message: Message;
  onOptionSelect?: (value: string) => void;
  onPolicySelect?: (policyNo: string) => void;
  disabled?: boolean;
}

function formatTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
}

export default function MessageBubble({
  message,
  onOptionSelect,
  onPolicySelect,
  disabled,
}: Props) {
  const isUser = message.role === "user";
  const time = formatTime(message.timestamp);

  function renderPayload() {
    const p = message.payload;
    if (!p) return null;

    switch (message.type) {
      case "options":
        return (
          <OptionsMenu
            options={(p.options as OptionItem[]) || []}
            onSelect={(v) => onOptionSelect?.(v)}
          />
        );
      case "policy_cards":
        return (
          <PolicyCards
            policies={(p.policies as PolicyCardData[]) || []}
            selectable={Boolean(p.selectable)}
            onSelect={(no) => onPolicySelect?.(no)}
          />
        );
      case "surrender_link":
        return (
          <SurrenderLink
            url={(p.url as string) || "#"}
            label={(p.label as string) || "前往办理"}
            expiresIn={p.expires_in as number | undefined}
          />
        );
      case "escalation":
        return (
          <EscalationNotice
            reason={(p.reason as string) || ""}
            queue={p.queue as string | undefined}
            waitTime={p.wait_time as string | undefined}
          />
        );
      default:
        return null;
    }
  }

  return (
    <div className={`message-row ${isUser ? "user" : "assistant"}`}>
      {!isUser && <div className="avatar assistant-avatar">🤖</div>}
      <div className={`message-bubble ${isUser ? "user-bubble" : "assistant-bubble"}`}>
        {message.content && <div className="message-text">{message.content}</div>}
        <div className={`message-payload ${disabled ? "disabled" : ""}`}>
          {renderPayload()}
        </div>
        <div className="message-time">{time}</div>
      </div>
      {isUser && <div className="avatar user-avatar">👤</div>}
    </div>
  );
}