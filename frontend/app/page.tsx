"use client";
import { useState } from "react";
import { canEdit, useMe } from "@/components/shell";
import { Act, Empty, OwnerLink, Page, Problem, Tags, Waiting, WardPick } from "@/components/ui";
import { api, day, label, moment, query, rupees, total, useLoad, type Officer, type WorkRow } from "@/lib/api";

const TABS: [string, string, string][] = [
  ["will_pay", "Will pay", "Nobody has promised a payment in this view yet."], ["needs_help", "Needs help", "Nobody is waiting for help."],
  ["disputes", "Disputes", "No open disputes."], ["corrections", "Record corrections", "No records to correct."],
];

export default function Worklist() {
  const me = useMe();
  const [tab, setTab] = useState("will_pay");
  const [ward, setWard] = useState("");
  const [mine, setMine] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string>();
  const list = useLoad<{ counts: Record<string, number>; rows: WorkRow[]; officers: Officer[] }>(`/worklist${query({ tab, ward, mine, done })}`, 15000);
  return (
    <Page title="Worklist" actions={<>
      <WardPick wards={me.wards} value={ward} onChange={setWard} />
      <label className="flex min-h-10 items-center gap-2 px-1"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Assigned to me</label>
      <label className="flex min-h-10 items-center gap-2 px-1"><input type="checkbox" checked={done} onChange={(e) => setDone(e.target.checked)} /> Show finished</label>
    </>}>
      <div role="tablist" aria-label="Kind of follow-up" className="mb-4 flex gap-1 overflow-x-auto border-b border-line">
        {TABS.map(([key, name]) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)} className={`border-b-2 px-3 py-2 whitespace-nowrap ${tab === key ? "border-leaf font-medium text-leaf" : "border-transparent text-soft hover:text-ink"}`}>
            {name} <span className="tabular-nums">{list.data?.counts[key] ?? 0}</span>
          </button>
        ))}
      </div>
      <Problem text={error ?? list.error} />
      {!list.data || list.loading ? !list.error && <Waiting what="the worklist" /> : !list.data.rows.length ? <Empty>{done ? "Nothing finished here yet." : TABS.find(([k]) => k === tab)![2]}</Empty>
        : <ul className="sheet divide-y divide-line">{list.data.rows.map((r) => <Item key={r.id} row={r} tab={tab} today={me.today} officers={list.data!.officers} editable={canEdit(me)} reload={list.reload} onError={setError} />)}</ul>}
    </Page>
  );
}

function Item({ row, tab, today, officers, editable, reload, onError }: { row: WorkRow; tab: string; today: string; officers: Officer[]; editable: boolean; reload: () => void; onError: (e?: string) => void }) {
  const [note, setNote] = useState<string | null>(null);
  const c = row.call;
  const save = async (body: object) => { await api(`/worklist/${row.id}`, { method: "PATCH", body }); reload(); };
  const late = c.promised_date && c.promised_date < today;
  return (
    <li className="grid gap-x-6 gap-y-3 p-4 md:grid-cols-[minmax(0,1fr)_15rem]">
      <div>
        <div className="flex flex-wrap items-baseline gap-x-3"><OwnerLink call={c} /><span className="tabular-nums">{rupees(total(c))}</span><span className="text-sm text-soft">{row.ward} · {c.properties.map((p) => p.property_id).join(", ")}</span></div>
        {tab === "will_pay" && <p className={late ? "font-medium text-alert" : "font-medium"}>{c.promised_date ? `${late ? "Promised date has passed: " : "Promised for "}${day(c.promised_date)}` : "No date given"}</p>}
        <p className="mt-1 max-w-[70ch]">{c.corrected && "Corrected by an officer. The agent’s summary: "}{row.summary}</p>
        {row.owner_words && <p className="mt-1 max-w-[70ch] text-soft">Owner said: “{row.owner_words}”</p>}
        <div className="mt-2 flex flex-wrap items-center gap-2"><Tags call={c} />{c.reason && <span className="text-sm text-soft">Reason: {label(c.reason)}</span>}<span className="text-sm text-soft">Called {moment(c.at)}</span></div>
        {row.notes.map((n, i) => <p key={i} className="mt-2 max-w-[70ch] text-sm"><span className="text-soft">{n.by}, {moment(n.at)}:</span> {n.text}</p>)}
        {note !== null && (
          <form className="mt-3 flex max-w-xl gap-2" onSubmit={async (e) => { e.preventDefault(); try { await api(`/worklist/${row.id}/notes`, { body: { text: note } }); setNote(null); reload(); } catch (x) { onError((x as Error).message); } }}>
            <input className="input" aria-label="Note" autoFocus required maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /><button className="btn">Save note</button>
          </form>
        )}
      </div>
      <div className="flex flex-col gap-2">
        {editable ? <>
          <select className="input" aria-label={`Assign ${c.owner}`} value={row.assigned_to ?? ""} onChange={(e) => save({ assigned_to: e.target.value ? Number(e.target.value) : null }).catch((x: Error) => onError(x.message))}>
            <option value="">Not assigned</option>
            {officers.filter((o) => o.role !== "officer" || o.wards.includes(row.ward)).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select>
          <div className="flex gap-2">
            <button className="btn flex-1" onClick={() => setNote(note === null ? "" : null)}>{note === null ? "Add note" : "Cancel"}</button>
            <Act className="btn flex-1" onError={onError} run={() => save({ done: !row.done })}>{row.done ? "Reopen" : "Mark done"}</Act>
          </div>
        </> : <span className="text-soft">{row.assignee ?? "Not assigned"}</span>}
      </div>
    </li>
  );
}
