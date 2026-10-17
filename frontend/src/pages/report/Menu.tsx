import { useEffect, useId, useRef, useState } from "react";

/** A link item downloads `href`, or opens it in a new tab with `newTab`, or in place with `sameTab`. */
export type MenuItem = {
  label: string;
  href?: string;
  newTab?: boolean;
  sameTab?: boolean;
  onSelect?: () => void;
};

function linkProps(item: MenuItem) {
  if (item.newTab) return { target: "_blank", rel: "noreferrer" };
  return item.sameTab ? {} : { download: true };
}

/** A button that opens a list of links or actions. Closes on select, Escape, or a click outside. */
export function Menu({
  label,
  icon,
  iconOnly = false,
  items,
}: {
  label: string;
  icon: string;
  iconOnly?: boolean;
  items: MenuItem[];
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className="menu-anchor" ref={ref}>
      <button
        type="button"
        className={iconOnly ? "iconbtn" : "btn"}
        aria-label={iconOnly ? label : undefined}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <span className={`i ${icon}${iconOnly ? "" : " sm"}`} aria-hidden="true"></span>
        {!iconOnly && (
          <>
            {label}
            <span className="i i-drop sm menu-caret" aria-hidden="true"></span>
          </>
        )}
      </button>
      {open && (
        <ul className="action-menu" role="menu" id={menuId} aria-label={label}>
          {items.map((item) => (
            <li key={item.label} role="none">
              {item.href ? (
                <a
                  role="menuitem"
                  href={item.href}
                  {...linkProps(item)}
                  onClick={() => setOpen(false)}
                >
                  {item.label}
                </a>
              ) : (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpen(false);
                    item.onSelect?.();
                  }}
                >
                  {item.label}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
