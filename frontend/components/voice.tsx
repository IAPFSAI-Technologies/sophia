"use client";
import { Act } from "@/components/ui";
import type { useVoice, Voice } from "@/lib/voice";

export const inCall = (v: Voice) => v.phase !== "idle" && v.phase !== "ended";

export function describe(v: Voice): string {
  switch (v.phase) {
    case "idle": return "Ready to join.";
    case "microphone": return "Allow the microphone when the browser asks…";
    case "connecting": return "Connecting…";
    case "waiting": return "Connected. Waiting for Sophia to join…";
    case "reconnecting": return "The network dropped. Reconnecting…";
    case "ended": return "Call ended.";
  }
  if (v.interrupted) return "Interrupted. Sophia stopped and is listening to you.";
  if (v.agent === "speaking") return "Sophia is speaking. You can interrupt her at any time.";
  if (v.userSpeaking) return "Listening to you…";
  if (v.agent === "thinking") return "Sophia is about to answer…";
  return v.muted ? "Your microphone is off, so Sophia cannot hear you." : "Sophia is listening. Speak now.";
}

/** What is happening on the call, and its controls. */
export function VoicePanel({ call, onError }: { call: ReturnType<typeof useVoice>; onError: (text?: string) => void }) {
  const { voice: v, mute, hangUp, unblockSound } = call;
  const live = v.phase === "live";
  return (
    <div className="space-y-3">
      <p role="status" aria-live="polite" className="rounded-md bg-paper p-4">{describe(v)}</p>
      {live && <div className="flex gap-2 text-sm" aria-hidden="true">
        <Light on={v.agent === "speaking"} text="Sophia" />
        <Light on={v.userSpeaking && !v.muted} text={v.muted ? "You (muted)" : "You"} />
      </div>}
      {v.soundBlocked && <Act className="btn btn-main w-full" onError={onError} run={unblockSound}>Turn on the sound</Act>}
      {inCall(v) && <div className="flex gap-2">
        {live && <Act className="btn flex-1" onError={onError} run={() => mute(!v.muted)}>{v.muted ? "Unmute" : "Mute"}</Act>}
        <Act className="btn flex-1" onError={onError} run={hangUp}>Hang up</Act>
      </div>}
    </div>
  );
}

function Light({ on, text }: { on: boolean; text: string }) {
  return <span className={`flex items-center gap-2 rounded-full px-3 py-1 ${on ? "bg-leaf-wash text-leaf" : "bg-paper text-soft"}`}><span className={`size-2 rounded-full ${on ? "bg-leaf" : "bg-line"}`} />{text}</span>;
}
