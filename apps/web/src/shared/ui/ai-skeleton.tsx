export function AiSkeleton({ variant = "paragraph" }: {
  variant?: "line" | "sentence" | "paragraph";
}) {
  return (
    <div className="ai-skeleton" data-ai-skeleton={variant} aria-hidden="true">
      <span />
      {variant !== "line" ? <span /> : null}
      {variant === "paragraph" ? <span /> : null}
    </div>
  );
}
