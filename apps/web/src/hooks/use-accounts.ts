"use client";

import { useEffect, useState } from "react";

/** Contas conectadas por rede (sessões salvas pelo conectar-redes.ps1). */
export function useAccounts(platform = "youtube_shorts") {
  const [accounts, setAccounts] = useState<string[]>([]);
  useEffect(() => {
    fetch("/api/worker/accounts")
      .then((r) => (r.ok ? r.json() : { accounts: {} }))
      .then((d) => setAccounts(d.accounts?.[platform] ?? []))
      .catch(() => setAccounts([]));
  }, [platform]);
  return accounts;
}

/** Só envia `account` quando não é a conta principal (a coluna pode não existir ainda). */
export function accountField(account: string): { account?: string } {
  return account && account !== "principal" ? { account } : {};
}
