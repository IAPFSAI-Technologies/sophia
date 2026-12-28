"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { inCall, VoicePanel } from "@/components/voice";
import { api } from "@/lib/api";
import { useVoice } from "@/lib/voice";

export default function JoinPage() {
  return <Suspense><JoinCall /></Suspense>;
}

function JoinCall() {
  const invite = useSearchParams().get("invite") ?? "";
  const [error, setError] = useState<string>();
  const call = useVoice();

  async function join() {
    setError(undefined);
    await call.start(() => api(`/simulations/invitations/${encodeURIComponent(invite)}`, { method: "POST" }), setError);
  }

  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <section className="sheet w-full max-w-lg space-y-5 p-7">
        <div>
          <p className="text-sm text-soft">Sophia · Browser voice call</p>
          <h1 className="mt-2 text-2xl font-semibold">Join the call</h1>
          <p className="mt-2 text-sm text-soft">Allow microphone access, then join. This call is through your browser; it will not dial your phone number.</p>
        </div>
        {invite ? <VoicePanel call={call} onError={setError} /> : <p role="alert" className="rounded-md bg-alert-wash p-3 text-sm text-alert">This invitation link is incomplete. Ask the officer for a new link.</p>}
        {error && <p role="alert" className="rounded-md bg-alert-wash p-3 text-sm text-alert">{error}</p>}
        {!inCall(call.voice) && <button className="btn btn-main w-full" disabled={!invite} onClick={join}>{call.voice.phase === "ended" ? "Join again" : "Join call"}</button>}
        <p className="text-xs text-soft">Use headphones where possible. You can leave at any time by hanging up or closing this page.</p>
      </section>
    </main>
  );
}
