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
      {adding && <Create wards={me.wards} hours={me.window} close={() => setAdding(false)} saved={() => { setAdding(false); list.reload(); }} />}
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
        <div><h2>{c.name}</h2><p className="text-soft">{f.wards?.length ? f.wards.join(", ") : "All wards"} · {amounts}{f.period ? ` · ${f.period}` : ""} · up to {String(c.rules.max_attempts)} attempts · {c.rules.test ? "Test: any time, consented numbers only" : `${c.rules.window_start} to ${c.rules.window_end}`}</p></div>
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

function Create({ wards, hours, close, saved }: { wards: string[]; hours: [string, string]; close: () => void; saved: () => void }) {
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [allWards, setAllWards] = useState(true);
  const [test, setTest] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const number = (k: string) => (f.get(k) ? Number(f.get(k)) : null);
    const min = number("min_amount");
    const max = number("max_amount");
    if (min !== null && max !== null && min > max) {
      setError("Minimum amount cannot be greater than maximum amount.");
      return;
    }
    if (!test && String(f.get("window_start")) >= String(f.get("window_end"))) {
      setError("Calling hours must end after they start.");
      return;
    }
    setBusy(true); setError(undefined);
    try {
      await api("/campaigns", { body: {
        name: f.get("name"), wards: allWards ? [] : f.getAll("wards"),
        period: f.get("period") || null, min_amount: min, max_amount: max,
        max_attempts: number("max_attempts") ?? 3,
        calls_at_once: number("calls_at_once") ?? 1,
        ...(test ? { test } : { window_start: f.get("window_start"), window_end: f.get("window_end") })
      }});
      saved();
    } catch (x) { setError((x as Error).message); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="sheet mb-5 space-y-5 p-5">
      <div>
        <p className="text-sm font-semibold text-leaf">CAMPAIGN SETUP · STEP 1 OF 1</p>
        <h2 className="mt-1 text-xl">Create a calling campaign</h2>
        <p className="text-soft mt-1">Choose which dues records to include and set safe calling limits. You can review the campaign before starting it.</p>
      </div>
      <Problem text={error} />
      <section className="rounded-lg border p-4 space-y-3">
        <div><h3 className="font-semibold">1. Campaign details</h3><p className="text-soft text-sm">Give this campaign a name your team will recognize.</p></div>
        <label className="field"><span>Campaign name</span><input className="input max-w-xl" name="name" required minLength={2} maxLength={120} placeholder="e.g. Ward 12 · Property tax follow-up" autoFocus /></label>
        <label className="field max-w-sm"><span>Tax period (optional)</span><input className="input" name="period" maxLength={20} placeholder="e.g. 2026-27" /><small className="text-soft">Leave blank to include records from every period.</small></label>
      </section>
      <section className="rounded-lg border p-4 space-y-3">
        <div><h3 className="font-semibold">2. Select who to call</h3><p className="text-soft text-sm">Only uploaded dues records that match these filters will be selected.</p></div>
        <label className="flex items-start gap-3">
          <input type="checkbox" checked={allWards} onChange={(e) => setAllWards(e.target.checked)} className="mt-1" />
          <span><strong>All wards</strong><small className="block text-soft">Include eligible records from every ward.</small></span>
        </label>
        {!allWards && <fieldset className="rounded-md bg-soft/30 p-3">
          <legend className="font-medium">Choose one or more wards</legend>
          {wards.length ? <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">{wards.map((w) => <label key={w} className="flex items-center gap-2"><input type="checkbox" name="wards" value={w} />{w}</label>)}</div> : <p className="text-sm text-soft">No wards are configured for your account yet. Ask an administrator to add wards.</p>}
        </fieldset>}
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="field"><span>Minimum dues amount (₹) · optional</span><input className="input" name="min_amount" type="number" min={0} step="1" placeholder="No minimum" /><small className="text-soft">Include owners owing this amount or more.</small></label>
          <label className="field"><span>Maximum dues amount (₹) · optional</span><input className="input" name="max_amount" type="number" min={0} step="1" placeholder="No maximum" /><small className="text-soft">Include owners owing up to this amount.</small></label>
        </div>
      </section>
      <section className="rounded-lg border p-4 space-y-3">
        <div><h3 className="font-semibold">3. Calling limits</h3><p className="text-soft text-sm">Start conservatively. These limits control retries and simultaneous calls.</p></div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="field"><span>Maximum attempts per owner</span><input className="input" name="max_attempts" type="number" min={1} max={10} defaultValue={3} required /><small className="text-soft">Total attempts for each selected owner (1–10).</small></label>
          <label className="field"><span>Maximum simultaneous calls</span><input className="input" name="calls_at_once" type="number" min={1} max={5} defaultValue={1} required /><small className="text-soft">How many calls may run at the same time. Demo default: 1.</small></label>
          <label className="field"><span>Start calling at (India time)</span><input className="input" type="time" name="window_start" defaultValue={hours[0]} disabled={test} required /></label>
          <label className="field"><span>Stop calling at (India time)</span><input className="input" type="time" name="window_end" defaultValue={hours[1]} disabled={test} required /></label>
        </div>
        <label className="flex items-start gap-3">
          <input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} className="mt-1" />
          <span><strong>Test campaign</strong><small className="block text-soft">Runs at any time, on Sundays and holidays too. It only rings real phones that are on the consent list, never other owners.</small></span>
        </label>
      </section>
      <div className="rounded-md bg-leaf-wash p-3 text-sm">
        <strong>Before starting:</strong> Save creates a draft only. Review the selected records and confirm authorization, consent and calling hours before pressing Start. Use synthetic or consented numbers for demos.
      </div>
      <div className="flex flex-wrap gap-2">
        <button className="btn btn-main" disabled={busy}>{busy ? "Saving…" : "Save draft campaign"}</button>
        <button type="button" className="btn" disabled={busy} onClick={close}>Cancel</button>
      </div>
    </form>
  );
}
