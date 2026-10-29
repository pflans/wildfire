/** Ready, failed, generating and queued as shares of a project's reports; drafts are the rest. */
export function ProjectBar({
  counts,
  total,
  large = false,
}: {
  counts: Record<string, number>;
  total: number;
  large?: boolean;
}) {
  const pct = (status: string) => (total > 0 ? ((counts[status] ?? 0) / total) * 100 : 0);
  return (
    <div className={`progress${large ? " lg" : ""}`} aria-hidden="true">
      <span className="ok" style={{ width: `${pct("ready")}%` }}></span>
      <span className="bad" style={{ width: `${pct("failed")}%` }}></span>
      <span className="run" style={{ width: `${pct("generating")}%` }}></span>
      <span className="q" style={{ width: `${pct("queued")}%` }}></span>
    </div>
  );
}
