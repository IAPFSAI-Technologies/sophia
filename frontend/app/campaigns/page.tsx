"use client";
import { useRef, useState, type FormEvent } from "react";
import { canManage, useMe } from "@/components/shell";
import { Act, Empty, Page, Problem, Waiting } from "@/components/ui";
import { api, count, moment, rupees, useLoad, type Campaign, type DuesRow } from "@/lib/api";

type Report = { rows: number; new: number; updated: number; unchanged: number; rejected: number; rejections: { row: number; property_id: string; reason: string }[] };

export default function Campaigns() {
  const me = useMe();
  const [error, setError] = useState<string>();
  const [adding, setAdding] = useState(false);
  const list = useLoad<Campaign[]>("/campaigns", 5000);
  return (
    <Page title="Campaigns" actions={canManage(me) && !adding && <button className="btn btn-main" onClick={() => setAdding(true)}>New campaign</button>}>
      <Problem text={error ?? list.error} />
      {canManage(me) && <Upload />}
      {adding && <Create wards={me.wards} close={() => setAdding(false)} saved={() => { setAdding(false); list.reload(); }} />}
      {!list.data ? !list.error && <Waiting what="campaigns" /> : !list.data.length ? <Empty>No campaigns yet. Upload the dues list, then create one.</Empty>
        : <ul className="space-y-4">{list.data.map((c) => <Row key={c.id} c={c} manage={canManage(me)} onError={setError} reload={list.reload} />)}</ul>}
    </Page>
  );
}

function Row({ c, manage, onError, reload }: { c: Campaign; manage: boolean; onError: (e?: string) => void; reload: () => void }) {
  const p = c.progress;
  const all = Object.values(p).reduce((a, b) => a + b, 0);
  const finished = (p.done ?? 0) + (p.skipped ?? 0);
  const drive = (action: string) => async () => { await api(`/campaigns/${c.id}/${action}`, { method: "POST" }); reload(); };
  const f = c.filters;
  const amounts = f.min_amount && f.max_amount ? `${rupees(f.min_amount)} to ${rupees(f.max_amount)}` : f.min_amount ? `${rupees(f.min_amount)} and above` : f.max_amount ? `Up to ${rupees(f.max_amount)}` : "Any amount";
  return (
    <li className="sheet p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h2>{c.name}</h2><p className="text-soft">{f.wards?.length ? f.wards.join(", ") : "All wards"} · {amounts}{f.period ? ` · ${f.period}` : ""} · up to {String(c.rules.max_attempts)} attempts · {String(c.rules.window_start)} to {String(c.rules.window_end)}</p></div>
        {manage && <div className="flex gap-2">
          {["draft", "paused", "finished"].includes(c.status) && <Act className="btn btn-main" onError={onError} run={drive("start")}>{c.status === "draft" ? "Start" : c.status === "paused" ? "Resume" : "Start again"}</Act>}
          {c.status === "running" && <Act onError={onError} run={drive("pause")}>Pause</Act>}
          {!["draft", "stopped"].includes(c.status) && <Act onError={onError} run={async () => { if (window.confirm(`Stop “${c.name}”? It cannot be started again.`)) await drive("stop")(); }}>Stop</Act>}
        </div>}
      </div>
      <p className="mt-3 font-medium">{{ draft: "Not started", running: c.live ? `Running, ${c.live} on a call now` : c.window_open ? "Running" : "Running, waiting for calling hours", paused: "Paused. Calls already on the line finish normally.", stopped: "Stopped", finished: "Finished" }[c.status] ?? c.status}</p>
      {all > 0 && <>
        <progress className="meter mt-2 mb-1" value={finished} max={all} aria-label="Progress" />
        <p className="text-soft">{count(p.done ?? 0)} done, {count(p.waiting ?? 0)} waiting, {count(p.skipped ?? 0)} skipped, of {count(all)} planned calls{c.next_at && c.status === "running" ? `. Next: ${moment(c.next_at)}` : ""}</p>
        {Object.keys(c.skipped).length > 0 && <p className="text-sm text-soft">Skipped because: {Object.entries(c.skipped).map(([k, n]) => `${k} (${n})`).join(", ")}</p>}
      </>}
    </li>
  );
}

function Upload() {
  const input = useRef<HTMLInputElement>(null);
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const dues = useLoad<{ total: number; rows: DuesRow[] }>(`/dues?q=${encodeURIComponent(q)}`);
  async function send(file?: File) {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    setBusy(true); setError(undefined); setReport(undefined);
    try { setReport(await api<Report>("/dues/upload", { body: form })); dues.reload(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); if (input.current) input.current.value = ""; }
  }
  return (
    <section id="dues-upload" className="sheet mb-5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><h2>Dues list</h2><p className="text-soft">{count(dues.data?.total ?? 0)} records. CSV columns: property_id, owner_name, phone, amount_due, period, ward, and if known preferred_language, last_payment_date.</p><a className="mt-2 inline-block text-leaf underline" href="/templates/sophia-dues-template.csv" download>Download CSV template</a></div>
        <input ref={input} type="file" accept=".csv,text/csv" className="sr-only" tabIndex={-1} aria-label="Dues CSV file" onChange={(e) => send(e.target.files?.[0])} />
        <button className="btn" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Reading the file…" : "Upload CSV"}</button>
      </div>
      <div className="mt-3"><Problem text={error} /></div>
      {report && <div role="status" className="rounded-md bg-leaf-wash px-4 py-3">
        <p>{count(report.rows)} rows read: {count(report.new)} new, {count(report.updated)} updated, {count(report.unchanged)} unchanged, {count(report.rejected)} rejected.</p>
        {report.rejections.length > 0 && <ul className="mt-2 max-h-56 overflow-auto text-sm">{report.rejections.map((r) => <li key={r.row}>Row {r.row}{r.property_id && ` (${r.property_id})`}: {r.reason}</li>)}</ul>}
      </div>}
      <details className="mt-3"><summary className="text-leaf">See the records</summary>
        <input className="input mt-3 max-w-sm" placeholder="Search by owner or property ID" aria-label="Search records" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="mt-2 max-h-96 overflow-auto"><table className="table"><thead><tr><th>Owner</th><th>Property ID</th><th>Ward</th><th>Period</th><th className="num">Due</th><th>Phone</th></tr></thead>
          <tbody>{dues.data?.rows.map((d) => <tr key={d.id}><td>{d.owner}</td><td>{d.property_id}</td><td>{d.ward}</td><td>{d.period}</td><td className="num">{rupees(d.amount)}</td><td>{d.phone}</td></tr>)}</tbody></table></div>
      </details>
    </section>
  );
}

function Create({ wards, close, saved }: { wards: string[]; close: () => void; saved: () => void }) {
  const [error, setError] = useState<string>();
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const number = (k: string) => (f.get(k) ? Number(f.get(k)) : null);
    try {
      await api("/campaigns", { body: { name: f.get("name"), wards: f.getAll("wards"), period: f.get("period") || null, min_amount: number("min_amount"), max_amount: number("max_amount"), max_attempts: number("max_attempts"), calls_at_once: number("calls_at_once") } });
      saved();
    } catch (x) { setError((x as Error).message); }
  }
  return (
    <form onSubmit={submit} className="sheet mb-5 space-y-4 p-5">
      <h2>New campaign</h2>
      <Problem text={error} />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <label className="field"><span>Name</span><input className="input" name="name" required minLength={2} maxLength={120} autoFocus /></label>
        <label className="field"><span>Period, for example 2026-27</span><input className="input" name="period" maxLength={20} /></label>
        <label className="field"><span>Lowest amount (₹)</span><input className="input" name="min_amount" type="number" min={0} /></label>
        <label className="field"><span>Highest amount (₹)</span><input className="input" name="max_amount" type="number" min={0} /></label>
        <label className="field"><span>Attempts for each owner</span><input className="input" name="max_attempts" type="number" min={1} max={10} defaultValue={3} /></label>
        <label className="field"><span>Calls at the same time</span><input className="input" name="calls_at_once" type="number" min={1} max={100} defaultValue={2} /></label>
      </div>
      <fieldset><legend className="text-soft">Wards. Choose none to call all.</legend><div className="flex flex-wrap gap-x-5">{wards.map((w) => <label key={w} className="flex items-center gap-2 py-1"><input type="checkbox" name="wards" value={w} />{w}</label>)}</div></fieldset>
      <div className="flex gap-2"><button className="btn btn-main">Save campaign</button><button type="button" className="btn" onClick={close}>Cancel</button></div>
    </form>
  );
}
