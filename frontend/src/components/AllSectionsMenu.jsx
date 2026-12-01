import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { SECTIONS, isCloseKey, menuLeft } from "../utils/home";

const MENU_WIDTH = 224;
const GUTTER = 16;

// Випадний список усіх розділів. Закривається кліком поза меню, Esc і після переходу.
export default function AllSectionsMenu() {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);
  const rootRef = useRef(null);
  const buttonRef = useRef(null);
  const location = useLocation();

  useEffect(() => {
    setOpen(false);
  }, [location.pathname, location.hash]);

  // Меню позиціюється відносно кнопки й не виходить за межі екрана.
  useEffect(() => {
    if (!open) return undefined;
    function place() {
      const rect = buttonRef.current?.getBoundingClientRect();
      if (!rect) return;
      const vw = document.documentElement.clientWidth;
      setPos({ top: rect.bottom + 4, left: menuLeft(rect.right, MENU_WIDTH, vw, GUTTER),
               width: Math.min(MENU_WIDTH, vw - 2 * GUTTER) });
    }
    function close() {
      setOpen(false);
    }
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", close, { passive: true });
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", close);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    function onPointer(e) {
      if (rootRef.current && !rootRef.current.contains(e.target)) setOpen(false);
    }
    function onKey(e) {
      if (isCloseKey(e)) {
        setOpen(false);
        buttonRef.current?.focus();
      }
    }
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("touchstart", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("touchstart", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const current = location.pathname + location.hash;

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls="all-sections-menu"
        onClick={() => setOpen((v) => !v)}
        className="whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium text-ink/70 transition hover:bg-ink/5 hover:text-ink"
      >
        Усі розділи <span aria-hidden="true">▾</span>
      </button>
      {open && pos && (
        <nav
          id="all-sections-menu"
          aria-label="Усі розділи"
          style={{ top: pos.top, left: pos.left, width: pos.width }}
          className="fixed z-20 rounded-xl border border-ink/10 bg-white py-1 shadow-lg"
        >
          {SECTIONS.map((s) => (
            <Link
              key={s.to}
              to={s.to}
              onClick={() => setOpen(false)}
              aria-current={current === s.to ? "page" : undefined}
              className={`block px-4 py-2 text-sm transition hover:bg-ink/5 ${
                current === s.to ? "font-medium text-forest" : "text-ink"
              }`}
            >
              {s.label}
            </Link>
          ))}
        </nav>
      )}
    </div>
  );
}
