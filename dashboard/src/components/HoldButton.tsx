"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Press-and-hold to confirm. Used for the one action that must never fire by accident:
 * closing every open position. Works with pointer and with Space/Enter.
 */
export function HoldButton({ label, holdLabel, onConfirm, disabled, ms = 1200 }: {
  label: string; holdLabel: string; onConfirm: () => void | Promise<void>; disabled?: boolean; ms?: number;
}) {
  const fill = useRef<HTMLSpanElement>(null);
  const raf = useRef<number | null>(null);
  const start = useRef(0);
  const [active, setActive] = useState(false);

  const cancel = useCallback(() => {
    if (raf.current) cancelAnimationFrame(raf.current);
    raf.current = null;
    setActive(false);
    if (fill.current) fill.current.style.transform = "scaleX(0)";
  }, []);

  const step = useCallback(() => {
    const p = Math.min(1, (performance.now() - start.current) / ms);
    if (fill.current) fill.current.style.transform = `scaleX(${p})`;
    if (p >= 1) { cancel(); void onConfirm(); return; }
    raf.current = requestAnimationFrame(step);
  }, [ms, onConfirm, cancel]);

  const begin = useCallback(() => {
    if (disabled || raf.current) return;
    start.current = performance.now();
    setActive(true);
    raf.current = requestAnimationFrame(step);
  }, [disabled, step]);

  useEffect(() => cancel, [cancel]);

  return (
    <button
      type="button" className={`hold-btn${active ? " active" : ""}`} disabled={disabled}
      onPointerDown={begin} onPointerUp={cancel} onPointerLeave={cancel} onPointerCancel={cancel}
      onKeyDown={(e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); begin(); } }}
      onKeyUp={(e) => { if (e.key === " " || e.key === "Enter") cancel(); }}
      onBlur={cancel} onContextMenu={(e) => e.preventDefault()}
    >
      <span ref={fill} className="fill" aria-hidden />
      {active ? holdLabel : label}
    </button>
  );
}
