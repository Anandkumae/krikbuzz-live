"use client";

import { useMutation } from "@tanstack/react-query";
import { Mic, Send, Square, Volume2, VolumeX } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, matchApi } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

const SUGGESTED_QUESTIONS = [
  "Who is the top scorer?",
  "How many wickets have fallen?",
  "What happened in the previous over?",
  "What is the current run rate?",
];

const UNSUPPORTED_PREFIX =
  "I don't have enough verified match data to answer that question.";

type QAExchange = {
  id: string;
  question: string;
  answer: string;
  isUnsupported: boolean;
  isError?: boolean;
};

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

export function AskMatchPanel({ matchId }: { matchId: string }) {
  const user = useAuthStore((state) => state.user);
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<QAExchange[]>([]);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [speakAnswers, setSpeakAnswers] = useState(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    setVoiceSupported(Boolean(getSpeechRecognitionCtor()));
    setTtsSupported(
      typeof window !== "undefined" && "speechSynthesis" in window,
    );
    return () => {
      recognitionRef.current?.abort();
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const speakText = useCallback(
    (text: string) => {
      if (!speakAnswers || !ttsSupported || typeof window === "undefined") {
        return;
      }
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "en-IN";
      window.speechSynthesis.speak(utterance);
    },
    [speakAnswers, ttsSupported],
  );

  const askMutation = useMutation({
    mutationFn: (q: string) => matchApi.ask(matchId, q),
    onSuccess: (response, askedQuestion) => {
      setHistory((prev) => [
        ...prev,
        {
          id: `${Date.now()}-${prev.length}`,
          question: askedQuestion,
          answer: response.answer,
          isUnsupported: response.answer.trim() === UNSUPPORTED_PREFIX,
        },
      ]);
      setQuestion("");
      speakText(response.answer);
    },
    onError: (error: unknown, askedQuestion) => {
      const detail =
        error instanceof ApiError
          ? error.detail
          : "Could not reach Ask the Match right now.";
      setHistory((prev) => [
        ...prev,
        {
          id: `${Date.now()}-${prev.length}`,
          question: askedQuestion,
          answer: detail,
          isUnsupported: false,
          isError: true,
        },
      ]);
    },
  });

  const submitQuestion = useCallback(
    (q: string) => {
      const cleaned = q.trim();
      if (!cleaned || askMutation.isPending) return;
      askMutation.mutate(cleaned);
    },
    [askMutation],
  );

  const toggleListening = () => {
    setVoiceNotice(null);
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }

    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setVoiceNotice("Voice input unavailable in this browser.");
      return;
    }

    const recognition = new Ctor();
    recognition.lang = "en-IN";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognitionRef.current = recognition;

    recognition.onresult = (event) => {
      const transcript = event.results?.[0]?.[0]?.transcript?.trim() ?? "";
      if (transcript) {
        setQuestion(transcript);
        submitQuestion(transcript);
      } else {
        setVoiceNotice("Could not detect speech. Try again.");
      }
    };
    recognition.onerror = () => {
      setVoiceNotice("Microphone permission denied or unavailable.");
      setListening(false);
    };
    recognition.onend = () => {
      setListening(false);
    };

    try {
      setListening(true);
      recognition.start();
    } catch {
      setListening(false);
      setVoiceNotice("Could not start voice recognition.");
    }
  };

  return (
    <section
      id="ask"
      aria-label="Ask the Match stats assistant"
      className="flex scroll-mt-20 flex-col rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
            Ask the Match
          </h2>
          <p className="text-[11px] text-fg-muted">
            Verified stats lookup from live match DB
          </p>
        </div>
        {ttsSupported && (
          <button
            type="button"
            aria-pressed={speakAnswers}
            aria-label={speakAnswers ? "Mute spoken answers" : "Speak answers aloud"}
            title={speakAnswers ? "Voice output on" : "Speak answers"}
            onClick={() => setSpeakAnswers((prev) => !prev)}
            className={`inline-flex h-7 w-7 items-center justify-center rounded border transition-colors ${
              speakAnswers
                ? "border-accent/40 bg-accent-subtle text-accent"
                : "border-line bg-surface text-fg-muted hover:text-fg"
            }`}
          >
            {speakAnswers ? (
              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
        )}
      </header>

      <div className="space-y-3 p-4">
        <div
          className="flex flex-wrap gap-1.5"
          aria-label="Suggested questions"
        >
          {SUGGESTED_QUESTIONS.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              disabled={!user || askMutation.isPending}
              onClick={() => submitQuestion(suggestion)}
              className="rounded border border-line bg-subtle/60 px-2 py-1 text-[11px] font-medium text-fg-secondary transition-colors hover:border-line-strong hover:text-fg disabled:cursor-not-allowed disabled:opacity-50"
            >
              {suggestion}
            </button>
          ))}
        </div>

        <div
          aria-live="polite"
          className="max-h-56 divide-y divide-line overflow-y-auto pr-1"
        >
          {history.length === 0 && !askMutation.isPending && (
            <p className="py-5 text-center text-xs text-fg-muted">
              Ask about top scorer, wickets, previous over, or current run rate.
            </p>
          )}

          {history.map((item) => (
            <div key={item.id} className="space-y-1 py-2.5 text-xs">
              <p className="font-semibold text-fg">{item.question}</p>
              <p
                className={
                  item.isError
                    ? "text-danger"
                    : item.isUnsupported
                      ? "italic text-warn"
                      : "text-fg-secondary leading-relaxed"
                }
              >
                {item.answer}
              </p>
            </div>
          ))}

          {askMutation.isPending && (
            <p className="py-2.5 text-xs text-fg-muted">
              Querying verified match statistics…
            </p>
          )}
        </div>

        {voiceNotice && (
          <p role="status" className="text-[11px] text-warn">
            {voiceNotice}
          </p>
        )}

        {user ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submitQuestion(question);
            }}
            className="flex gap-1.5"
          >
            <label htmlFor="ask-match-input" className="sr-only">
              Ask a question about this match
            </label>
            <input
              id="ask-match-input"
              type="text"
              maxLength={500}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={listening ? "Listening…" : "Ask a match stat question…"}
              className="min-w-0 flex-1 rounded border border-line-strong bg-surface px-2.5 py-1.5 text-xs text-fg placeholder:text-fg-muted focus:border-accent"
            />
            {voiceSupported && (
              <button
                type="button"
                onClick={toggleListening}
                disabled={askMutation.isPending}
                aria-label={listening ? "Stop voice input" : "Ask with voice"}
                aria-pressed={listening}
                className={`inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border transition-colors ${
                  listening
                    ? "border-live bg-live-subtle text-live"
                    : "border-line-strong bg-surface text-fg-secondary hover:text-fg"
                }`}
              >
                {listening ? (
                  <Square className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Mic className="h-3.5 w-3.5" aria-hidden="true" />
                )}
              </button>
            )}
            <button
              type="submit"
              disabled={!question.trim() || askMutation.isPending}
              aria-label="Submit question"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded bg-accent text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:bg-subtle disabled:text-fg-muted"
            >
              <Send className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </form>
        ) : (
          <p className="text-center text-xs text-fg-muted">
            <Link
              href="/login"
              className="font-semibold text-accent hover:underline"
            >
              Log in
            </Link>{" "}
            to query match statistics.
          </p>
        )}
      </div>
    </section>
  );
}
