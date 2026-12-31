import type { OptionItem } from "../types";

interface Props {
  options: OptionItem[];
  onSelect: (value: string) => void;
}

export default function OptionsMenu({ options, onSelect }: Props) {
  return (
    <div className="options-menu">
      {options.map((opt) => (
        <button
          key={opt.value}
          className="option-btn"
          onClick={() => onSelect(opt.value)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}