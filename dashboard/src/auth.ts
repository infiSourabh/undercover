import { createClient, type SupabaseClient } from "@supabase/supabase-js";

export interface Session {
  email: string;
  name: string;
  token: string;
}

const NAMES: Record<string, string> = {
  "dana.whitfield@undercover.example": "Dana Whitfield",
  "marcus.oyelaran@undercover.example": "Marcus Oyelaran",
  "priya.raman@undercover.example": "Priya Raman",
};

export const DANA: Session = {
  email: "dana.whitfield@undercover.example",
  name: "Dana Whitfield",
  token: "test-token",
};

export const MARCUS: Session = {
  email: "marcus.oyelaran@undercover.example",
  name: "Marcus Oyelaran",
  token: "test-token",
};

let session: Session | null | undefined = import.meta.env.VITEST
  ? DANA
  : undefined;
const listeners = new Set<() => void>();
let client: SupabaseClient | null = null;

function publish(next: Session | null) {
  session = next;
  listeners.forEach((listener) => {
    listener();
  });
}

export function getSession(): Session | null | undefined {
  return session;
}

export function accessToken(): string {
  return session?.token ?? "";
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function setTestSession(next: Session | null) {
  publish(next);
}

function named(email: string, token: string): Session {
  return { email, token, name: NAMES[email] ?? email };
}

function setting(name: string): string {
  const value: unknown = import.meta.env[name];
  return typeof value === "string" ? value : "";
}

function supabase(): SupabaseClient {
  client ??= createClient(
    setting("VITE_SUPABASE_URL"),
    setting("VITE_SUPABASE_PUBLISHABLE_KEY"),
  );
  return client;
}

export async function signIn(email: string, password: string): Promise<void> {
  if (import.meta.env.VITEST) {
    publish(named(email, "test-token"));
    return;
  }
  const { data, error } = await supabase().auth.signInWithPassword({
    email,
    password,
  });
  if (error) throw new Error(error.message);
  const current = data.session;
  publish(named(current.user.email ?? email, current.access_token));
}

export async function signOut(): Promise<void> {
  if (!import.meta.env.VITEST) {
    await supabase().auth.signOut();
  }
  publish(null);
}

export async function restore(): Promise<void> {
  if (import.meta.env.VITEST) return;
  const url = setting("VITE_SUPABASE_URL");
  const key = setting("VITE_SUPABASE_PUBLISHABLE_KEY");
  if (!url || !key) {
    publish(null);
    return;
  }
  const { data } = await supabase().auth.getSession();
  const current = data.session;
  if (current?.user.email) {
    publish(named(current.user.email, current.access_token));
  } else {
    publish(null);
  }
}
