import { useEffect, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { api, unwrap } from "../api/client";

interface Option {
  id: number;
  name: string;
}

/** Scope of the Reports page: the project in the top bar (`?project=`). */
export function ProjectPicker() {
  const [projects, setProjects] = useState<Option[]>([]);
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const onReports = pathname === "/reports";
  const raw = onReports ? params.get("project") : null;
  const current = raw && /^\d+$/.test(raw) && Number(raw) > 0 ? Number(raw) : null;

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/v1/projects", {
        params: { query: { per_page: 100, sort: "-created_at" } },
        signal: controller.signal,
      })
      .then(unwrap)
      .then(
        (page) => {
          if (Array.isArray(page?.data)) {
            setProjects(page.data.map(({ id, name }) => ({ id, name })));
          }
        },
        () => undefined,
      );
    return () => controller.abort();
  }, []);

  function choose(value: string) {
    const next = new URLSearchParams(onReports ? params : undefined);
    if (value) next.set("project", value);
    else next.delete("project");
    next.delete("page");
    const search = next.toString();
    navigate(search ? `/reports?${search}` : "/reports");
  }

  const known = current == null || projects.some((b) => b.id === current);
  return (
    <div className="scope">
      <label className="k" htmlFor="project-picker">
        Project
      </label>
      <select
        id="project-picker"
        aria-label="Project"
        value={current == null ? "" : String(current)}
        onChange={(event) => choose(event.target.value)}
      >
        <option value="">All projects</option>
        {!known && <option value={String(current)}>Project {current}</option>}
        {projects.map((b) => (
          <option key={b.id} value={String(b.id)}>
            {b.name}
          </option>
        ))}
      </select>
    </div>
  );
}
