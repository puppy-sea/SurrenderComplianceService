import { STATUS_LABELS } from "../types";

interface Props {
  status: string;
  policyNo: string | null;
}

export default function StatusBar({ status, policyNo }: Props) {
  const label = STATUS_LABELS[status] || status;
  const steps = Object.entries(STATUS_LABELS);
  const currentIdx = steps.findIndex(([k]) => k === status);

  return (
    <div className="status-bar">
      <div className="status-steps">
        {steps.map(([key, name], i) => (
          <span
            key={key}
            className={`status-step ${i < currentIdx ? "done" : ""} ${i === currentIdx ? "current" : ""}`}
          >
            {name}
          </span>
        ))}
      </div>
      {policyNo && <span className="status-policy">保单: {policyNo}</span>}
    </div>
  );
}