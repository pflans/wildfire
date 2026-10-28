import { useEffect, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { api, unwrap } from "../api/client";

interface Option {
  id: number;
  name: string;
}

/** Scope of the Reports page: the batch in the top bar (`?batch=`). */
export function BatchPicker() {
  const [batches, setBatches] = useState<Option[]>([]);
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const onReports = pathname === "/reports";
  const raw = onReports ? params.get("batch") : null;
  const current = raw && /^\d+$/.test(raw) && Number(raw) > 0 ? Number(raw) : null;

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/v1/batches", {
        params: { query: { per_page: 100, sort: "-created_at" } },
        signal: controller.signal,
      })
      .then(unwrap)
      .then(
        (page) => {
          if (Array.isArray(page?.data)) {
            setBatches(page.data.map(({ id, name }) => ({ id, name })));
          }
        },
        () => undefined,
      );
    return () => controller.abort();
  }, []);

  function choose(value: string) {
    const next = new URLSearchParams(onReports ? params : undefined);
    if (value) next.set("batch", value);
    else next.delete("batch");
    next.delete("page");
    const search = next.toString();
    navigate(search ? `/reports?${search}` : "/reports");
  }

  const known = current == null || batches.some((b) => b.id === current);
  return (
    <div className="scope">
      <label className="k" htmlFor="batch-picker">
        Project
      </label>
      <select
        id="batch-picker"
        aria-label="Project"
        value={current == null ? "" : String(current)}
        onChange={(event) => choose(event.target.value)}
      >
        <option value="">All projects</option>
        {!known && <option value={String(current)}>Project {current}</option>}
        {batches.map((b) => (
          <option key={b.id} value={String(b.id)}>
            {b.name}
          </option>
        ))}
      </select>
    </div>
  );
}
