import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { VoiceLanguage } from "../types/api";

export type VoiceRecorderState = "idle" | "recording" | "transcribing" | "error";

const MIN_RECORD_MS = 600;
const MIN_AUDIO_BYTES = 1_024;
const PREFERRED_MIME_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4",
  "audio/ogg;codecs=opus",
];

function pickMimeType(): string {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  return PREFERRED_MIME_TYPES.find((m) => MediaRecorder.isTypeSupported(m)) ?? "";
}

export function isVoiceRecordingSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof navigator !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof MediaRecorder !== "undefined"
  );
}

interface UseVoiceRecorderOptions {
  maxSeconds?: number;
  language: VoiceLanguage;
  onTranscript: (text: string) => void;
}

export function useVoiceRecorder({
  maxSeconds = 30,
  language,
  onTranscript,
}: UseVoiceRecorderOptions) {
  const [state, setState] = useState<VoiceRecorderState>("idle");
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const autoStopRef = useRef<number | null>(null);
  const startedAtRef = useRef<number>(0);
  const discardedRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);
  const onTranscriptRef = useRef(onTranscript);
  const languageRef = useRef(language);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  useEffect(() => {
    languageRef.current = language;
  }, [language]);

  const clearTimers = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (autoStopRef.current !== null) {
      window.clearTimeout(autoStopRef.current);
      autoStopRef.current = null;
    }
  }, []);

  const stopTracks = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
  }, []);

  const reset = useCallback(() => {
    setError(null);
    setElapsedSeconds(0);
    setState("idle");
  }, []);

  const cancel = useCallback(() => {
    discardedRef.current = true;
    clearTimers();
    const rec = recorderRef.current;
    if (rec && rec.state !== "inactive") {
      try {
        rec.stop();
      } catch {
        // ignore stop errors on teardown
      }
    }
    recorderRef.current = null;
    chunksRef.current = [];
    stopTracks();
    if (mountedRef.current) {
      setElapsedSeconds(0);
      setError(null);
      setState("idle");
    }
  }, [clearTimers, stopTracks]);

  const stop = useCallback(() => {
    clearTimers();
    const rec = recorderRef.current;
    if (rec && rec.state !== "inactive") {
      try {
        rec.stop();
      } catch {
        stopTracks();
        if (mountedRef.current) {
          setError("Could not stop recording cleanly.");
          setState("error");
        }
      }
    }
  }, [clearTimers, stopTracks]);

  const start = useCallback(async () => {
    if (!isVoiceRecordingSupported()) {
      setError("Voice recording is not supported in this browser.");
      setState("error");
      return;
    }
    setError(null);
    discardedRef.current = false;
    chunksRef.current = [];

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        setError("Microphone permission was denied. Allow mic access in your browser.");
      } else if (name === "NotFoundError") {
        setError("No microphone was detected on this device.");
      } else {
        setError("Could not access microphone.");
      }
      setState("error");
      return;
    }

    if (!mountedRef.current) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }

    streamRef.current = stream;
    const mimeType = pickMimeType();
    let recorder: MediaRecorder;
    try {
      recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
    } catch {
      stopTracks();
      setError("Could not initialize audio recorder.");
      setState("error");
      return;
    }

    recorderRef.current = recorder;
    startedAtRef.current = Date.now();
    setElapsedSeconds(0);
    setState("recording");

    recorder.ondataavailable = (ev: BlobEvent) => {
      if (ev.data && ev.data.size > 0) {
        chunksRef.current.push(ev.data);
      }
    };

    recorder.onerror = () => {
      clearTimers();
      stopTracks();
      recorderRef.current = null;
      chunksRef.current = [];
      if (mountedRef.current) {
        setError("Recording failed. Please try again.");
        setState("error");
      }
    };

    recorder.onstop = () => {
      clearTimers();
      stopTracks();
      const wasDiscarded = discardedRef.current;
      const recordedMime = recorder.mimeType || mimeType || "audio/webm";
      const chunks = chunksRef.current;
      chunksRef.current = [];
      recorderRef.current = null;
      const durationMs = Date.now() - startedAtRef.current;

      if (wasDiscarded || !mountedRef.current) return;

      const blob = new Blob(chunks, { type: recordedMime });
      if (durationMs < MIN_RECORD_MS || blob.size < MIN_AUDIO_BYTES) {
        setError("Recording too short — speak for at least 1 second.");
        setElapsedSeconds(0);
        setState("error");
        return;
      }

      setState("transcribing");
      void api
        .transcribeAudio(blob, languageRef.current)
        .then((res) => {
          if (!mountedRef.current) return;
          setElapsedSeconds(0);
          setError(null);
          setState("idle");
          onTranscriptRef.current(res.text);
        })
        .catch((err: unknown) => {
          if (!mountedRef.current) return;
          setElapsedSeconds(0);
          setError(
            err instanceof ApiError
              ? err.message
              : "Voice transcription failed. Please try again."
          );
          setState("error");
        });
    };

    recorder.start(250);
    timerRef.current = window.setInterval(() => {
      if (!mountedRef.current) return;
      const secs = Math.min(maxSeconds, Math.floor((Date.now() - startedAtRef.current) / 1000));
      setElapsedSeconds(secs);
    }, 250);
    autoStopRef.current = window.setTimeout(() => {
      stop();
    }, maxSeconds * 1000);
  }, [clearTimers, maxSeconds, stop, stopTracks]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      discardedRef.current = true;
      clearTimers();
      const rec = recorderRef.current;
      if (rec && rec.state !== "inactive") {
        try {
          rec.stop();
        } catch {
          // ignore teardown errors
        }
      }
      stopTracks();
    };
  }, [clearTimers, stopTracks]);

  return {
    state,
    elapsedSeconds,
    maxSeconds,
    error,
    start,
    stop,
    cancel,
    reset,
    supported: isVoiceRecordingSupported(),
  };
}
