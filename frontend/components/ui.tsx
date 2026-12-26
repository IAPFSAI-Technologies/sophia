"use client";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { label, type CallRow } from "@/lib/api";

export function Page({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <>
      <header className="mb-5 flex flex-wrap items-end justify-between gap-3"><h1>{title}</h1>{actions && <div className="flex flex-wrap items-end gap-2">{actions}</div>}</header>
      {children}
    </>
  );
}

export function Problem({ text }: { text?: string }) {
  return text ? <p role="alert" className="mb-4 rounded-md bg-alert-wash px-4 py-3 text-alert">{text}</p> : null;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="sheet px-6 py-10 text-center text-soft">{children}</div>;
}

export function Waiting({ what }: { what: string }) {
  return <p role="status" className="py-10 text-center text-soft">Loading {what}…</p>;
}

/** A button that runs something, blocks double clicks and hands errors to the page. */
export function Act({ run, onError, children, className = "btn", disabled }: { run: () => Promise<unknown>; onError: (text?: string) => void; children: ReactNode; className?: string; disabled?: boolean }) {
  const [busy, setBusy] = useState(false);
  return (
    <button type="button" className={className} disabled={busy || disabled} onClick={async () => {
      setBusy(true);
      onError(undefined);
      try { await run(); } catch (e) { onError((e as Error).message); } finally { setBusy(false); }
    }}>{children}</button>
  );
}

export function WardPick({ wards, value, onChange }: { wards: string[]; value: string; onChange: (v: string) => void }) {
  return (
    <label className="field"><span>Ward</span>
      <select className="input min-w-44" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{wards.length > 1 ? "All wards" : "My ward"}</option>
        {wards.map((w) => <option key={w}>{w}</option>)}
      </select>
    </label>
  );
}

export function Tags({ call }: { call: CallRow }) {
  const tags = [...call.flags, ...call.requests.filter((r) => r !== "callback_time")];
  return tags.length ? <span className="flex flex-wrap gap-1.5">{tags.map((t) => <span key={t} className="rounded bg-note-wash px-2 py-0.5 text-sm text-note">{label(t)}</span>)}</span> : null;
}

export const result = (c: CallRow) => (c.state !== "ended" ? "On the call now" : c.outcome ? label(c.outcome) : label(c.call_status));

export function OwnerLink({ call }: { call: CallRow }) {
  return <Link href={`/call?id=${call.id}`} className="font-medium text-leaf underline">{call.owner}</Link>;
}
