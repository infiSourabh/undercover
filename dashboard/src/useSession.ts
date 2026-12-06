import { useEffect, useState } from "react";
import { getSession, subscribe, type Session } from "./auth";

export function useSession(): Session | null | undefined {
  const [session, setSession] = useState(getSession);
  useEffect(
    () =>
      subscribe(() => {
        setSession(getSession());
      }),
    [],
  );
  return session;
}
