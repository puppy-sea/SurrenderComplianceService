interface Props {
  reason: string;
  queue?: string;
  waitTime?: string;
}

export default function EscalationNotice({ reason, queue, waitTime }: Props) {
  return (
    <div className="escalation-notice">
      <div className="escalation-icon">🔄</div>
      <div className="escalation-body">
        <strong>已转接人工客服</strong>
        <p>{reason}</p>
        {queue && <span className="escalation-queue">队列: {queue}</span>}
        {waitTime && <span className="escalation-wait">{waitTime}</span>}
      </div>
    </div>
  );
}