interface Props {
  url: string;
  label: string;
  expiresIn?: number;
}

export default function SurrenderLink({ url, label, expiresIn }: Props) {
  const minutes = expiresIn ? Math.round(expiresIn / 60) : null;

  return (
    <div className="surrender-link-box">
      <a href={url} target="_blank" rel="noopener noreferrer" className="surrender-link-btn">
        {label} →
      </a>
      {minutes && (
        <span className="expires-in">链接有效期 {minutes} 分钟</span>
      )}
    </div>
  );
}