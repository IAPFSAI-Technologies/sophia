"use client";

import { useEffect, useRef, useState } from "react";
import type { Room } from "livekit-client";

export default function JoinCall() {
  const [invite, setInvite] = useState("");
  const [status, setStatus] = useState("Checking invitation…");
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  const room = useRef<Room | null>(null);
  const audioTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const heardAgentAudio = useRef(false);

  useEffect(() => {
    setInvite(new URLSearchParams(window.location.search).get("invite") ?? "");
    return () => { if (audioTimer.current) clearTimeout(audioTimer.current); room.current?.disconnect(); };
  }, []);

  async function join() {
    if (!invite) { setError("This invitation link is incomplete."); return; }
    setError("");
    setStatus("Requesting microphone permission…");
    try {
      const permission = await navigator.mediaDevices.getUserMedia({ audio: true });
      permission.getTracks().forEach((track) => track.stop());
      const response = await fetch(`/api/simulations/invitations/${encodeURIComponent(invite)}`, { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? "Could not join this call.");
      const { Room, RoomEvent, Track } = await import("livekit-client");
      const next = new Room();
      room.current = next;
      next.on(RoomEvent.ParticipantConnected, (participant) => {
        if (participant.identity !== "owner") setStatus("Sophia agent joined. Waiting for its first response…");
      });
      next.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === Track.Kind.Audio) {
          heardAgentAudio.current = true;
          if (audioTimer.current) clearTimeout(audioTimer.current);
          setStatus("Sophia is connected. You can speak now.");
          const element = track.attach();
          element.autoplay = true;
          element.setAttribute("playsinline", "true");
          document.body.appendChild(element);
          void element.play().catch(() => setError("Audio is connected but playback was blocked. Turn up media volume and tap the page once."));
        }
      });
      next.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((element) => element.remove()));
      next.on(RoomEvent.Disconnected, () => { setConnected(false); setStatus("Call ended."); });
      setStatus("Connecting to Sophia…");
      await next.connect(data.url, data.token);
      await next.localParticipant.setMicrophoneEnabled(true, { echoCancellation: true, noiseSuppression: true, autoGainControl: true });
      setConnected(true);
      setStatus("Connected to the call room. Waiting for Sophia to join…");
      heardAgentAudio.current = false;
      audioTimer.current = setTimeout(() => {
        if (!heardAgentAudio.current) {
          setStatus("You are connected, but Sophia has not sent any audio. The voice agent worker may be offline or not registered.");
        }
      }, 12000);
    } catch (e) {
      setStatus("Not connected");
      setError(e instanceof Error ? e.message : "Could not connect. Check microphone and internet access.");
    }
  }

  async function hangUp() {
    if (audioTimer.current) clearTimeout(audioTimer.current);
    await room.current?.disconnect();
    room.current = null;
    setConnected(false);
    setStatus("Call ended.");
  }

  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <section className="sheet w-full max-w-lg space-y-5 p-7">
        <div>
          <p className="text-sm text-soft">Sophia · Browser voice call</p>
          <h1 className="mt-2 text-2xl font-semibold">Join the call</h1>
          <p className="mt-2 text-sm text-soft">Allow microphone access, then join. This call is through your browser; it will not dial your phone number.</p>
        </div>
        <p role="status" aria-live="polite" className="rounded-md bg-paper p-4">{status}</p>
        {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{error}</p>}
        {!connected
          ? <button className="btn btn-main w-full" disabled={!invite} onClick={join}>Join call</button>
          : <button className="btn w-full" onClick={hangUp}>Hang up</button>}
        <p className="text-xs text-soft">Use headphones where possible. You can leave at any time by hanging up or closing this page.</p>
      </section>
    </main>
  );
}
