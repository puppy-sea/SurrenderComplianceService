import type { PolicyCardData } from "../types";

interface Props {
  policies: PolicyCardData[];
  selectable: boolean;
  onSelect?: (policyNo: string) => void;
}

const STATUS_COLOR: Record<string, string> = {
  ACTIVE: "#22c55e",
  SURRENDERED: "#94a3b8",
  CLAIMING: "#f59e0b",
  LOANED: "#ef4444",
  PLEDGED: "#f97316",
};

export default function PolicyCards({ policies, selectable, onSelect }: Props) {
  if (policies.length === 0) return null;

  return (
    <div className="policy-cards">
      {policies.map((p) => (
        <div
          key={p.policy_no}
          className={`policy-card ${selectable ? "selectable" : ""}`}
          onClick={() => selectable && onSelect?.(p.policy_no)}
        >
          <div className="policy-header">
            <span className="policy-no">{p.policy_no}</span>
            <span
              className="policy-status"
              style={{ color: STATUS_COLOR[p.status] || "#888" }}
            >
              {p.status}
            </span>
          </div>
          <div className="policy-name">{p.product_name}</div>
          <div className="policy-type">{p.insurance_type}</div>
        </div>
      ))}
    </div>
  );
}