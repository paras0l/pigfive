const secondsFormatter = new Intl.NumberFormat("zh-CN", {
  style: "unit",
  unit: "second",
  unitDisplay: "long",
  maximumFractionDigits: 1,
});

export function AiElapsed({
  milliseconds,
  label = "耗时",
}: {
  milliseconds?: number | null;
  label?: string;
}) {
  if (milliseconds == null || !Number.isFinite(milliseconds) || milliseconds < 0) return null;
  const seconds = Math.round(milliseconds / 100) / 10;
  return (
    <small className="ai-elapsed">
      {label} <time dateTime={`PT${seconds}S`}>{secondsFormatter.format(seconds)}</time>
    </small>
  );
}
