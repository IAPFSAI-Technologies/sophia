"use client";
import { useState } from "react";
import Link from "next/link";
import { useMe } from "@/components/shell";
import { Empty, Page, Problem, Waiting, WardPick } from "@/components/ui";
import { addDays, count, label, paise, query, rupees, shortDay, useLoad, type Campaign, type Dash } from "@/lib/api";

export default function Dashboard() {
  const me = useMe();
  const [ward, setWard] = useState("");
  const [campaign, setCampaign] = useState("");
  const [start, setStart] = useState(addDays(me.today, -29));
  const [end, setEnd] = useState(me.today);
  const campaigns = useLoad<Campaign[]>("/campaigns");
  const { data: d, error } = useLoad<Dash>(start && end && start <= end ? `/dashboard${query({ ward, campaign, start, end })}` : null, 30000);
  const t = d?.totals;
  return (
    <Page title="Dashboard" actions={<>
      {["administrator", "supervisor"].includes(me.role) && <Link className="btn btn-main" href="/campaigns#dues-upload">Upload property CSV</Link>}
      <WardPick wards={me.wards} value={ward} onChange={setWard} />
      <label className="field"><span>Campaign</span><select className="input min-w-44" value={campaign} onChange={(e) => setCampaign(e.target.value)}><option value="">All campaigns</option>{campaigns.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      <label className="field"><span>From</span><input className="input" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} /></label>
      <label className="field"><span>To</span><input className="input" type="date" value={end} min={start} onChange={(e) => setEnd(e.target.value)} /></label>
    </>}>
      <Problem text={error ?? (start > end ? "The first date is after the last date." : undefined)} />
      {!d || !t ? !error && <Waiting what="the numbers" /> : <>
        <section className="sheet mb-5 grid gap-x-8 gap-y-5 p-5 sm:grid-cols-2 lg:grid-cols-4">
          <Figure name="Owners with dues" value={count(t.owners)} more={`${rupees(t.dues)} due`} />
          <Figure name="Owners called" value={count(t.attempted)} more={`${count(t.calls)} calls made`} />
          <Figure name="Owners spoken to" value={count(t.connected)} more={t.attempted ? `${Math.round((t.connected / t.attempted) * 100)}% of those called` : ""} />
          <Figure name="Amount promised" value={rupees(t.promised)} more="From owners who will pay" />
          <Figure name="Paid after a call" value={rupees(t.paid_after)} more={`${count(t.paid_owners)} owners`} />
          <Figure name="Cost per owner spoken to" value={t.cost_per_contact === null ? "–" : paise(t.cost_per_contact)} more={`${paise(t.cost)} in all, estimated`} />
          <Figure name="Usual reply gap" value={t.reply_gap_ms ? `${(t.reply_gap_ms / 1000).toFixed(1)} s` : "–"} more={t.reply_gap_ms ? "Target: under 1.5 s" : "Measured on voice calls"} />
        </section>
        {!t.calls ? <Empty>No calls in this period.</Empty> : <div className="mb-5 grid gap-5 lg:grid-cols-2"><Outcomes data={d.outcomes} /><Days days={d.days} /></div>}
        <section className="sheet overflow-x-auto">
          <h2 className="px-5 pt-5">By ward</h2>
          <p className="px-5 pb-2 text-soft">Wards marked “not called” show what happens without calls.</p>
          <table className="table"><thead><tr><th>Ward</th><th className="num">Owners</th><th className="num">Dues</th><th className="num">Called</th><th className="num">Spoken to</th><th className="num">Promised</th><th className="num">Paid after a call</th><th className="num">Owners who paid</th></tr></thead>
            <tbody>{d.wards.map((w) => <tr key={w.ward}><td>{w.ward}{w.control && <span className="block text-sm text-soft">Not called, for comparison</span>}</td><td className="num">{count(w.owners)}</td><td className="num">{rupees(w.dues)}</td><td className="num">{count(w.attempted)}</td><td className="num">{count(w.connected)}</td><td className="num">{rupees(w.promised)}</td><td className="num">{rupees(w.paid_after)}</td><td className="num">{count(w.paid_in_period)}</td></tr>)}</tbody></table>
        </section>
      </>}
    </Page>
  );
}

function Figure({ name, value, more }: { name: string; value: string; more: string }) {
  return <div><p className="text-soft">{name}</p><p className="text-2xl font-semibold">{value}</p><p className="text-sm text-soft">{more}</p></div>;
}

function Outcomes({ data }: { data: Record<string, number> }) {
  const rows = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const top = Math.max(...rows.map((r) => r[1]), 1);
  const all = rows.reduce((n, r) => n + r[1], 0);
  return (
    <section className="sheet p-5">
      <h2 className="mb-4">What owners said</h2>
      <ul className="space-y-2">{rows.map(([k, n]) => (
        <li key={k} className="group relative grid grid-cols-[9.5rem_1fr] items-center gap-3 outline-none" tabIndex={0} aria-label={`${label(k)}: ${n} calls`}>
          <span>{label(k)}</span>
          <span className="flex items-center gap-2"><span className="h-4 rounded-r bg-[var(--chart-1)] group-hover:opacity-80" style={{ width: `calc(${(n / top) * 100}% - 2.5rem)`, minWidth: 3 }} /><span className="tabular-nums">{n}</span></span>
          <Tip>{Math.round((n / all) * 100)}% of {all} calls</Tip>
        </li>))}
      </ul>
    </section>
  );
}

function Tip({ children }: { children: React.ReactNode }) {
  return <span className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 hidden -translate-x-1/2 rounded bg-ink px-2.5 py-1 text-sm whitespace-nowrap text-white group-hover:block group-focus-visible:block">{children}</span>;
}

function Days({ days }: { days: Dash["days"] }) {
  const top = Math.max(...days.map((x) => x.calls), 1);
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find((s) => s * 4 >= top) ?? Math.ceil(top / 4);
  const max = Math.max(step * Math.ceil(top / step), step);
  const every = Math.ceil(days.length / 7);
  return (
    <section className="sheet p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2"><h2>Calls each day</h2>
        <p className="flex gap-4 text-sm"><Key color="--chart-1" name="Calls made" /><Key color="--chart-2" name="Owner answered" /></p></div>
      <div className="flex gap-2">
        <div className="relative w-8 text-right text-sm text-soft tabular-nums">{Array.from({ length: max / step + 1 }, (_, i) => <span key={i} className="absolute right-0 translate-y-1/2" style={{ bottom: `${((i * step) / max) * 100}%` }}>{i * step}</span>)}</div>
        <div className="relative flex h-44 flex-1 items-end gap-1 border-b border-[#aebab4]">
          {Array.from({ length: max / step }, (_, i) => <span key={i} className="absolute inset-x-0 border-t border-line" style={{ bottom: `${(((i + 1) * step) / max) * 100}%` }} />)}
          {days.map((x) => (
            <div key={x.day} className="group relative z-[1] flex h-full flex-1 items-end justify-center gap-0.5 outline-none" tabIndex={0} aria-label={`${shortDay(x.day)}: ${x.calls} calls, ${x.connected} answered`}>
              <span className="w-full max-w-5 rounded-t bg-[var(--chart-1)]" style={{ height: `${(x.calls / max) * 100}%` }} /><span className="w-full max-w-5 rounded-t bg-[var(--chart-2)]" style={{ height: `${(x.connected / max) * 100}%` }} />
              <Tip>{shortDay(x.day)}: {x.calls} calls, {x.connected} answered</Tip>
            </div>))}
        </div>
      </div>
      <div className="mt-1 ml-10 flex gap-1 text-sm text-soft">{days.map((x, i) => <span key={x.day} className="flex-1 text-center whitespace-nowrap">{i % every === 0 ? shortDay(x.day) : ""}</span>)}</div>
      <details className="mt-3 text-sm"><summary className="text-leaf">Show as a table</summary>
        <table className="table mt-2"><thead><tr><th>Day</th><th className="num">Calls made</th><th className="num">Owner answered</th></tr></thead><tbody>{days.map((x) => <tr key={x.day}><td>{shortDay(x.day)}</td><td className="num">{x.calls}</td><td className="num">{x.connected}</td></tr>)}</tbody></table>
      </details>
    </section>
  );
}

function Key({ color, name }: { color: string; name: string }) {
  return <span className="flex items-center gap-1.5"><span className="size-3 rounded-sm" style={{ background: `var(${color})` }} />{name}</span>;
}
