"use client";
import Link from "next/link";
import type { Room } from "livekit-client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { canManage, useMe } from "@/components/shell";
import { Act, Page, Problem } from "@/components/ui";
import { api, label, rupees, useLoad, type DuesRow } from "@/lib/api";

type Turn = { who: "agent" | "owner"; text: string };
type Live = { id: string; kind: "text" | "voice" | "phone"; status: string };

export default function TryCall() {
  const me = useMe();
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState<DuesRow>();
  const [language, setLanguage] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [live, setLive] = useState<Live>();
  const [ended, setEnded] = useState<string>();
  const [error, setError] = useState<string>();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const room = useRef<Room | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const dues = useLoad<{ total: number; rows: DuesRow[] }>(`/dues?q=${encodeURIComponent(q)}`);
  const pick = chosen ?? dues.data?.rows[0];

  useEffect(() => { bottom.current?.scrollIntoView({ block: "nearest" }); }, [turns]);
  useEffect(() => () => { room.current?.disconnect(); }, []);
  useEffect(() => {
    if (!live || live.kind === "text") return;
    const timer = setInterval(() => api<{ state: string }>(`/calls/${live.id}/state`).then((s) => {
      if (s.state === "ended") { room.current?.disconnect(); room.current = null; setEnded(live.id); setLive(undefined); }
    }, () => {}), 1500);
    return () => clearInterval(timer);
  }, [live]);

  const begin = () => { setTurns([]); setEnded(undefined); };
  const body = () => ({ dues_id: pick!.id, language: language || null });

  async function typed() {
    begin();
    const r = await api<{ call_id: string; text: string }>("/try/text", { body: body() });
    setTurns([{ who: "agent", text: r.text }]);
    setLive({ id: r.call_id, kind: "text", status: "" });
  }
  async function voice() {
    begin();
    const { Room, RoomEvent, Track } = await import("livekit-client");
    // Ask for the microphone first, so a refusal does not leave an empty call behind.
    (await navigator.mediaDevices.getUserMedia({ audio: true }).catch(() => { throw new Error("The microphone is blocked. Allow it in the browser and try again."); })).getTracks().forEach((t) => t.stop());
    const r = await api<{ call_id: string; url: string; token: string }>("/try/voice", { body: body() });
    const next = new Room();
    room.current = next;
    next.on(RoomEvent.TrackSubscribed, (track) => { if (track.kind === Track.Kind.Audio) document.body.appendChild(track.attach()); });
    next.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((el) => el.remove()));
    await next.connect(r.url, r.token);
    await next.localParticipant.setMicrophoneEnabled(true, { echoCancellation: true, noiseSuppression: true });
    setLive({ id: r.call_id, kind: "voice", status: "You are on the call. Speak normally; you can interrupt." });
  }
  async function phone() {
    begin();
    if (!window.confirm(`Ring ${pick!.owner} at ${pick!.phone}?`)) return;
    const r = await api<{ call_id: string }>("/try/phone", { body: body() });
    setLive({ id: r.call_id, kind: "phone", status: "Ringing the phone. The result appears here when the call ends." });
  }
  async function say(line: string) {
    if (!live) return;
    setBusy(true);
    setError(undefined);
    if (line) setTurns((t) => [...t, { who: "owner", text: line }]);
    setText("");
    try {
      const r = await api<{ text: string; ended: boolean }>(`/try/text/${live.id}/say`, { body: { text: line } });
      setTurns((t) => [...t, { who: "agent", text: r.text }]);
      if (r.ended) { setEnded(live.id); setLive(undefined); }
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function hangUp() {
    if (!live) return;
    if (live.kind === "text") { await api(`/try/text/${live.id}/hang-up`, { method: "POST" }); setEnded(live.id); setLive(undefined); } else await room.current?.disconnect();
  }

  return (
    <Page title="Test call">
      <Problem text={error ?? dues.error} />
      <div className="grid items-start gap-5 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section className="sheet space-y-4 p-5">
          <label className="field"><span>Find an owner</span><input className="input" value={q} disabled={!!live} placeholder="Name or property ID" onChange={(e) => { setQ(e.target.value); setChosen(undefined); }} /></label>
          <label className="field"><span>Owner</span>
            <select className="input" disabled={!!live} value={pick?.id ?? ""} onChange={(e) => setChosen(dues.data?.rows.find((d) => d.id === Number(e.target.value)))}>
              {dues.data?.rows.map((d) => <option key={d.id} value={d.id}>{d.owner}, {rupees(d.amount)}, {d.ward}</option>)}
            </select></label>
          <label className="field"><span>First language</span><select className="input" disabled={!!live} value={language} onChange={(e) => setLanguage(e.target.value)}><option value="">{pick ? `On record: ${label(pick.language)}` : "On record"}</option><option value="kn">Kannada</option><option value="hi">Hindi</option><option value="en">English</option></select></label>
          {live ? <Act className="btn w-full" onError={setError} run={hangUp}>Hang up</Act> : <div className="space-y-2">
            <Act className="btn btn-main w-full" disabled={!pick} onError={setError} run={typed}>Type the call</Act>
            <Act className="btn w-full" disabled={!pick || !me.voice_ready} onError={setError} run={voice}>Talk with the microphone</Act>
            {canManage(me) && <Act className="btn w-full" disabled={!pick || !me.phone_ready} onError={setError} run={phone}>Ring the phone</Act>}
            {!me.voice_ready ? <p className="text-sm text-soft">Voice needs the LiveKit and Sarvam keys in backend/.env. The README has the steps.</p> : !me.phone_ready && <p className="text-sm text-soft">Phone calls need a SIP trunk in backend/.env. The README has the steps.</p>}
          </div>}
        </section>
        <section className="sheet flex min-h-96 flex-col p-5">
          <ol className="flex-1 space-y-3" aria-live="polite">
            {!turns.length && <li className="grid h-64 place-items-center text-center text-soft">{live?.status ?? "Play the owner and see how the agent answers. Write in Kannada, Hindi, English or a mix, in any script."}</li>}
            {turns.map((t, i) => <li key={i} className={`max-w-[60ch] rounded-lg px-4 py-2.5 ${t.who === "owner" ? "ml-auto w-fit bg-leaf-wash" : "bg-paper"}`}><span className="block text-sm text-soft">{t.who === "owner" ? "You" : "Agent"}</span>{t.text}</li>)}
          </ol>
          <div ref={bottom} />
          {ended && <p role="status" className="mt-4 rounded-md bg-leaf-wash px-4 py-3">The call is saved. <Link className="font-medium text-leaf underline" href={`/call?id=${ended}`}>See what was recorded</Link></p>}
          {live?.kind === "text" && <form className="mt-4 flex gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); if (text.trim()) say(text.trim()); }}>
            <input className="input" aria-label="What the owner says" placeholder="What the owner says" maxLength={500} value={text} autoFocus onChange={(e) => setText(e.target.value)} />
            <button className="btn btn-main" disabled={busy || !text.trim()}>Say</button><button type="button" className="btn" disabled={busy} onClick={() => say("")}>Stay silent</button>
          </form>}
        </section>
      </div>
    </Page>
  );
}
