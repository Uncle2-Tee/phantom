"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { usePoll } from "./usePoll";

const KEY = "pp.account"; // an id only, nothing sensitive

/** Account list + the user's selected account (remembered across Control and Trades). */
export function useAccounts() {
  const accounts = usePoll(api.accounts.list, (d) => (d?.some((a) => a.status === "pending") ? 3000 : 30000));
  const list = accounts.data ?? [];
  const [selId, setSelId] = useState<string | null>(null);
  useEffect(() => { setSelId(localStorage.getItem(KEY)); }, []);
  const select = useCallback((id: string) => { setSelId(id); localStorage.setItem(KEY, id); }, []);
  const acct = list.find((a) => a.id === selId) ?? list[0] ?? null;
  return { accounts, list, acct, select };
}
