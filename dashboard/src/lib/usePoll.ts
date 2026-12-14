"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/** Polls `fn` on an interval (which may depend on the latest data), pauses while the tab is hidden. */
export function usePoll<T>(fn: (() => Promise<T>) | null, ms: number | ((d: T | null) => number), deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const fnRef = useRef(fn);
  const msRef = useRef(ms);
  const dataRef = useRef<T | null>(null);
  fnRef.current = fn;
  msRef.current = ms;

  const run = useCallback(async () => {
    if (!fnRef.current) return;
    try {
      const d = await fnRef.current();
      dataRef.current = d;
      setData(d);
      setError(null);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    dataRef.current = null;
    setData(null);
    setLoading(true);
    if (!fnRef.current) { setLoading(false); return; }
    let timer: ReturnType<typeof setTimeout>;
    let alive = true;
    const tick = async () => {
      if (!document.hidden) await run();
      if (!alive) return;
      const next = typeof msRef.current === "function" ? msRef.current(dataRef.current) : msRef.current;
      timer = setTimeout(tick, next);
    };
    tick();
    const onVisible = () => { if (!document.hidden) { clearTimeout(timer); tick(); } };
    document.addEventListener("visibilitychange", onVisible);
    return () => { alive = false; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, error, loading, refresh: run };
}
