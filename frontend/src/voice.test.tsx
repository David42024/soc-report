import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ChatWidget } from "./ChatWidget";
import { speakableText, speechLocale } from "./voice";

class FakeRecognition {
  static last: FakeRecognition | null = null;
  lang = ""; interimResults = false; continuous = false; maxAlternatives = 1;
  onresult: ((event: unknown) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  constructor() { FakeRecognition.last = this; }
  start() {}
  stop() { this.onend?.(); }
  abort() {}
  say(text: string) {
    this.onresult?.({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: text } }] });
    this.onend?.();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as unknown as Record<string, unknown>).webkitSpeechRecognition;
  FakeRecognition.last = null;
});

it("convierte Markdown en texto legible para la síntesis de voz", () => {
  expect(speakableText("## Plazos\n- **Respuesta**: 4 h\n- Ver [bitácora](/x) y `audit_log`"))
    .toBe("Plazos Respuesta: 4 h Ver bitácora y audit_log");
  expect(speechLocale("en")).toBe("en-US");
  expect(speechLocale("es")).toBe("es-PE");
});

it("dicta una pregunta por voz, la envía y lee la respuesta en voz alta", async () => {
  (window as unknown as Record<string, unknown>).webkitSpeechRecognition = FakeRecognition;
  const spoken: { text: string; lang: string }[] = [];
  class Utterance { lang = ""; voice = null; onend: (() => void) | null = null; onerror = null; constructor(public text: string) {} }
  vi.stubGlobal("SpeechSynthesisUtterance", Utterance);
  Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
    cancel: vi.fn(), getVoices: () => [], speak: (item: Utterance) => spoken.push({ text: item.text, lang: item.lang }),
  } });
  const fetchMock = vi.fn(async () => new Response(JSON.stringify({ reply: "Usa **Nuevo reporte**.", provider: "Groq" }),
    { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<ChatWidget language="es" />);
  await user.click(screen.getByRole("button", { name: "Asistente SOC" }));
  await user.click(screen.getByRole("button", { name: "Hablar con el asistente" }));
  expect(FakeRecognition.last?.lang).toBe("es-PE");
  await act(async () => FakeRecognition.last!.say("¿Cómo envío un reporte?"));
  expect(await screen.findByText("Nuevo reporte")).toBeTruthy();
  const [, options] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  const body = JSON.parse(String(options.body));
  expect(body.messages.at(-1)).toEqual({ role: "user", content: "¿Cómo envío un reporte?" });
  expect(spoken).toEqual([{ text: "Usa Nuevo reporte.", lang: "es-PE" }]);
  expect(screen.getByRole("button", { name: "Detener lectura" })).toBeTruthy();
});

it("oculta el micrófono cuando el navegador no admite dictado", async () => {
  const user = userEvent.setup();
  render(<ChatWidget language="en" />);
  await user.click(screen.getByRole("button", { name: "SOC assistant" }));
  expect(screen.queryByRole("button", { name: "Talk to the assistant" })).toBeNull();
  expect(screen.getByText(/does not support voice dictation/)).toBeTruthy();
});
