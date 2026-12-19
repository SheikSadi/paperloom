"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { SessionView } from "@/lib/types";

const SessionContext = createContext<SessionView>({ storage: "local", user: null });

export function SessionProvider({ initial, children }: { initial: SessionView; children: ReactNode }) {
  return <SessionContext.Provider value={initial}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionView {
  return useContext(SessionContext);
}
