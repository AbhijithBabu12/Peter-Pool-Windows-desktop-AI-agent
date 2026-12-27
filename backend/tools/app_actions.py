"""Backwards-compatible facade re-exporting UIA, Spotify, and WhatsApp automation modules."""

from __future__ import annotations

from backend.tools.spotify_actions import (
    _click_spotify_play_button,
    _find_spotify_hwnd,
    _is_spotify_playing,
    _search_in_spotify_ui,
    play_spotify,
)
from backend.tools.uia_helpers import (
    _contact_name_matches,
    _fuzzy_text_score,
    _phonetic_skeleton,
    _uia_session,
    _win32_click,
    _win32_right_click,
    contact_name_matches,
    fuzzy_text_score,
    phonetic_skeleton,
    uia_session,
    win32_click,
    win32_right_click,
)
from backend.tools.whatsapp_actions import (
    _click_whatsapp_menu_item,
    _collect_whatsapp_windows,
    _ensure_whatsapp_chat_open,
    _extract_whatsapp_title,
    _find_whatsapp_hwnd,
    _find_whatsapp_message_bubble,
    _focus_whatsapp_compose_box,
    _focus_whatsapp_search_box,
    _probe_whatsapp_sidebar,
    _select_best_whatsapp_candidate,
    _try_send_in_active_chat,
    _try_send_in_active_chat_check_only,
    _uia_whatsapp_sidebar_condition,
    _verify_and_select_whatsapp_contact,
    delete_whatsapp_message,
    extract_whatsapp_title,
    select_whatsapp_message,
    send_whatsapp_message,
    uia_whatsapp_sidebar_condition,
)

__all__ = [
    "play_spotify",
    "send_whatsapp_message",
    "select_whatsapp_message",
    "delete_whatsapp_message",
    "win32_click",
    "win32_right_click",
    "uia_session",
    "phonetic_skeleton",
    "fuzzy_text_score",
    "contact_name_matches",
    "extract_whatsapp_title",
    "uia_whatsapp_sidebar_condition",
]
