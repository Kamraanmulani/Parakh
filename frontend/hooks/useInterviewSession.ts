"use client";

import { useRouter } from "next/navigation";
import { useEffect, useReducer, useState } from "react";
import { openMedia } from "@/lib/audio-engine";
import { services, tabClientId } from "@/lib/interview-services";
import type { SocketLike } from "@/lib/voice/connection";
import { createInterview } from "@/lib/voice/controller";
import { initialRoom, roomReducer } from "@/lib/voice/state";

export function useInterviewSession(attemptId: string) {
  const router = useRouter();
  const [state, dispatch] = useReducer(roomReducer, initialRoom);
  const [interview] = useState(() =>
    createInterview({
      attemptId,
      services,
      openMedia,
      socket: (url, protocol) => new WebSocket(url, protocol) as unknown as SocketLike,
      // Built on use: this initializer also runs on the server, where there is no `location`.
      url: typeof location === "undefined" ? "" : `${location.origin.replace(/^http/, "ws")}/api/v1/voice`,
      clientId: () => tabClientId(attemptId),
      dispatch,
      onCompleted: () => router.push(`/interview/${attemptId}/complete`),
    }),
  );

  useEffect(() => {
    window.addEventListener("pagehide", interview.leave);
    window.addEventListener("offline", interview.offline);
    window.addEventListener("online", interview.online);
    return () => {
      window.removeEventListener("pagehide", interview.leave);
      window.removeEventListener("offline", interview.offline);
      window.removeEventListener("online", interview.online);
      interview.leave();
    };
  }, [interview]);

  return { state, interview };
}
