"""Interface language for the Streamlit analytical client (Spanish by default, English optional)."""
from __future__ import annotations

import streamlit as st

LANGUAGE_KEY = "ui_language"
LANGUAGES = {"es": "Español", "en": "English"}


def language() -> str:
    """Current viewer language; it lives in session_state and survives logout."""
    value = st.session_state.get(LANGUAGE_KEY, "es")
    return value if value in LANGUAGES else "es"


def tr(es: str, en: str) -> str:
    """Pick the Spanish or English text for the current viewer."""
    return en if language() == "en" else es


def render_language_selector() -> None:
    """Sidebar control shared by every page."""
    with st.sidebar:
        st.segmented_control("Idioma · Language", options=list(LANGUAGES), format_func=LANGUAGES.get,
                             key=LANGUAGE_KEY, default="es", selection_mode="single")
