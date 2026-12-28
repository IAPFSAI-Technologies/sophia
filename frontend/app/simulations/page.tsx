"use client";
import Link from "next/link";
import type { Room } from "livekit-client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { canManage, useMe } from "@/components/shell";
import { Act, Page, Problem } from "@/components/ui";
import { api, rupees, useLoad, type DuesRow } from "@/lib/api";

type Turn = { who: "agent" | "owner"; text: string };
type Live = { id: string; kind: "text" | "voice" | "phone"; status: string };

export default function CallSimulatorPage() {
  const me = useMe();
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState<DuesRow>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [live, setLive] = useState<Live>();
  const [ended, setEnded] = useState<string>();
  const [error, setError] = useState<string>();
  const [inviteUrl, setInviteUrl] = useState<string>();
  const [inviteEmail, setInviteEmail] = useState("");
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
  const body = () => ({ dues_id: pick!.id });
  async function typed() {
    begin();
    const r = await api<{ call_id: string; text: string }>("/simulations/text", { body: body() });
    setTurns([{ who: "agent", text: r.text }]);
    setLive({ id: r.call_id, kind: "text", status: "" });
  }
  async function voice() {
    begin();
    const { Room, RoomEvent, Track } = await import("livekit-client");
    // Ask for the microphone first, so a refusal does not leave an empty call behind.
    (await navigator.mediaDevices.getUserMedia({ audio: true }).catch(() => { throw new Error("The microphone is blocked. Allow it in the browser and try again."); })).getTracks().forEach((t) => t.stop());
    const r = await api<{ call_id: string; url: string; token: string }>("/simulations/voice", { body: body() });
    const next = new Room();
    room.current = next;
    next.on(RoomEvent.TrackSubscribed, (track) => { if (track.kind === Track.Kind.Audio) document.body.appendChild(track.attach()); });
    next.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((el) => el.remove()));
    // A connected browser is not a connected AI call. Wait until Sophia's worker
    // joins the room before telling the officer to speak.
    let resolveAgent!: () => void;
    let rejectAgent!: (error: Error) => void;
    const agentJoined = new Promise<void>((resolve, reject) => { resolveAgent = resolve; rejectAgent = reject; });
    const onParticipant = (participant: { identity: string }) => { if (participant.identity !== "owner") resolveAgent(); };
    next.on(RoomEvent.ParticipantConnected, onParticipant);
    const agentTimeout = setTimeout(() => rejectAgent(new Error("Sophia's AI worker did not join this call. The voice agent service must be running.")), 20000);
    try {
      await next.connect(r.url, r.token);
      if ([...next.remoteParticipants.values()].some((participant) => participant.identity !== "owner")) resolveAgent();
      await agentJoined;
      await next.localParticipant.setMicrophoneEnabled(true, { echoCancellation: true, noiseSuppression: true, autoGainControl: true });
      setLive({ id: r.call_id, kind: "voice", status: "Sophia is connected. She will greet first; reply as the property owner." });
    } catch (error) {
      await next.disconnect();
      room.current = null;
      throw error;
    } finally {
      clearTimeout(agentTimeout);
      next.off(RoomEvent.ParticipantConnected, onParticipant);
    }
  }
  async function createInvite() {
    begin();
    setInviteUrl(undefined);
    const result = await api<{ invite_url: string }>("/simulations/invitations", { body: body() });
    setInviteUrl(result.invite_url);
  }
  async function phone() {
    begin();
    if (!window.confirm(`Ring ${pick!.owner} at ${pick!.phone}?`)) return;
    const r = await api<{ call_id: string }>("/simulations/phone", { body: body() });
    setLive({ id: r.call_id, kind: "phone", status: "Ringing the phone. The result appears here when the call ends." });
  }
  async function say(line: string) {
    if (!live) return;
    setBusy(true);
    setError(undefined);
    if (line) setTurns((t) => [...t, { who: "owner", text: line }]);
    setText("");
    try {
      const r = await api<{ text: string; ended: boolean }>(`/simulations/text/${live.id}/messages`, { body: { text: line } });
      setTurns((t) => [...t, { who: "agent", text: r.text }]);
      if (r.ended) { setEnded(live.id); setLive(undefined); }
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function hangUp() {
    if (!live) return;
    if (live.kind === "text") { await api(`/simulations/text/${live.id}/end`, { method: "POST" }); setEnded(live.id); setLive(undefined); } else await room.current?.disconnect();
  }

  return (
    <Page title="Call simulator">
      <Problem text={error ?? dues.error} />
      <div className="grid items-start gap-5 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section className="sheet space-y-4 p-5">
          <label className="field"><span>Search owner or property (optional)</span><input className="input" value={q} disabled={!!live} placeholder="Type owner name or property ID" onChange={(e) => { setQ(e.target.value); setChosen(undefined); }} /></label>
          <label className="field"><span>Select owner / property</span>
            <select className="input" disabled={!!live} value={pick?.id ?? ""} onChange={(e) => setChosen(dues.data?.rows.find((d) => d.id === Number(e.target.value)))}>
              {dues.data?.rows.map((d) => <option key={d.id} value={d.id}>{d.owner}, {rupees(d.amount)}, {d.ward}</option>)}
            </select></label>
          <p className="text-sm text-soft">Language is detected automatically from the owner’s first clear response. Sophia can switch languages during the conversation.</p>
          {!dues.data?.rows.length && !dues.error && <div className="rounded-md bg-note-wash px-3 py-3 text-sm"><p>No owner/property records are in this database yet. An administrator can upload an authorized dues CSV from Campaigns.</p><Link className="mt-2 inline-block font-medium text-leaf underline" href="/campaigns#dues-upload">Go to CSV upload</Link></div>}
          {dues.data?.rows.length ? <p className="text-xs text-soft">{dues.data.total} owner/property records available. Select one below to start an AI voice or text simulation.</p> : null}
          {live ? <Act className="btn w-full" onError={setError} run={hangUp}>Hang up</Act> : <div className="space-y-2">
            <Act className="btn btn-main w-full" disabled={!pick} onError={setError} run={typed}>Type the call</Act>
            <Act className="btn w-full" disabled={!pick || !me.voice_ready} onError={setError} run={voice}>Start AI voice conversation</Act>
            <Act className="btn w-full" disabled={!pick || !me.voice_ready} onError={setError} run={createInvite}>Create browser call link</Act>
            {canManage(me) && <Act className="btn w-full" disabled={!pick || !me.phone_ready} onError={setError} run={phone}>Ring the phone</Act>}
            {!me.voice_ready ? <p className="text-sm text-soft">Voice needs the LiveKit and Sarvam keys in backend/.env. The README has the steps.</p> : !me.phone_ready && <p className="text-sm text-soft">Phone calls need a SIP trunk in backend/.env. The README has the steps.</p>}
          </div>}
        </section>
        <section className="sheet flex min-h-96 flex-col p-5">
          {inviteUrl && <div className="mb-4 rounded-lg bg-paper p-4"><p className="font-medium">Invitation link · valid for 15 minutes</p><p className="my-2 break-all text-sm">{inviteUrl}</p><div className="flex flex-wrap gap-2">
              <button className="btn btn-main" onClick={() => navigator.clipboard.writeText(inviteUrl).then(() => setError(undefined), () => setError("Copy failed. Select and copy the link manually."))}>Copy link</button>
              <button className="btn" onClick={() => window.open("https://wa.me/?text=" + encodeURIComponent("You are invited to a Sophia browser voice call. Open this link and press Join call: " + inviteUrl), "_blank", "noopener,noreferrer")}>Share on WhatsApp</button>
              <input className="input min-w-0 flex-1" type="email" placeholder="Client email address" aria-label="Client email address" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} /><button className="btn" disabled={!/^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/.test(inviteEmail)} onClick={() => window.location.href = "mailto:" + encodeURIComponent(inviteEmail) + "?subject=" + encodeURIComponent("Invitation to a Sophia voice call") + "&body=" + encodeURIComponent("You are invited to a Sophia browser voice call. Open this link and press Join call:\\n\\n" + inviteUrl + "\\n\\nThis link expires in 15 minutes.")}>Email invitation</button>
            </div><p className="mt-2 text-xs text-soft">The person must open the link and press Join call. This does not ring their mobile number.</p></div>}
          <ol className="flex-1 space-y-3" aria-live="polite">
            {!turns.length && <li className="grid h-64 place-items-center text-center text-soft">{live?.status ?? "Start a conversation with Sophia. She speaks first; respond as the property owner in Kannada, Hindi, English or a mix."}</li>}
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
