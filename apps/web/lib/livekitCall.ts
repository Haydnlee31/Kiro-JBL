"use client";

import type { MediaToken } from "@kiro/contracts";
import { ConnectionState, LocalAudioTrack, Room, RoomEvent, Track } from "livekit-client";

interface Handlers {
  peer: (present: boolean) => void;
  audio: (stream: MediaStream | null) => void;
  state: (state: "connected" | "reconnecting") => void;
  disconnected: () => void;
}

export function createLiveKitCall(
  access: NonNullable<MediaToken["livekit"]>,
  microphone: MediaStreamTrack | undefined,
  handlers: Handlers,
) {
  const room = new Room({ stopLocalTrackOnUnpublish: false });
  const local = microphone && new LocalAudioTrack(microphone);
  const other = access.identity === "caller" ? "callee" : "caller";
  let closed = false;
  let ready = false;
  let previouslyConnected = false;
  let playing: MediaStreamTrack | undefined;

  const sync = () => {
    if (closed) return;
    const peer = room.remoteParticipants.get(other);
    handlers.peer(!!peer);
    for (const publication of peer?.audioTrackPublications.values() ?? []) {
      if (publication.source === Track.Source.Microphone && !publication.isDesired) {
        publication.setSubscribed(true);
      }
    }
    if (!ready || room.state !== ConnectionState.Connected) return;
    if (peer) {
      previouslyConnected = true;
      handlers.state("connected");
    } else if (previouslyConnected) {
      handlers.state("reconnecting");
    }
  };

  room.on(RoomEvent.ParticipantConnected, sync)
    .on(RoomEvent.ParticipantDisconnected, sync)
    .on(RoomEvent.TrackPublished, sync)
    .on(RoomEvent.TrackSubscribed, (track, publication, participant) => {
      if (closed || participant.identity !== other || track.kind !== Track.Kind.Audio
          || publication.source !== Track.Source.Microphone) return;
      playing = track.mediaStreamTrack;
      handlers.audio(new MediaStream([playing]));
    })
    .on(RoomEvent.TrackUnsubscribed, (track) => {
      if (closed || playing !== track.mediaStreamTrack) return;
      playing = undefined;
      handlers.audio(null);
    })
    .on(RoomEvent.TrackSubscriptionFailed, (_track, participant) => {
      if (!closed && participant.identity === other) handlers.disconnected();
    })
    .on(RoomEvent.Reconnecting, () => { if (!closed) handlers.state("reconnecting"); })
    .on(RoomEvent.Reconnected, sync)
    .on(RoomEvent.Disconnected, () => { if (!closed && ready) handlers.disconnected(); });

  return {
    async connect() {
      await room.connect(access.url, access.token, { autoSubscribe: false });
      if (closed) return;
      if (local) await room.localParticipant.publishTrack(local, { source: Track.Source.Microphone });
      if (closed) return;
      ready = true;
      sync();
    },
    setMuted(muted: boolean) {
      if (local && !closed) void (muted ? local.mute() : local.unmute()).catch(handlers.disconnected);
    },
    close() {
      closed = true;
      void room.disconnect(false).catch(() => {});
    },
  };
}

export type LiveKitCall = ReturnType<typeof createLiveKitCall>;
