"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";
import { CallTable } from "@/components/calltable";
import { canEdit, useMe } from "@/components/shell";
import { Act, Page, Problem, result, Tags, Waiting } from "@/components/ui";
import { api, day, FLAGS, label, length, moment, OUTCOMES, paise, REASONS, REQUESTS, rupees, useLoad, type CallDetail } from "@/lib/api";

export default function CallPage() {
  return <Suspense fallback={<Waiting what="the call" />}><Detail /></Suspense>;
}

const shown = (v: unknown) => (Array.isArray(v) ? v.map((x) => label(x)).join(", ") || "none" : typeof v === "string" ? (/^\d{4}-/.test(v) ? day(v) : label(v)) : "none");

function Detail() {
  const id = useSearchParams().get("id");
  const me = useMe();
  const [error, setError] = useState<string>();
  const [audio, setAudio] = useState<string>();
  const [fixing, setFixing] = useState(false);
  const { data: c, error: failed, reload } = useLoad<CallDetail>(id ? `/calls/${encodeURIComponent(id)}` : null);
  if (!c) return failed || !id ? <Problem text={failed ?? "No call was chosen."} /> : <Waiting what="the call" />;
  const facts: [string, string | null][] = [
    ["Promised date", c.promised_date && day(c.promised_date)], ["Says paid on", c.paid_date && day(c.paid_date)], ["Reason", c.reason && label(c.reason)], ["Call back at", c.callback_at && moment(c.callback_at)],
    ["Language", c.language && label(c.language)], ["Length", c.seconds ? length(c.seconds) : null], ["Reply gap", c.reply_gap_ms ? `${(c.reply_gap_ms / 1000).toFixed(1)} s usual, ${((c.reply_gap_max_ms ?? 0) / 1000).toFixed(1)} s longest` : null], ["Estimated cost", Number(c.cost) ? paise(c.cost) : null],
  ];
  return (
    <Page title={c.owner} actions={canEdit(me) && ["completed", "dropped"].includes(c.call_status ?? "") && !fixing && <button className="btn" onClick={() => setFixing(true)}>Correct the outcome</button>}>
      <Problem text={error ?? failed} />
      <p className="-mt-3 mb-5 text-soft">{c.phone} · {label(c.channel)} · {label(c.kind)} · {moment(c.at)}</p>
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <section className="sheet p-5" id="transcript">
          {c.has_recording && <div id="recording" className="mb-5">
            {audio ? <audio controls autoPlay src={audio} className="w-full" onError={() => { setAudio(undefined); setError("The recording could not be played. The link may have expired; try again."); }} />
              : <Act onError={setError} run={async () => setAudio((await api<{ url: string }>(`/calls/${c.id}/recording-link`, { method: "POST" })).url)}>Play the recording</Act>}
          </div>}
          <h2 className="mb-3">Transcript</h2>
          {!c.turns.length && <p className="text-soft">Nothing was said on this call.</p>}
          <ol className="space-y-3">
            {c.turns.map((t, i) => (
              <li key={i} className={`max-w-[60ch] rounded-lg px-4 py-2.5 ${t.who === "owner" ? "ml-auto w-fit bg-leaf-wash" : "bg-paper"}`}>
                <span className="block text-sm text-soft">{t.who === "owner" ? "Owner" : "Agent"}</span>{t.text}{t.interrupted && <span className="block text-sm text-soft">Cut off here: the owner spoke</span>}
              </li>
            ))}
          </ol>
        </section>
        <div className="space-y-5">
          {fixing && <Correct call={c} close={() => setFixing(false)} saved={() => { setFixing(false); reload(); }} />}
          <section className="sheet p-5">
            <p className="text-xl font-semibold">{result(c)}</p>
            <p className="mt-1 whitespace-pre-line">{c.corrected && "The agent’s summary: "}{c.summary}</p>
            {c.owner_words && <p className="mt-2 text-soft">Owner said: “{c.owner_words}”</p>}
            <div className="mt-3"><Tags call={c} /></div>
            <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">{facts.filter(([, v]) => v).map(([k, v]) => <div key={k} className="contents"><dt className="text-soft">{k}</dt><dd>{v}</dd></div>)}</dl>
          </section>
          <section className="sheet p-5">
            <h2 className="mb-2">Dues on this call</h2>
            {c.properties.map((p) => <p key={p.property_id + p.period} className="flex justify-between gap-3 py-1"><span>{p.property_id}<span className="block text-sm text-soft">{p.ward}, {p.period}</span></span><span className="tabular-nums">{rupees(p.amount)}</span></p>)}
          </section>
          {c.corrections.length > 0 && <section className="sheet p-5">
            <h2 className="mb-2">Corrections</h2>
            {c.corrections.map((x, i) => <div key={i} className="py-1.5"><p>{Object.entries(x.changes).map(([k, [a, b]]) => `${label(k)}: ${shown(a)} → ${shown(b)}`).join(". ")}</p><p className="text-sm text-soft">{x.by}, {moment(x.at)}: {x.why}</p></div>)}
            {c.original && <p className="mt-2 text-sm text-soft">The agent first recorded: {shown(c.original.main_outcome)}</p>}
          </section>}
        </div>
      </div>
      {c.history.length > 0 && <section className="mt-7"><h2 className="mb-3">Other calls about these properties</h2><CallTable rows={c.history} /></section>}
    </Page>
  );
}

function Correct({ call, close, saved }: { call: CallDetail; close: () => void; saved: () => void }) {
  const [outcome, setOutcome] = useState(call.outcome ?? "unclear");
  const [error, setError] = useState<string>();
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      await api(`/calls/${call.id}/correct`, { body: { main_outcome: outcome, promised_date: (outcome === "will_pay" && f.get("promised_date")) || null, reason: f.get("reason") || null, flags: f.getAll("flags"), requests: f.getAll("requests"), why: f.get("why") } });
      saved();
    } catch (x) { setError((x as Error).message); }
  }
  const boxes = (name: "flags" | "requests", all: string[]) => all.map((x) => <label key={x} className="flex items-center gap-2 py-0.5"><input type="checkbox" name={name} value={x} defaultChecked={call[name].includes(x)} />{label(x)}</label>);
  return (
    <form onSubmit={submit} className="sheet space-y-4 p-5">
      <h2>Correct the outcome</h2>
      <Problem text={error} />
      <label className="field"><span>Outcome</span><select className="input" value={outcome} onChange={(e) => setOutcome(e.target.value)}>{OUTCOMES.map((o) => <option key={o} value={o}>{label(o)}</option>)}</select></label>
      {outcome === "will_pay" && <label className="field"><span>Promised date</span><input className="input" type="date" name="promised_date" defaultValue={call.promised_date ?? ""} /></label>}
      <label className="field"><span>Reason</span><select className="input" name="reason" defaultValue={call.reason ?? ""}><option value="">None given</option>{REASONS.map((o) => <option key={o} value={o}>{label(o)}</option>)}</select></label>
      <fieldset><legend className="text-soft">What the record needs</legend>{boxes("flags", FLAGS)}</fieldset>
      <fieldset><legend className="text-soft">What the owner asked for</legend>{boxes("requests", REQUESTS)}</fieldset>
      <label className="field"><span>Why are you changing it?</span><input className="input" name="why" required minLength={3} maxLength={500} /></label>
      <div className="flex gap-2"><button className="btn btn-main">Save correction</button><button type="button" className="btn" onClick={close}>Cancel</button></div>
    </form>
  );
}
