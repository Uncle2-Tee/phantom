"use client";
import { useEffect, useRef, type ReactNode } from "react";

/** Native <dialog>: focus trap, Escape to close and backdrop come from the browser. */
export function Dialog({ open, onClose, title, children }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} onCancel={onClose} aria-labelledby="dlg-title">
      {open && (
        <div className="dlg">
          <h2 id="dlg-title">{title}</h2>
          {children}
        </div>
      )}
    </dialog>
  );
}
