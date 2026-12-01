import { useCallback, useEffect, useRef, useState } from "react";

/** Minimal typing for the Web Speech API, which TypeScript's DOM lib does not ship. */
interface RecognitionResult { isFinal: boolean; 0: { transcript: string } }
interface RecognitionEvent { resultIndex: number; results: ArrayLike<RecognitionResult> }
interface Recognition {
  lang: string; interimResults: boolean; continuous: boolean; maxAlternatives: number;
  onresult: ((event: RecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
type RecognitionConstructor = new () => Recognition;

export function speechLocale(language: string) {
  return language === "en" ? "en-US" : "es-PE";
}

function recognitionConstructor(): RecognitionConstructor | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as { SpeechRecognition?: RecognitionConstructor; webkitSpeechRecognition?: RecognitionConstructor };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

export function canRecognizeSpeech() {
  return recognitionConstructor() !== null;
}

export function canSpeak() {
  return typeof window !== "undefined" && "speechSynthesis" in window && typeof window.SpeechSynthesisUtterance === "function";
}

/** Turn a Markdown reply into plain prose so the synthesizer does not read symbols aloud. */
export function speakableText(markdown: string) {
  return markdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, "")
    .replace(/(\*\*|__|\*|_|~~)(.*?)\1/g, "$2")
    .replace(/\|/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function speak(text: string, language: string, onEnd?: () => void) {
  if (!canSpeak()) return false;
  const synth = window.speechSynthesis;
  synth.cancel();
  const utterance = new SpeechSynthesisUtterance(speakableText(text));
  const locale = speechLocale(language);
  utterance.lang = locale;
  const prefix = locale.slice(0, 2);
  const voice = synth.getVoices().find(item => item.lang === locale) ?? synth.getVoices().find(item => item.lang.startsWith(prefix));
  if (voice) utterance.voice = voice;
  utterance.onend = () => onEnd?.();
  utterance.onerror = () => onEnd?.();
  synth.speak(utterance);
  return true;
}

export function stopSpeaking() {
  if (canSpeak()) window.speechSynthesis.cancel();
}

export type DictationError = "denied" | "noSpeech" | "failed";

/**
 * Dictation through the browser's speech recognition. Interim text is reported while the
 * person speaks; the final transcript is delivered once, when recognition ends.
 */
export function useDictation(language: string, onFinal: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState<DictationError | null>(null);
  const recognition = useRef<Recognition | null>(null);
  const finalText = useRef("");
  const deliver = useRef(onFinal);
  deliver.current = onFinal;

  const stop = useCallback(() => recognition.current?.stop(), []);

  const start = useCallback(() => {
    const Constructor = recognitionConstructor();
    if (!Constructor || recognition.current) return;
    stopSpeaking();
    const instance = new Constructor();
    instance.lang = speechLocale(language);
    instance.interimResults = true;
    instance.continuous = false;
    instance.maxAlternatives = 1;
    finalText.current = "";
    setInterim(""); setError(null);
    instance.onresult = event => {
      let pending = "";
      for (let index = event.resultIndex; index < event.results.length; index++) {
        const result = event.results[index];
        if (result.isFinal) finalText.current += result[0].transcript;
        else pending += result[0].transcript;
      }
      setInterim((finalText.current + pending).trim());
    };
    instance.onerror = event => {
      setError(event.error === "not-allowed" || event.error === "service-not-allowed" ? "denied"
        : event.error === "no-speech" ? "noSpeech" : event.error === "aborted" ? null : "failed");
    };
    instance.onend = () => {
      recognition.current = null;
      setListening(false); setInterim("");
      const text = finalText.current.trim();
      finalText.current = "";
      if (text) deliver.current(text);
    };
    recognition.current = instance;
    try {
      instance.start();
      setListening(true);
    } catch {
      recognition.current = null;
      setError("failed");
    }
  }, [language]);

  useEffect(() => () => { recognition.current?.abort(); stopSpeaking(); }, []);

  return { supported: canRecognizeSpeech(), listening, interim, error, start, stop, clearError: () => setError(null) };
}
