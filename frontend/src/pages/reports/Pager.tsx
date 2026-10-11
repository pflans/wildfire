import { PER_PAGE_OPTIONS } from "./listParams";

interface Props {
  page: number;
  perPage: number;
  total: number;
  totalPages: number;
  onPage: (page: number) => void;
  onPerPage: (perPage: number) => void;
}

export function Pager({ page, perPage, total, totalPages, onPage, onPerPage }: Props) {
  const first = total === 0 ? 0 : (page - 1) * perPage + 1;
  const last = Math.min(total, page * perPage);
  return (
    <div className="pager">
      <label htmlFor="rows-per-page">Rows per page</label>
      <select
        id="rows-per-page"
        value={perPage}
        onChange={(event) => onPerPage(Number(event.target.value))}
      >
        {PER_PAGE_OPTIONS.map((n) => (
          <option key={n} value={n}>
            {n}
          </option>
        ))}
      </select>
      <span>
        {first}–{last} of {total.toLocaleString("en-US")}
      </span>
      <button
        type="button"
        className="iconbtn"
        aria-label="Previous page"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        <span className="i i-left" aria-hidden="true"></span>
      </button>
      <button
        type="button"
        className="iconbtn"
        aria-label="Next page"
        disabled={page >= totalPages}
        onClick={() => onPage(page + 1)}
      >
        <span className="i i-right" aria-hidden="true"></span>
      </button>
    </div>
  );
}
