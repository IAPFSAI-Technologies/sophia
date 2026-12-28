"use client";
import type { Participant, RemoteParticipant, Room } from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

export type Phase = "idle" | "microphone" | "connecting" | "waiting" | "live" | "reconnecting" | "ended";
export type Voice = { phase: Phase; agent: "listening" | "thinking" | "speaking"; userSpeaking: boolean; interrupted: boolean; muted: boolean; soundBlocked: boolean };
type Ticket = { url: string; token: string };

const QUIET: Voice = { phase: "idle", agent: "listening", userSpeaking: false, interrupted: false, muted: false, soundBlocked: false };
const AGENT_WAIT = 20000;
const MICROPHONE = { echoCancellation: true, noiseSuppression: true, autoGainControl: true }; // the browser removes Sophia's own voice from the microphone

export const NO_AGENT = "Sophia did not join this call. The voice agent service may be offline. Try again in a minute, or tell the administrator.";

function microphoneProblem(e: unknown): Error {
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError") return new Error("The microphone is blocked. Allow it for this site in the browser settings and try again.");
  if (name === "NotFoundError") return new Error("No microphone was found. Connect one and try again.");
  if (name === "NotReadableError") return new Error("Another program is using the microphone. Close it and try again.");
  return new Error("The microphone could not be opened. Check it and try again.");
}

/** One browser voice call with Sophia. `over` is told once when a call that had started is finished, with the reason if it failed and whether Sophia had joined. */
export function useVoice() {
  const [voice, setVoice] = useState<Voice>(QUIET);
  const stop = useRef<((problem?: string) => Promise<void>) | null>(null);
  const room = useRef<Room | null>(null);

  useEffect(() => () => { void stop.current?.(); }, []);

  const start = useCallback(async (ticket: () => Promise<Ticket>, over: (problem: string | undefined, met: boolean) => void) => {
    if (stop.current) return;
    const change = (next: Partial<Voice>) => setVoice((v) => ({ ...v, ...next }));
    const speaker = document.createElement("audio"); // one element for the whole call, so nothing can play twice
    speaker.autoplay = true;
    speaker.setAttribute("playsinline", "true");
    let finished = false, met = false, timer: ReturnType<typeof setTimeout> | undefined, current: Room | undefined;
    const finish = async (problem?: string) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      stop.current = room.current = null;
      setVoice({ ...QUIET, phase: "ended" });
      over(problem, met);
      await current?.disconnect();
      speaker.remove();
    };
    stop.current = finish;
    setVoice({ ...QUIET, phase: "microphone" });
    try {
      // Ask for the microphone first, so a refusal does not leave an empty call behind.
      if (!navigator.mediaDevices) throw new Error("This browser only allows the microphone on a secure (https) page.");
      const permission = await navigator.mediaDevices.getUserMedia({ audio: true }).catch((e) => { throw microphoneProblem(e); });
      permission.getTracks().forEach((t) => t.stop());
      if (finished) return;
      change({ phase: "connecting" });
      const [{ DisconnectReason, Room, RoomEvent, Track }, { url, token }] = await Promise.all([import("livekit-client"), ticket()]);
      if (finished) return;
      const next = current = room.current = new Room({ audioCaptureDefaults: MICROPHONE });
      document.body.appendChild(speaker);

      const isAgent = (p: Participant) => !p.isLocal && p.identity !== "owner";
      const heardState = (p: Participant) => {
        const agent = p.attributes["lk.agent.state"];
        if (!isAgent(p) || (agent !== "listening" && agent !== "thinking" && agent !== "speaking")) return;
        change({ agent, interrupted: p.attributes["sophia.interrupted"] === "1" && agent !== "speaking" });
      };
      const agentHere = (p: RemoteParticipant) => {
        if (!isAgent(p)) return;
        met = true;
        clearTimeout(timer);
        change({ phase: "live" });
        heardState(p);
      };
      next
        .on(RoomEvent.ParticipantConnected, agentHere)
        .on(RoomEvent.ParticipantDisconnected, (p) => {
          // At a normal end the room closes too. If it does not, the agent has crashed.
          if (isAgent(p)) timer = setTimeout(() => finish("Sophia left the call unexpectedly. Please start again."), 4000);
        })
        .on(RoomEvent.ParticipantAttributesChanged, (_changed, p) => heardState(p))
        .on(RoomEvent.ActiveSpeakersChanged, (speakers) => change({ userSpeaking: speakers.some((p) => p.isLocal) }))
        .on(RoomEvent.TrackSubscribed, (track) => { if (track.kind === Track.Kind.Audio) track.attach(speaker); })
        .on(RoomEvent.TrackUnsubscribed, (track) => { track.detach(); })
        .on(RoomEvent.AudioPlaybackStatusChanged, () => change({ soundBlocked: !next.canPlaybackAudio }))
        .on(RoomEvent.Reconnecting, () => change({ phase: "reconnecting" }))
        .on(RoomEvent.Reconnected, () => change({ phase: [...next.remoteParticipants.values()].some(isAgent) ? "live" : "waiting" }))
        .on(RoomEvent.Disconnected, (reason) => {
          const normal = reason === DisconnectReason.CLIENT_INITIATED || reason === DisconnectReason.ROOM_DELETED || reason === DisconnectReason.PARTICIPANT_REMOVED;
          void finish(normal ? undefined : reason === DisconnectReason.DUPLICATE_IDENTITY ? "This call was opened in another tab or device." : "The connection was lost and the call has ended.");
        });

      await next.connect(url, token).catch(() => { throw new Error("Could not reach the voice server. Check the internet connection and try again."); });
      if (finished) return void next.disconnect();
      change({ phase: "waiting", soundBlocked: !next.canPlaybackAudio });
      timer = setTimeout(() => finish(NO_AGENT), AGENT_WAIT);
      next.remoteParticipants.forEach(agentHere);
      await next.localParticipant.setMicrophoneEnabled(true).catch((e) => { throw microphoneProblem(e); });
    } catch (e) {
      await finish(e instanceof Error ? e.message : "The call could not start.");
    }
  }, []);

  const hangUp = useCallback(async () => { await stop.current?.(); }, []);
  const mute = useCallback(async (muted: boolean) => {
    if (!room.current) return;
    await room.current.localParticipant.setMicrophoneEnabled(!muted);
    setVoice((v) => ({ ...v, muted }));
  }, []);
  const unblockSound = useCallback(async () => { await room.current?.startAudio(); }, []);

  return { voice, start, hangUp, mute, unblockSound };
}
