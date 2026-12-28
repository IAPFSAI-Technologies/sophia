"use client";
import { useCallback, useEffect, useState } from "react";

export type Me = { id: number; name: string; username: string; role: "officer" | "supervisor" | "administrator" | "auditor"; wards: string[]; corporation: string; demo: boolean; voice_ready: boolean; phone_ready: boolean; window: [string, string]; dialer: string; today: string };
export type Property = { property_id: string; ward: string; period: string; amount: number };
export type CallRow = {
  id: string; owner: string; phone: string; at: string; channel: string; state: string; call_status: string | null; outcome: string | null; promised_date: string | null; reason: string | null;
  flags: string[]; requests: string[]; language: string | null; attempt: number; kind: string; campaign_id: number | null; seconds: number | null; corrected: boolean; properties: Property[];
};
export type Note = { by: string; text: string; at: string };
export type WorkRow = { id: number; ward: string; done: boolean; assigned_to: number | null; assignee: string | null; summary: string; owner_words: string | null; notes: Note[]; call: CallRow };
export type Officer = { id: number; name: string; wards: string[]; role: string };
export type CallDetail = CallRow & {
  summary: string; owner_words: string | null; callback_at: string | null; paid_date: string | null; original: Record<string, unknown> | null; has_recording: boolean; reply_gap_ms: number | null; reply_gap_max_ms: number | null; cost: number;
  turns: { who: "agent" | "owner"; text: string; at: string; gap_ms: number | null; interrupted: boolean | null }[]; corrections: { by: string; at: string; why: string; changes: Record<string, [unknown, unknown]> }[]; history: CallRow[];
};
export type WardRow = { ward: string; control: boolean; owners: number; dues: number; attempted: number; connected: number; promised: number; paid_after: number; paid_owners: number; paid_in_period: number };
export type Dash = {
  totals: { owners: number; dues: number; attempted: number; connected: number; promised: number; paid_after: number; paid_owners: number; calls: number; cost: number; cost_per_contact: number | null; reply_gap_ms: number | null };
  outcomes: Record<string, number>; statuses: Record<string, number>; languages: Record<string, number>; days: { day: string; calls: number; connected: number }[]; wards: WardRow[];
};
export type Campaign = { id: number; name: string; status: string; filters: { wards?: string[]; period?: string; min_amount?: number; max_amount?: number }; rules: Record<string, number | string | boolean>; created_by: string; created_at: string; progress: Record<string, number>; skipped: Record<string, number>; next_at: string | null; live: number; window_open: boolean };
export type DuesRow = { id: number; property_id: string; owner: string; phone: string; amount: number; period: string; ward: string; language: "kn" | "hi" | "en"; paid_on: string | null };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T = unknown>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const form = options.body instanceof FormData;
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? (options.body ? "POST" : "GET"),
      headers: options.body && !form ? { "Content-Type": "application/json" } : undefined,
      body: form ? (options.body as FormData) : options.body ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "The server is not reachable. Check the connection and try again.");
  }
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    if (response.status === 401 && path !== "/login") window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(response.status, typeof detail === "string" ? detail : Array.isArray(detail) ? `Check this field: ${detail[0]?.loc?.at(-1)}. ${detail[0]?.msg}` : "Something went wrong on the server. Try again.");
  }
  return response.json();
}

/** Load a path, again when it changes, and every `poll` ms while the page is visible. */
export function useLoad<T>(path: string | null, poll = 0) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null });
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (!path) return;
    let live = true;
    const run = () => api<T>(path).then((data) => live && setState({ path, data }), (e: Error) => live && setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: e.message })));
    run();
    const timer = poll ? setInterval(() => document.visibilityState === "visible" && run(), poll) : undefined;
    return () => { live = false; clearInterval(timer); };
  }, [path, poll, round]);
  const reload = useCallback(() => setRound((n) => n + 1), []);
  const fresh = state.path === path;
  return { data: state.data, error: fresh ? state.error : undefined, loading: !fresh, reload };
}

export const query = (values: Record<string, string | number | boolean | undefined | null>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(values)) if (v !== undefined && v !== null && v !== "" && v !== false) q.set(k, String(v));
  const text = q.toString();
  return text ? `?${text}` : "";
};

const LABELS: Record<string, string> = {
  will_pay: "Will pay", already_paid: "Says already paid", needs_help: "Needs help", disputes_dues: "Disputes the dues", refuses: "Refuses", call_back_later: "Call back later", not_the_owner: "Not the owner", unclear: "Unclear",
  money: "No money now", did_not_know: "Did not know about the dues", bill_not_received: "Bill not received", amount_wrong: "Amount looks wrong", payment_problem: "Problem paying", away: "Away from Bengaluru", other: "Other",
  officer_callback: "Wants an officer to call", callback_time: "Asked for another time", do_not_call: "Do not call again",
  kn: "Kannada", hi: "Hindi", en: "English", kannada: "Kannada", hindi: "Hindi", english: "English", mixed: "Mixed",
  text: "Typed test", browser: "Browser test", phone: "Phone", simulated: "Simulated", first: "First call", reminder_before: "Reminder before the date", reminder_after: "Follow-up after the date",
  main_outcome: "Outcome", promised_date: "Promised date",
};
export const label = (key: string | null | undefined) => (key ? (LABELS[key] ?? key.charAt(0).toUpperCase() + key.slice(1).replaceAll("_", " ")) : "–");
export const OUTCOMES = ["will_pay", "already_paid", "needs_help", "disputes_dues", "refuses", "call_back_later", "not_the_owner", "unclear"];
export const REASONS = ["money", "did_not_know", "bill_not_received", "amount_wrong", "payment_problem", "away", "other"];
export const FLAGS = ["wrong_owner", "wrong_number", "sold_property", "disputed_assessment", "wrong_property_details"];
export const REQUESTS = ["officer_callback", "callback_time", "do_not_call"];

export const count = (n: number) => n.toLocaleString("en-IN");
export const rupees = (n: number) => `₹${Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
export const paise = (n: number) => `₹${Number(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const zone = { timeZone: "Asia/Kolkata" } as const;
export const day = (d: string) => new Date(d.length === 10 ? `${d}T12:00:00+05:30` : d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", ...zone });
export const shortDay = (d: string) => new Date(`${d}T12:00:00+05:30`).toLocaleDateString("en-IN", { day: "numeric", month: "short", ...zone });
export const moment = (d: string) => new Date(d).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", ...zone });
export const length = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
export const addDays = (d: string, n: number) => new Date(Date.parse(`${d}T00:00:00Z`) + n * 86400000).toISOString().slice(0, 10);
export const total = (c: CallRow) => c.properties.reduce((sum, p) => sum + Number(p.amount), 0);
