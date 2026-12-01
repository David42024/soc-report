import React, { useEffect, useRef, useState } from "react";
import { request } from "./api";
import { translate } from "./i18n";
import Markdown from "react-markdown";
import { Icon } from "./ui";
import { canSpeak, speak, stopSpeaking, useDictation } from "./voice";

const READ_ALOUD_KEY = "soc-chat-read-aloud";
function storedReadAloud() {
  try { return localStorage.getItem(READ_ALOUD_KEY) === "1"; } catch { return false; }
}

interface Message {
  role: "user" | "assistant";
  content: string;
  provider?: "Groq" | "Gemini";
}
interface Pending {
  messages: Message[];
  language: string;
}

export function ChatWidget({ language, onVisibilityChange }: { language: string; onVisibilityChange?: (open: boolean) => void }) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [mobile, setMobile] = useState(false);
  const inFlight = useRef(false);
  const launcher = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const log = useRef<HTMLUListElement>(null);
  const t = (key: string) => translate(language, key);
  const s = (es: string, en: string) => language === "en" ? en : es;
  const speechOutput = canSpeak();
  const [readAloud, setReadAloud] = useState(storedReadAloud);
  const [speaking, setSpeaking] = useState<number | null>(null);
  const spokenTurn = useRef(false);
  const dictation = useDictation(language, text => {
    spokenTurn.current = true;
    send(text);
  });

  function toggleReadAloud() {
    const next = !readAloud;
    setReadAloud(next);
    if (!next) { stopSpeaking(); setSpeaking(null); }
    try { localStorage.setItem(READ_ALOUD_KEY, next ? "1" : "0"); } catch { /* preference stays for this visit only */ }
  }
  function listen(index: number, content: string) {
    if (speaking === index) { stopSpeaking(); setSpeaking(null); return; }
    if (speak(content, language, () => setSpeaking(current => current === index ? null : current))) setSpeaking(index);
  }

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(max-width: 46rem)");
    const update = () => setMobile(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => { if (open && !busy) field.current?.focus(); }, [open, busy]);
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [messages, pending, busy, error, open]);
  useEffect(() => {
    if (!field.current) return;
    field.current.style.height = "auto";
    field.current.style.height = Math.min(field.current.scrollHeight, 160) + "px";
  }, [input, open]);

  function close() {
    dictation.stop(); stopSpeaking(); setSpeaking(null);
    setOpen(false);
    onVisibilityChange?.(false);
    requestAnimationFrame(() => launcher.current?.focus());
  }

  async function complete(payload: Pending) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError(false); setPending(payload);
    try {
      let context = payload.messages.slice(-21);
      while (context.reduce((total, message) => total + message.content.length, 0) > 24000) context = context.slice(2);
      const result = await request<{ reply: string; provider: "Groq" | "Gemini" }>("/api/chat", "", {
        method: "POST",
        body: JSON.stringify({
          language: payload.language,
          messages: context.map(({ role, content }) => ({ role, content })),
        }),
      });
      const next: Message[] = [...payload.messages, { role: "assistant", content: result.reply, provider: result.provider }];
      setMessages(next);
      setPending(null); setInput("");
      if (speechOutput && (readAloud || spokenTurn.current)) listen(next.length - 1, result.reply);
    } catch {
      setError(true);
    } finally {
      spokenTurn.current = false;
      inFlight.current = false;
      setBusy(false);
    }
  }

  function send(value: string) {
    const content = value.trim();
    if (!content || inFlight.current) return;
    complete({ language, messages: [...messages, { role: "user", content }] });
  }

  return <>
    <button ref={launcher} type="button" className="chat-launcher" aria-controls="soc-chat-panel" aria-expanded={open}
      aria-label={s("Asistente SOC", "SOC assistant")} title={s("Asistente SOC", "SOC assistant")}
      onClick={() => {
        if (open) close();
        else { setOpen(true); onVisibilityChange?.(true); }
      }}>
      <Icon name="chat" />
    </button>
    {open && <section id="soc-chat-panel" className="chat-widget" role="dialog" aria-modal={mobile} aria-labelledby="soc-chat-title"
      onKeyDown={event => {
        if (event.key === "Escape") close();
        if (mobile && event.key === "Tab") {
          const controls = event.currentTarget.querySelectorAll<HTMLElement>("button:not(:disabled), textarea:not(:disabled), a[href]");
          const first = controls[0], last = controls[controls.length - 1];
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
          if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        }
      }}>
      <header className="chat-widget-header">
        <span className="assistant-avatar" aria-hidden="true"><Icon name="chat" /></span>
        <div><h2 id="soc-chat-title">{s("Asistente SOC", "SOC assistant")}</h2><p>{s("Groq · respaldo Gemini", "Groq · Gemini fallback")}</p></div>
        <div className="chat-window-actions">
          {speechOutput && <button type="button" className="ghost" onClick={toggleReadAloud} aria-pressed={readAloud}
            aria-label={s("Leer respuestas en voz alta", "Read replies aloud")} title={s("Leer respuestas en voz alta", "Read replies aloud")}>
            <Icon name={readAloud ? "speaker" : "speakerOff"} /></button>}
          <button type="button" className="ghost" onClick={close} aria-label={s("Minimizar chat", "Minimize chat")} title={s("Minimizar chat", "Minimize chat")}><Icon name="minimize" /></button>
          <button type="button" className="ghost" onClick={close} aria-label={s("Cerrar chat", "Close chat")} title={s("Cerrar chat", "Close chat")}><Icon name="close" /></button>
        </div>
      </header>
      <ul ref={log} role="log" aria-live="polite" aria-label={t("chat")} className="chat-log">
        <li className="chat-assistant">
          <span className="assistant-avatar" aria-hidden="true"><Icon name="chat" /></span>
          <div className="chat-bubble"><strong className="sr-only">{t("assistant")}</strong><p>{t("welcome")}</p>
            {!messages.length && !pending && <div className="suggestions">
              {["askReport", "askBoard", "askSla"].map(key => <button type="button" className="secondary" key={key} disabled={busy} onClick={() => send(t(key))}>{t(key)}</button>)}
            </div>}
          </div>
        </li>
        {messages.map((message, index) => <li className={message.role === "user" ? "chat-user" : "chat-assistant"} key={index}>
          {message.role === "assistant" && <span className="assistant-avatar" aria-hidden="true"><Icon name="chat" /></span>}
          <div className="chat-bubble"><strong className="sr-only">{t(message.role === "user" ? "you" : "assistant")}</strong>
          {message.role === "assistant"
            ? <div className="chat-markdown"><Markdown skipHtml components={{
                a: ({ children, href, title }) => href
                  ? <a href={href} title={title} target="_blank" rel="noopener noreferrer">{children}</a>
                  : <span>{children}</span>,
                img: ({ alt }) => <span>{alt}</span>,
              }}>{message.content}</Markdown></div>
            : <p>{message.content}</p>}
          {(message.provider || (speechOutput && message.role === "assistant")) && <div className="chat-meta">
            {message.provider && <small className="chat-provider">{message.provider}{message.provider === "Gemini" ? s(" · respaldo", " · fallback") : ""}</small>}
            {speechOutput && message.role === "assistant" && <button type="button" className="ghost chat-listen" onClick={() => listen(index, message.content)}
              aria-pressed={speaking === index}
              aria-label={speaking === index ? s("Detener lectura", "Stop reading") : s("Escuchar respuesta", "Listen to reply")}
              title={speaking === index ? s("Detener lectura", "Stop reading") : s("Escuchar respuesta", "Listen to reply")}>
              <Icon name={speaking === index ? "stop" : "speaker"} /></button>}
          </div>}
          </div>
        </li>)}
        {pending && <li className="chat-user"><div className="chat-bubble"><strong className="sr-only">{t("you")}</strong><p>{pending.messages.at(-1)!.content}</p></div></li>}
        {busy && <li className="chat-assistant">
          <span className="assistant-avatar" aria-hidden="true"><Icon name="chat" /></span>
          <div className="chat-bubble typing" role="status"><span className="sr-only">{s("Preparando respuesta…", "Preparing a reply…")}</span>
            <span aria-hidden="true">●</span><span aria-hidden="true">●</span><span aria-hidden="true">●</span>
          </div>
        </li>}
      </ul>
      {error && <div className="chat-error" role="alert">
        <p>{s("No se pudo obtener una respuesta. Puedes reintentar tu pregunta.", "A reply could not be retrieved. You can retry your question.")}</p>
        <button type="button" className="secondary" disabled={busy} onClick={() => pending && complete(pending)}>{s("Reintentar", "Retry")}</button>
      </div>}
      <form className="chat-compose" onSubmit={event => { event.preventDefault(); send(input); }}>
        <div className="chat-input-wrap">
        <textarea ref={field} id="chat-input" value={dictation.listening ? dictation.interim : input} onChange={event => setInput(event.target.value)}
          aria-label={t("chatLabel")} maxLength={1500} rows={1} required disabled={busy} readOnly={dictation.listening}
          placeholder={dictation.listening ? s("Escuchando… habla ahora", "Listening… speak now") : t("chatExample")}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault(); send(input);
            }
          }} />
        {dictation.supported && <button type="button" className={dictation.listening ? "chat-mic listening" : "secondary chat-mic"}
          disabled={busy} aria-pressed={dictation.listening}
          aria-label={dictation.listening ? s("Detener dictado", "Stop dictation") : s("Hablar con el asistente", "Talk to the assistant")}
          title={dictation.listening ? s("Detener dictado", "Stop dictation") : s("Hablar con el asistente", "Talk to the assistant")}
          onClick={() => dictation.listening ? dictation.stop() : dictation.start()}>
          <Icon name={dictation.listening ? "stop" : "mic"} /></button>}
        <button aria-label={t("send")} title={t("send")} disabled={busy || dictation.listening || !input.trim()}><Icon name="send" /></button>
        </div>
        {dictation.listening && <p className="hint chat-voice-status" role="status">{s("Escuchando… la pregunta se envía al terminar de hablar.", "Listening… your question is sent when you stop speaking.")}</p>}
        {dictation.error && <p className="hint chat-voice-status" role="alert">{
          dictation.error === "denied" ? s("Permite el micrófono en el navegador para usar la voz.", "Allow microphone access in the browser to use voice.")
          : dictation.error === "noSpeech" ? s("No se detectó voz. Inténtalo de nuevo.", "No speech was detected. Try again.")
          : s("El reconocimiento de voz no está disponible ahora. Puedes escribir tu pregunta.", "Speech recognition is unavailable right now. You can type your question.")
        }</p>}
        <p className="hint chat-privacy">{dictation.supported
          ? s("Tus mensajes se envían al proveedor de IA. El dictado usa el reconocimiento de voz del navegador.", "Your messages are sent to the AI provider. Dictation uses the browser's speech recognition.")
          : s("Tus mensajes se envían al proveedor de IA. Este navegador no admite dictado por voz (prueba Chrome o Edge).", "Your messages are sent to the AI provider. This browser does not support voice dictation (try Chrome or Edge).")}</p>
      </form>
    </section>}
  </>;
}
