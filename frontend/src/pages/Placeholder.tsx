import type { ReactNode } from "react";

/** Page header plus a card that says what the page will hold. Replaced by #15 to #19. */
export function Placeholder({
  title,
  children,
  aside,
}: {
  title: string;
  children: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <>
      <div className="page-header">
        <h1>{title}</h1>
      </div>
      <div className="stack">
        <section className="card">
          <div className="card-head">
            <h2>Coming soon</h2>
          </div>
          <div className="card-body muted">{children}</div>
        </section>
        {aside}
      </div>
    </>
  );
}
