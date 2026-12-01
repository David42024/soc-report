"""Text-to-speech for the Streamlit assistant, through the browser's own speechSynthesis (no server audio, no keys)."""
from __future__ import annotations

import json
import re

import streamlit.components.v1 as components

LOCALES = {"es": "es-PE", "en": "en-US"}


def speakable_text(markdown: str) -> str:
    """Turn a Markdown reply into plain prose so the voice does not read symbols aloud."""
    text = re.sub(r"```[\s\S]*?```", " ", markdown)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"(\*\*|__|\*|_|~~)(.*?)\1", r"\2", text)
    return " ".join(text.replace("|", " ").split())


def display_text(markdown: str) -> str:
    """Remote images are shown as their description, so a reply cannot load external resources."""
    return re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", markdown)


def _script_json(value: object) -> str:
    """JSON that is safe inside an inline <script> block."""
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_speaker(markdown: str, language: str, *, autoplay: bool = False, labels: tuple[str, str, str] = ("Escuchar", "Detener", "Tu navegador no admite voz")) -> None:
    """Show a listen/stop button; with autoplay the reply is read as soon as it appears."""
    listen, stop, unsupported = labels
    page = f"""<!doctype html><meta charset="utf-8">
<style>
  html, body {{ margin: 0; background: transparent; font: 14px "Source Sans Pro", system-ui, sans-serif; }}
  button {{ font: inherit; cursor: pointer; padding: .3rem .8rem; border-radius: .5rem; background: transparent;
           color: var(--fg, #31333f); border: 1px solid var(--line, rgba(128,128,128,.55)); }}
  button:hover {{ border-color: var(--accent, #0072B2); color: var(--accent, #0072B2); }}
  button[aria-pressed=true] {{ background: var(--accent, #0072B2); color: #fff; border-color: transparent; }}
  small {{ color: var(--fg, #31333f); opacity: .7; }}
</style>
<button id="speak" type="button" aria-pressed="false"></button><small id="note" hidden></small>
<script>
  const text = {_script_json(speakable_text(markdown))};
  const lang = {_script_json(LOCALES.get(language, "es-PE"))};
  const labels = {_script_json({"listen": listen, "stop": stop, "unsupported": unsupported})};
  const button = document.getElementById("speak"), note = document.getElementById("note");
  try {{
    const host = window.parent.getComputedStyle(window.parent.document.body);
    document.documentElement.style.setProperty("--fg", host.color);
  }} catch (error) {{ /* keep the neutral palette */ }}
  function render(on) {{ button.textContent = (on ? "⏹ " + labels.stop : "🔊 " + labels.listen); button.setAttribute("aria-pressed", on); }}
  if (!("speechSynthesis" in window) || !text) {{
    button.hidden = true; note.hidden = false; note.textContent = labels.unsupported;
  }} else {{
    const synth = window.speechSynthesis;
    function speak() {{
      synth.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = lang;
      const voices = synth.getVoices();
      utterance.voice = voices.find(v => v.lang === lang) || voices.find(v => v.lang.startsWith(lang.slice(0, 2))) || null;
      utterance.onend = utterance.onerror = () => render(false);
      synth.speak(utterance); render(true);
    }}
    button.onclick = () => synth.speaking ? (synth.cancel(), render(false)) : speak();
    render(false);
    window.addEventListener("pagehide", () => synth.cancel());
    if ({_script_json(autoplay)}) setTimeout(speak, 250);
  }}
</script>"""
    components.html(page, height=44)
