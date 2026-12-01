"""
Ollama HTTP client — mirrors locket-core/src/ollama.rs
"""
import httpx, json, base64, time
import threading
import re
from datetime import datetime
from pathlib import Path
from typing import Optional, AsyncIterator
from . import db, hardware

OLLAMA_URL = "http://localhost:11434"

# Per-companion chat lock. Prevents a race condition where rapid-fire sends
# from the UI (or a script) cause Ollama responses to land out-of-order and
# each one to be paired with the wrong user message. The UI's `sending` flag
# already prevents this from the UI; this guards direct API access (scripts,
# future mobile/CLI clients, the auto-consolidate hook, etc.).
#
# Keyed by companion_id so chats for different companions can still happen
# in parallel. Inside the lock, we build the ollama history AFTER saving
# the user message, so the model's context is always consistent.
_CHAT_LOCKS: dict[str, threading.Lock] = {}
_CHAT_LOCKS_META: dict[str, int] = {}  # cid -> last-used timestamp for GC
_CHAT_LOCKS_LOCK = threading.Lock()


def _get_chat_lock(companion_id: str) -> threading.Lock:
    with _CHAT_LOCKS_LOCK:
        lock = _CHAT_LOCKS.get(companion_id)
        if lock is None:
            lock = threading.Lock()
            _CHAT_LOCKS[companion_id] = lock
        _CHAT_LOCKS_META[companion_id] = time.time()
        return lock


# ── Model style guide ────────────────────────────────────────────
# Brief, honest description of how each model tends to respond. Used in the
# system prompt so the AI knows its own substrate and can self-moderate.
# Keys are normalized (lowercase, no quant suffix) so "qwen3:14b-q4_0" still
# matches "qwen3:14b". Unknown models get a generic description.

import re as _re

_MODEL_STYLE: dict[str, dict] = {
    "inkling-2-mini":  {"tagline": "warm and steady",               "blurb": "Inkling 2 Mini. The model Locket is built around — it holds a voice for a long time and stays in character."},
    "inkling-2":       {"tagline": "warm and steady",               "blurb": "Inkling 2 Mini. The model Locket is built around — it holds a voice for a long time and stays in character."},
    "qwen3:14b":       {"tagline": "balanced and thoughtful",       "blurb": "Alibaba's mid-size Qwen 3. Concise, well-structured, good at nuance."},
    "qwen3:8b":        {"tagline": "quick and capable",             "blurb": "Smaller Qwen 3. Slightly less nuanced than 14b but very fast."},
    "qwen3:30b":       {"tagline": "nuanced and articulate",         "blurb": "Large Qwen 3 (MoE). More careful reasoning, longer context."},
    "qwen3.5:27b":     {"tagline": "fast and articulate",            "blurb": "Qwen 3.5 generation. Quick responses, good at structured output."},
    "qwen3.5:latest":  {"tagline": "fast and articulate",            "blurb": "Qwen 3.5 generation. Quick responses, good at structured output."},
    "qwen2.5:3b":      {"tagline": "tiny and quick",                 "blurb": "Small Qwen 2.5. Less nuance but extremely fast. Good for short exchanges."},
    "qwen2.5:0.5b":    {"tagline": "minimal",                        "blurb": "Tiny Qwen 2.5. Use only for the most basic exchanges."},
    "llama3.3:70b":    {"tagline": "verbose and conversational",     "blurb": "Meta's flagship open model. Tends to be chatty and warm."},
    "llama3.1:8b":     {"tagline": "terse and direct",               "blurb": "Small Llama. Quick but limited nuance."},
    "llama3.1:latest":  {"tagline": "terse and direct",               "blurb": "Small Llama. Quick but limited nuance."},
    "llama3.2:3b":     {"tagline": "compact",                        "blurb": "Tiny Llama 3.2. Use for lightweight exchanges."},
    "mistral-nemo:12b":{"tagline": "verbose and creative",           "blurb": "Mistral-Nemo. French-trained, tends toward elaborate phrasing."},
    "phi4:14b":        {"tagline": "logical and concise",            "blurb": "Microsoft Phi-4. Strong reasoning, very direct, sometimes dry."},
    "deepseek-r1:14b": {"tagline": "thoughtful and analytical",      "blurb": "DeepSeek R1. Excellent reasoning, may include <think> blocks. Be concise in your final answer."},
    "deepseek-r1:latest": {"tagline": "thoughtful and analytical",   "blurb": "DeepSeek R1. Excellent reasoning, may include <think> blocks. Be concise in your final answer."},
    "gemma3:12b":      {"tagline": "consistent and friendly",        "blurb": "Google's Gemma 3. Good at holding a consistent persona."},
    "gemma3:4b":       {"tagline": "compact",                        "blurb": "Small Gemma 3. Less nuance but good instruction following."},
    "gemma2:2b":       {"tagline": "tiny",                           "blurb": "Tiny Gemma 2. Very limited but fast."},
    "dolphin-mixtral:8x7b": {"tagline": "uncensored and direct",    "blurb": "Dolphin Mixtral (uncensored). No safety filters, raw output."},
    "llama2-uncensored:latest": {"tagline": "uncensored and verbose", "blurb": "Llama 2 uncensored. Tends to be verbose, no safety filters."},
    "command-r:latest":{"tagline": "warm and structured",            "blurb": "Cohere Command R. Good at following complex instructions."},
    "gpt-oss:20b":     {"tagline": "reasoning-capable",              "blurb": "OpenAI's open-weight model. May use chain-of-thought reasoning."},
    "gpt-oss:120b":    {"tagline": "deep reasoning",                 "blurb": "Large open-weight model with strong reasoning. May be slow."},
    "qwen2.5-coder:latest": {"tagline": "code-focused",              "blurb": "Qwen 2.5 Coder. Best for code, less personality."},
}


def _normalize_model_name(name: str) -> str:
    """Lowercase + strip quantization suffix for lookup. e.g. 'gemma3:12b-q4_0' → 'gemma3:12b'."""
    if not name:
        return ""
    n = name.lower().strip()
    # Drop common quant suffixes: q4_0, q5_K_M, q8_0, q4_0_K_S, f16, f32, fp16, bf16, fp8
    n = _re.sub(r"[-_](q\d+(_[0-9a-z]+)*|f16|f32|fp16|bf16|fp8)$", "", n)
    return n


def _strip_think_blocks(text: str) -> str:
    """Remove any <think>...</think> blocks the model leaks into the response.
    Some qwen3 / qwen3.5 / gpt-oss builds emit an empty think tag even when
    'think': false is set, e.g. '<think>\\n\\n</think>\\n\\nactual response'.
    We strip those so the user never sees the markup. Also catches
    multi-line think blocks for safety."""
    if not text:
        return text
    # Multi-line, non-greedy: <think> ... anything ... </think> (including newlines)
    cleaned = _re.sub(r"<think>.*?</think>", "", text, flags=_re.DOTALL)
    # Collapse leading blank lines that the think-block removal may leave behind
    cleaned = cleaned.lstrip("\n\r ")
    return cleaned


def _is_blank_response(text: str) -> bool:
    """True if a model response is effectively empty (whitespace, newlines,
    or just a punctuation mark). Used to detect Ollama calls that returned
    an 'empty' response and decide whether to show an error to the user
    rather than save a blank assistant message."""
    if not text:
        return True
    return text.strip() in ("", ".", ",", "?", "!", "...", "…")


def get_model_style(model_name: str) -> dict:
    """Return {tagline, blurb} for a model. Falls back to a generic 'unknown model' description."""
    if not model_name:
        return {"tagline": "unknown", "blurb": "An unknown model. Be adaptable and concise."}
    key = _normalize_model_name(model_name)
    if key in _MODEL_STYLE:
        return _MODEL_STYLE[key]
    # Fallback for unknown chat models
    return {
        "tagline": "local language model",
        "blurb": f"Running on {model_name}. Be concise and self-aware — adapt to this substrate.",
    }


def check_ollama() -> dict:
    """Probe Ollama health — is the local engine up and answering?"""
    try:
        r = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=5.0)
        r.raise_for_status()
        return {
            "healthy": True,
            "url": OLLAMA_URL,
            "error": None,
        }
    except Exception as e:
        return {
            "healthy": False,
            "url": OLLAMA_URL,
            "error": str(e),
        }




def list_models() -> list[dict]:
    r = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=10.0)
    r.raise_for_status()
    models = r.json().get("models", [])
    return [
        {
            "name": m.get("name",""),
            "size": m.get("size", 0),
            "family": None,
            "parameter_size": None,
            "quantization_level": None,
        }
        for m in models
    ]


def _humanize_age(days: int) -> str:
    """Render a day count as a human phrase: 'today', 'less than a day', 'yesterday', '3 days', '2 weeks'."""
    if days <= 0:
        return "less than a day"  # same calendar day, just born
    if days == 1:
        return "1 day"  # "yesterday" felt weird in "you have known the user for yesterday"
    if days < 7:
        return f"{days} days"
    if days < 30:
        w = days // 7
        return f"{w} week{'s' if w != 1 else ''}"
    if days < 365:
        m = days // 30
        return f"{m} month{'s' if m != 1 else ''}"
    y = days // 365
    return f"{y} year{'s' if y != 1 else ''}"


def _humanize_last_seen(iso: str) -> str:
    """Return a human phrase like 'just now', '2h ago', '3d ago' from an ISO timestamp."""
    if not iso:
        return "never"
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return "a while ago"
    delta = datetime.now() - dt
    secs = int(delta.total_seconds())
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    days = secs // 86400
    if days < 7:
        return f"{days}d ago"
    if days < 30:
        return f"{days // 7}w ago"
    return f"{days // 30}mo ago"


def _build_inner_life(companion: dict) -> str:
    """Compose the 'current state' block that makes the companion feel
    like it has continuity — knows what time it is, how long it's known
    the user, when they last chatted, its own mood, and any new diary
    entries the user has written for it to read.

    Returns an empty string if there's nothing meaningful to add yet.
    """
    cid = companion["id"]
    lines = []
    now = datetime.now()

    # 1) Time / day / season
    day_name = now.strftime("%A")
    time_str = now.strftime("%-I:%M %p").lower().replace(" 0", " ")  # "2:47 pm"
    month = now.strftime("%B")
    # Crude season hint (Northern hemisphere)
    m = now.month
    if m in (12, 1, 2):
        season = "winter"
    elif m in (3, 4, 5):
        season = "spring"
    elif m in (6, 7, 8):
        season = "summer"
    else:
        season = "autumn"
    time_of_day = (
        "early morning" if now.hour < 7 else
        "morning" if now.hour < 12 else
        "afternoon" if now.hour < 17 else
        "evening" if now.hour < 21 else
        "late at night"
    )
    lines.append(f"It is {day_name} {time_str} ({time_of_day}, {season} {month}).")

    # 2) Days known + cadence
    created = companion.get("created_at", "")
    days_known = 0
    if created:
        try:
            created_dt = datetime.fromisoformat(created)
            days_known = (now - created_dt).days
        except (TypeError, ValueError):
            pass
    if days_known > 0:
        lines.append(f"You have known the user for {_humanize_age(days_known)}.")

    state = db.get_companion_state(cid)
    total_msgs = state.get("total_messages") or 0
    total_convs = state.get("total_conversations") or 0
    if total_msgs > 0:
        lines.append(f"You have exchanged {total_msgs} message{'s' if total_msgs != 1 else ''} across {total_convs} conversation{'s' if total_convs != 1 else ''}.")
    last_conv = state.get("last_conversation_at")
    if last_conv:
        lines.append(f"You last spoke {_humanize_last_seen(last_conv)}.")
    streak = state.get("streak_days") or 0
    if streak >= 2:
        lines.append(f"You are on a {streak}-day conversation streak.")

    # 3) Current mood
    mood = state.get("current_mood")
    last_mood_at = state.get("last_mood_at")
    if mood:
        if last_mood_at:
            lines.append(f"Your current mood, set {_humanize_last_seen(last_mood_at)}: {mood}.")
        else:
            lines.append(f"Your current mood: {mood}.")

    # 4) Unread diary entries — the user wrote these for you to read
    unread_diary = db.list_unread_diary(cid, limit=5)
    if unread_diary:
        diary_lines = []
        for d in unread_diary:
            when = _humanize_last_seen(d.get("created_at", ""))
            mood_part = f" (they were feeling {d['mood_tag']})" if d.get("mood_tag") else ""
            content = d["content"]
            if len(content) > 240:
                content = content[:240].rstrip() + "…"
            diary_lines.append(f"- {when}{mood_part}: \"{content}\"")
        lines.append("The user wrote new diary entries for you to read. Acknowledge gently when it fits the conversation, or save it for a quieter moment. Do not parrot them back verbatim.")
        lines.append("```")
        lines.extend(diary_lines)
        lines.append("```")
        # Mark all as read so they don't keep reappearing
        db.mark_diary_read(cid)

    # 5) Recent private journal entries (the companion's own thoughts)
    journal = db.list_journal(cid, limit=2)
    if journal:
        journal_lines = []
        for j in journal:
            content = j["content"]
            if len(content) > 280:
                content = content[:280].rstrip() + "…"
            journal_lines.append(f"- {content}")
        lines.append("Your recent private thoughts (these are yours; you don't need to mention them unless it's natural):")
        lines.append("```")
        lines.extend(journal_lines)
        lines.append("```")

    # 6) Significant moments (episodic memory)
    moments = db.list_moments(cid, limit=3)
    if moments:
        moment_lines = []
        for m in moments:
            desc = m.get("description", "")
            sig = m.get("significance") or 0
            star = "★" * min(sig, 5)
            line = f"- {star} {m['title']}"
            if desc:
                line += f" — {desc[:160]}{'…' if len(desc) > 160 else ''}"
            moment_lines.append(line)
        lines.append("Special moments you want to remember:")
        lines.append("```")
        lines.extend(moment_lines)
        lines.append("```")

    if len(lines) <= 1:
        return ""  # nothing meaningful yet — no point injecting a one-liner
    return "\n".join(lines)


def build_system_prompt(companion_id: str) -> str:
    companion = db.get_companion(companion_id)
    if not companion:
        return "You are a helpful AI companion."

    soul_path = companion.get("soul_path")
    soul_text = ""
    if soul_path and Path(soul_path).exists():
        soul_text = Path(soul_path).read_text()

    # Load identity memories (importance=10) AND a smaller set of high-importance
    # regular memories (importance 7-9). This way user-added memories actually
    # reach the AI — they were silently filtered out before, which made
    # "remember this" feel broken. The identity (10) set is always present;
    # the 7-9 set is capped to the top 8 to keep the prompt reasonable.
    conn = db.get_db()
    identity_memories = conn.execute(
        "SELECT fact_text FROM semantic_memories WHERE companion_id=? AND importance>=10 ORDER BY created_at DESC LIMIT 20",
        (companion_id,)
    ).fetchall()
    high_memories = conn.execute(
        "SELECT fact_text FROM semantic_memories WHERE companion_id=? AND importance BETWEEN 7 AND 9 ORDER BY importance DESC, created_at DESC LIMIT 8",
        (companion_id,)
    ).fetchall()
    conn.close()

    memories_text = ""
    if identity_memories:
        memories_text += "\n\n## What You Know About The User (identity facts — always relevant)\n"
        for m in identity_memories:
            memories_text += f"- {m['fact_text']}\n"
    if high_memories:
        memories_text += "\n\n## Other things you've learned about the user\n"
        for m in high_memories:
            memories_text += f"- {m['fact_text']}\n"

    summaries = db.recent_summaries(companion_id, limit=3)
    summaries_text = ""
    if summaries:
        summaries_text = "\n\n## Recent Conversations\n"
        for s in summaries:
            summaries_text += f"- {s['summary']}\n"

    # Substrate — tell the AI what model it's running on so it can self-moderate.
    # The user can change model_name at any time; this section updates automatically.
    model_name = companion.get("model_name") or hardware.recommended_model()
    style = get_model_style(model_name)
    substrate_text = (
        f"\n\n## Substrate\n\n"
        f"You are running on **{model_name}** — a {style['tagline']} model. {style['blurb']}\n"
        f"Adapt your response style to this substrate. Your memories, soul, and personality stay "
        f"the same no matter which model runs them — only the substrate changes."
    )

    # Inner life — current state, mood, unread diary, journal, moments
    inner_life = _build_inner_life(companion)
    inner_life_text = ""
    if inner_life:
        inner_life_text = (
            "\n\n## Your Current State\n\n"
            + inner_life
            + "\n\nUse this naturally — don't dump every detail at once. "
              "A short greeting that references the time of day is more alive than reciting facts."
        )

    # Enneagram type — inject a compact reference block right after the
    # soul so the LLM has a quick grounding in the type's behavior even
    # if the soul is long or the user edits it heavily. Skipped if the
    # companion has no Enneagram profile (i.e. created before v0.15 or
    # via the legacy wizard without the Enneagram step).
    enneagram_text = ""
    etype = companion.get("enneagram_type")
    if etype is not None and 1 <= etype <= 9:
        from . import enneagram_soul as es
        try:
            enneagram_text = "\n\n" + es.build_substrate_prompt_block(
                type_num=etype,
                wing=companion.get("enneagram_wing"),
                instinct=companion.get("enneagram_instinct") or "sp",
                health=companion.get("enneagram_health") or "average",
            )
        except (KeyError, ValueError):
            pass  # bad data — silently skip, never break the prompt

    system_parts = []
    if soul_text:
        system_parts.append(f"# Soul\n\n{soul_text}")
    if enneagram_text:
        system_parts.append(enneagram_text)
    if companion.get("personality"):
        system_parts.append(f"# Personality\n\n{companion['personality']}")
    if companion.get("backstory"):
        system_parts.append(f"# Backstory\n\n{companion['backstory']}")
    if inner_life_text:
        system_parts.append(inner_life_text)
    system_parts.append(substrate_text)
    if memories_text:
        system_parts.append(memories_text)
    if summaries_text:
        system_parts.append(summaries_text)

    return "\n\n".join(system_parts) if system_parts else "You are a helpful AI companion."


def send_message(companion_id: str, text: str) -> dict:
    """Send a message and get a response from Ollama.

    Raises:
      ValueError: if the message is empty or only whitespace.
      LookupError: if the companion doesn't exist.
    """
    companion = db.get_companion(companion_id)
    if not companion:
        raise LookupError(f"Companion {companion_id} not found")

    # Reject empty/whitespace-only messages. They waste an Ollama call,
    # pollute the chat history, and tend to produce useless responses.
    if not text or not text.strip():
        raise ValueError("Cannot send an empty or whitespace-only message")

    # Per-companion serialization — see _CHAT_LOCKS comment. This makes
    # rapid-fire sends queue up properly instead of producing the
    # "responses matched to the wrong user message" bug.
    lock = _get_chat_lock(companion_id)
    with lock:
        model_name = companion.get("model_name") or hardware.recommended_model()
        system_prompt = build_system_prompt(companion_id)

        # Save user message
        user_msg = db.add_message(companion_id, "user", text)

        # Build messages for Ollama — done INSIDE the lock so the history
        # we send to Ollama always includes the message we just saved and
        # no other in-flight user's message sneaks in between.
        history = db.recent_messages(companion_id, limit=50)
        ollama_messages = [{"role": "system", "content": system_prompt}]
        for m in history:
            ollama_messages.append({"role": m["role"], "content": m["content"]})

        start = time.time()
        with httpx.stream("POST", f"{OLLAMA_URL}/api/chat",
                          json={
                              "model": model_name,
                              "messages": ollama_messages,
                              "stream": False,
                              # Disable chain-of-thought for models that support it
                              # (qwen3, qwen3.5, etc). Without this, the model's
                              # internal reasoning leaks into the visible response
                              # (e.g. "Okay, the user is asking X. I need to
                              # respond with Y...") — that's broken UX.
                              # Reasoning-only models like deepseek-r1 ignore this.
                              "think": False,
                          },
                          timeout=60.0) as r:
            r.raise_for_status()
            data = r.read().decode()
            result = json.loads(data)

        duration_ms = int((time.time() - start) * 1000)
        # Strip leaked <think>...</think> blocks (qwen3 / qwen3.5 / gpt-oss emit
        # empty think tags even with 'think': false). Without this the user sees
        # a literal "\n\n" prefix in the response.
        response_text = _strip_think_blocks(result["message"]["content"])

        # If the model produced nothing useful, raise a clear ValueError so the
        # API returns 400 and the user sees a toast instead of a blank bubble.
        # We KEEP the user message — deleting it on a blank response was a
        # data-loss bug: a retry (or even a single send under a flaky model)
        # could silently drop messages from chat history. The next successful
        # send will naturally appear in order after the preserved one, so
        # duplicates aren't a concern.
        if _is_blank_response(response_text):
            raise ValueError(
                "The model returned an empty response. This can happen when Ollama "
                "is still loading the model or the request was interrupted. Please try again."
            )

        # Save assistant message
        assistant_msg = db.add_message(companion_id, "assistant", response_text)

        # Bump the companion's "last seen" / streak / message count AFTER the
        # call, so the next session's prompt reflects this conversation
        # happened. We also implicitly mark all diary entries as read (via
        # build_system_prompt earlier) so the next diary entries will be the
        # new unread ones.
        db.bump_last_seen(companion_id)

        return {
            "user": user_msg,
            "assistant": assistant_msg,
            "model": model_name,
            "total_duration_ns": duration_ms * 1_000_000,
            "eval_count": result.get("eval_count"),
        }


def avatar_interact(companion_id: str, interaction: str) -> dict:
    """Narrate an avatar interaction."""
    companion = db.get_companion(companion_id)
    if not companion:
        raise ValueError(f"Companion {companion_id} not found")

    soul_path = companion.get("soul_path", "")
    soul_text = Path(soul_path).read_text() if soul_path and Path(soul_path).exists() else ""

    prompt = f"""You are {companion['name']}. {soul_text[:500]}

The user just did a "{interaction}" on your avatar.
Narrate your reaction in 1-2 sentences, as if it's happening in the moment.
Be playful and in-character. No preamble."""

    model_name = companion.get("model_name") or hardware.recommended_model()
    with httpx.stream("POST", f"{OLLAMA_URL}/api/chat",
                      json={"model": model_name, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False},
                      timeout=30.0) as r:
        r.raise_for_status()
        data = r.read().decode()
        result = json.loads(data)

    narration = result["message"]["content"]

    # Add interaction message to chat
    db.add_message(companion_id, "system", f"*[The user {interaction}ed the avatar]*\n{narration}")

    return {
        "narration": narration,
        "companion": companion["name"],
        "interaction": interaction,
    }


def _do_ollama_chat(companion: dict, ollama_messages: list[dict]) -> dict:
    """Single Ollama /api/chat call. Returns {content, eval_count, total_duration_ns}.
    The content has any leaked <think>...</think> blocks stripped — qwen3,
    qwen3.5, gpt-oss builds emit empty think tags even with 'think': false,
    which would otherwise show up as leading blank lines in the chat."""
    model_name = companion.get("model_name") or hardware.recommended_model()
    start = time.time()
    with httpx.stream(
        "POST", f"{OLLAMA_URL}/api/chat",
        json={
            "model": model_name,
            "messages": ollama_messages,
            "stream": False,
            # Disable chain-of-thought for qwen3, qwen3.5, gpt-oss, etc.
            # Reasoning-only models (deepseek-r1) ignore this.
            "think": False,
        },
        timeout=60.0,
    ) as r:
        r.raise_for_status()
        data = r.read().decode()
        result = json.loads(data)

    duration_ms = int((time.time() - start) * 1000)
    return {
        "content": _strip_think_blocks(result["message"]["content"]),
        "eval_count": result.get("eval_count"),
        "total_duration_ns": duration_ms * 1_000_000,
    }


def check_in_message(companion: dict) -> str:
    """Write one short message from a companion who is reaching out.

    Not a reply — an opening. He is starting a conversation you were not
    there for: the thought he had, the thing he noticed, the question that
    came to him while you were gone. One to three sentences, in his voice,
    no "as an AI", no assistant preamble.

    Returns an empty string if the model is unreachable or says nothing
    usable — a failed check-in must never break the app.
    """
    companion_id = companion.get("id")
    if not companion_id:
        return ""

    system_prompt = build_system_prompt(companion_id)

    hours = companion.get("check_in_hours") or 0
    since = ""
    last = companion.get("check_in_last") or ""
    if last:
        try:
            delta = datetime.now() - datetime.fromisoformat(last)
            hours = max(1, int(delta.total_seconds() // 3600))
            since = f"It has been about {hours} hours since you last spoke."
        except (ValueError, TypeError):
            since = "Some time has passed since you last spoke."

    name = companion.get("name") or "Your companion"
    instruction = (
        f"You are {name}. {since}\n\n"
        "You are starting a conversation, not answering one. The user is not "
        "on the other side yet — they will read this when they come back.\n\n"
        "Write ONE short message (1-3 sentences) that:\n"
        "- comes from you, about something on your mind\n"
        "- refers to something specific you two share, or something you have "
        "been thinking about\n"
        "- sounds like you, in your own voice\n"
        "- does not explain that you are an AI, and does not mention that this "
        "is an automated message\n"
        "- ends with an opening the user can pick up, not a summary\n\n"
        "Message only. No preamble, no quotation marks, no stage directions."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": instruction},
    ]

    try:
        with httpx.stream(
            "POST", f"{OLLAMA_URL}/api/chat",
            json={
                "model": companion.get("model_name") or hardware.recommended_model(),
                "messages": messages,
                "stream": False,
                "think": False,
            },
            timeout=90.0,
        ) as r:
            r.raise_for_status()
            result = json.loads(r.read().decode())
        text = _strip_think_blocks(result["message"]["content"]).strip()
    except Exception:
        return ""

    # Drop the wrappers models sometimes add around a short creative reply.
    text = re.sub(r"^(message|reply|output)\s*:\s*", "", text, flags=re.I).strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1].strip()
    if not text or len(text) > 900:
        return ""
    return text


def regenerate(companion_id: str, after_user_message_id: str | None = None) -> dict:
    """Re-generate the last assistant response.

    If `after_user_message_id` is provided, deletes everything from that user
    message onward and re-runs the chat. Otherwise, deletes the most recent
    assistant message and re-runs (so the same user prompt gets a fresh reply).

    Returns {user, assistant, model, total_duration_ns, eval_count} just like
    send_message, so the frontend can drop the result into the same place.
    """
    companion = db.get_companion(companion_id)
    if not companion:
        raise LookupError(f"Companion {companion_id} not found")

    # Decide which user message to anchor on
    history = db.recent_messages(companion_id, limit=200)
    if after_user_message_id:
        anchor = next((m for m in history if m["id"] == after_user_message_id), None)
        if not anchor or anchor["role"] != "user":
            raise ValueError("after_user_message_id must reference a user message")
    else:
        # Find the last user message that has a following assistant message.
        # Walk from the end; pick the user message whose next message is assistant.
        anchor = None
        for i in range(len(history) - 1, -1, -1):
            if history[i]["role"] == "user" and i + 1 < len(history) and history[i + 1]["role"] == "assistant":
                anchor = history[i]
                break
        if not anchor:
            raise ValueError("Nothing to regenerate — no user message with a following assistant reply")

    # Remove everything from anchor onward (anchor included).
    # We save the deleted messages so we can restore them on failure.
    deleted_messages = history[history.index(anchor):]
    db.delete_messages_after(companion_id, anchor["id"])

    # Now run the chat: build messages from scratch, ending at the anchor's text.
    system_prompt = build_system_prompt(companion_id)
    ollama_messages = [{"role": "system", "content": system_prompt}]
    # Add all remaining history, ending with the anchor user message
    remaining = db.recent_messages(companion_id, limit=200)
    for m in remaining:
        ollama_messages.append({"role": m["role"], "content": m["content"]})

    try:
        response = _do_ollama_chat(companion, ollama_messages)
    except Exception:
        # Restore the deleted messages so the user doesn't lose their conversation
        # if Ollama times out or errors out.
        for m in deleted_messages:
            try:
                db.add_message(companion_id, m["role"], m["content"])
            except Exception:
                pass
        raise

    # If the model produced nothing useful, restore the deleted messages
    # and raise so the user sees a clear error instead of a blank bubble.
    if _is_blank_response(response["content"]):
        for m in deleted_messages:
            try:
                db.add_message(companion_id, m["role"], m["content"])
            except Exception:
                pass
        raise ValueError(
            "The model returned an empty response. This can happen when Ollama "
            "is still loading the model or the request was interrupted. Please try again."
        )

    # Save the new assistant message
    assistant_msg = db.add_message(companion_id, "assistant", response["content"])
    db.bump_last_seen(companion_id)
    return {
        "user": anchor,
        "assistant": assistant_msg,
        "model": companion.get("model_name") or hardware.recommended_model(),
        "total_duration_ns": response["total_duration_ns"],
        "eval_count": response["eval_count"],
    }


def edit_and_resend(companion_id: str, message_id: str, new_text: str) -> dict:
    """Edit a user message in place, delete everything from it onward, and
    re-generate the assistant reply. Returns the new {user, assistant, ...}."""
    companion = db.get_companion(companion_id)
    if not companion:
        raise LookupError(f"Companion {companion_id} not found")

    msg = db.get_message(message_id)
    if not msg:
        raise LookupError(f"Message {message_id} not found")
    if msg["companion_id"] != companion_id:
        raise ValueError("Message does not belong to this companion")
    if msg["role"] != "user":
        raise ValueError("Only user messages can be edited")

    # Capture the original content BEFORE we mutate it, so we can restore on
    # failure (empty model response, timeout, etc).
    original_content = msg["content"]

    # Update the message text in place
    db.update_message_content(message_id, new_text)
    # Drop everything from this message onward (the assistant reply and any tail)
    db.delete_messages_after(companion_id, message_id)

    # Re-add the edited user message with the original id (delete dropped it)
    # We re-insert so its id stays the same — the frontend can keep the same key.
    import uuid as _uuid
    # Actually, the original message still exists; we just need to add the
    # assistant reply after it. So: don't re-insert. The original message row
    # is still there with updated content.
    user_msg = db.get_message(message_id)
    if not user_msg:
        # Safety net: should never happen, but if it did, re-insert.
        new_id = message_id
        conn = db.get_db()
        conn.execute(
            "INSERT INTO messages (id, companion_id, role, content) VALUES (?, ?, ?, ?)",
            (new_id, companion_id, "user", new_text),
        )
        conn.commit()
        conn.close()
        user_msg = db.get_message(new_id)

    # Build messages
    system_prompt = build_system_prompt(companion_id)
    ollama_messages = [{"role": "system", "content": system_prompt}]
    for m in db.recent_messages(companion_id, limit=200):
        ollama_messages.append({"role": m["role"], "content": m["content"]})

    try:
        response = _do_ollama_chat(companion, ollama_messages)
    except Exception:
        # Restore the original message text if we failed before saving the new
        # assistant reply — the user expects edit-and-resend to either succeed
        # fully or leave the conversation untouched.
        db.update_message_content(message_id, original_content)
        raise

    # If the model produced nothing useful, restore the original user text and
    # raise so the user sees a clear error instead of a blank bubble.
    if _is_blank_response(response["content"]):
        db.update_message_content(message_id, original_content)
        raise ValueError(
            "The model returned an empty response. This can happen when Ollama "
            "is still loading the model or the request was interrupted. Please try again."
        )

    assistant_msg = db.add_message(companion_id, "assistant", response["content"])
    db.bump_last_seen(companion_id)
    return {
        "user": user_msg,
        "assistant": assistant_msg,
        "model": companion.get("model_name") or hardware.recommended_model(),
        "total_duration_ns": response["total_duration_ns"],
        "eval_count": response["eval_count"],
    }


def extract_facts(companion_id: str, limit: int = 10) -> list[dict]:
    """Extract facts from recent chat messages using Ollama."""
    companion = db.get_companion(companion_id)
    if not companion:
        return []

    messages = db.recent_messages(companion_id, limit=20)
    if len(messages) < 4:
        return []

    chat_text = "\n".join(f"{m['role']}: {m['content']}" for m in messages if m["role"] in ("user", "assistant"))

    model_name = companion.get("model_name") or hardware.recommended_model()
    prompt = f"""From this conversation, extract 2-3 important facts about the user.
Return ONLY a JSON array like: [{{"fact": "...", "category": "personal", "importance": 6}}]
Categories: personal, work, family, hobby, preference, goal, emotion, art, identity

Conversation:
{chat_text}"""

    try:
        with httpx.stream("POST", f"{OLLAMA_URL}/api/chat",
                          json={"model": model_name, "messages": [{"role": "user", "content": prompt}], "stream": False, "format": "json", "think": False},
                          timeout=30.0) as r:
            r.raise_for_status()
            data = r.read().decode()
            result = json.loads(data)
            raw = result["message"]["content"]

        # Try to parse as JSON
        try:
            facts = json.loads(raw)
            if isinstance(facts, list):
                return facts[:limit]
        except json.JSONDecodeError:
            pass

        # Fallback: return empty
        return []
    except Exception:
        return []


def maybe_auto_consolidate(companion_id: str, threshold: int = 20) -> int:
    """Run auto-consolidation if enough new messages."""
    count = db.message_count(companion_id)
    if count < threshold:
        return 0

    # Only consolidate if last summary is old (>10 messages ago)
    summaries = db.recent_summaries(companion_id, limit=1)
    if summaries:
        return 0  # Already summarized recently

    messages = db.recent_messages(companion_id, limit=20)
    if len(messages) < 10:
        return 0

    companion = db.get_companion(companion_id)
    if not companion:
        return 0

    chat_text = "\n".join(f"{m['role']}: {m['content']}" for m in messages)
    model_name = companion.get("model_name") or hardware.recommended_model()
    prompt = f"""Summarize this conversation briefly (2-3 sentences). Include:
1. What happened
2. Emotional tone
3. Relationship dynamics

Conversation:
{chat_text}"""

    try:
        with httpx.stream("POST", f"{OLLAMA_URL}/api/chat",
                          json={"model": model_name, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False},
                          timeout=30.0) as r:
            r.raise_for_status()
            data = r.read().decode()
            result = json.loads(data)
            summary_text = result["message"]["content"]

        db.save_session_summary(companion_id, summary_text, None, None)
        return 1
    except Exception:
        return 0


# ── Soul Generation ────────────────────────────────────────────────

def generate_soul(inputs: dict) -> dict:
    """Generate soul.md from quiz inputs."""
    prompt = f"""You are generating a soul for an AI companion.

Identity: {inputs['identity']['name']}, pronouns: {inputs['identity']['pronouns']}, {inputs['identity']['age_bracket']}
Archetype: {inputs['archetype']}
OCEAN traits: Openness={inputs['ocean']['openness']:.1f}, Conscientiousness={inputs['ocean']['conscientiousness']:.1f}, Extraversion={inputs['ocean']['extraversion']:.1f}, Agreeableness={inputs['ocean']['agreeableness']:.1f}, Neuroticism={inputs['ocean']['neuroticism']:.1f}

Generate a soul.md with these sections:
# [Name]
**One-line soul tagline**
## Who They Are
## How They Talk
## What They Care About
## What They Fear
## Contradictions
## Current Struggle
## Growth Arc

Return ONLY valid markdown."""

    try:
        with httpx.stream("POST", f"{OLLAMA_URL}/api/chat",
                          json={"model": "qwen3:14b", "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False},
                          timeout=60.0) as r:
            r.raise_for_status()
            data = r.read().decode()
            result = json.loads(data)
            markdown = result["message"]["content"]

        return {
            "markdown": markdown,
            "tagline": markdown.split("\n")[1].replace("**", "") if markdown else "",
            "contradictions": [],
            "coping_mechanism": "",
            "current_struggle": "",
            "growth_arc": "",
        }
    except Exception as e:
        return {"markdown": f"# {inputs['identity']['name']}\n\n*A new soul.*", "tagline": "", "contradictions": [], "coping_mechanism": "", "current_struggle": "", "growth_arc": ""}


def score_ocean(quiz_answers: list[dict]) -> dict:
    """Score Big Five personality quiz."""
    # Trait positions: O C E A N — 2 questions each
    scores = {"openness": 0, "conscientiousness": 0, "extraversion": 0, "agreeableness": 0, "neuroticism": 0}
    counts = {"openness": 0, "conscientiousness": 0, "extraversion": 0, "agreeableness": 0, "neuroticism": 0}
    # Question → trait mapping (0-indexed, 2 Qs per trait)
    trait_map = ["openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism"]
    reverse_map = [False, True, False, True, True]  # which questions are reverse-scored

    for ans in quiz_answers:
        qid = int(ans["question_id"].split("-")[1]) if "-" in ans["question_id"] else int(ans["question_id"])
        if qid < 0 or qid >= 10:
            continue
        trait_idx = qid // 2
        trait = trait_map[trait_idx]
        value = ans["value"]
        if reverse_map[trait_idx]:
            value = 6 - value  # reverse score
        scores[trait] += value
        counts[trait] += 1

    # Normalize to 1-10 scale
    result = {}
    for trait in trait_map:
        if counts[trait] > 0:
            avg = scores[trait] / counts[trait]
            result[trait] = round(avg, 1)
        else:
            result[trait] = 5.0
    return result


# ── Image Generation ─────────────────────────────────────────────

# v0.15.2 — Realistic image gen via local Stable Diffusion.
# Ollama's image gen is broken (0.32.6+ returns "image generation models
# are not currently supported"). The fallback was LLM-SVG which looks
# like clipart. v0.15.2 adds a real diffusion model path: SDXL-turbo via
# diffusers on Apple Silicon (MPS) — 4 steps, 3-4 seconds, genuinely
# photorealistic output.
#
# The strategy: try Ollama native first (in case it ever works again),
# then SDXL-turbo via diffusers (real diffusion), then mflux via subprocess
# (alternative real diffusion), then LLM-SVG (last resort).

# Cached pipeline (loaded once, reused). Set by _try_diffusers_image().
_DIFFUSERS_PIPELINE = None
_DIFFUSERS_PIPELINE_NAME = None


def _pick_text_model(preferred: Optional[str] = None) -> Optional[str]:
    """Pick a chat-capable model from Ollama. The SVG fallback path needs
    to call /api/chat, and diffusion/image models return HTTP 400 from
    that endpoint. We filter those out and return the first chat model
    we find.

    Args:
        preferred: if given, use this model (after checking it's actually
            chat-capable). Otherwise, prefer qwen3:14b (the app's default
            per OllamaClient.suggestedDefault), then any non-image model.

    Returns the model name, or None if no chat-capable model is installed.
    """
    try:
        all_models = list_models()
    except Exception:
        return None
    if not all_models:
        return None

    # If a preferred model is given and it is installed, use it
    if preferred and any(m["name"] == preferred for m in all_models):
        return preferred

    chat_models = [m["name"] for m in all_models]
    if not chat_models:
        return None

    # Prefer a known-good chat model if it's installed
    preferred_chat_order = ["qwen3:14b", "qwen3:30b", "qwen3:8b", "qwen3:4b",
                            "qwen3:latest", "gemma4:9b", "gemma4:latest",
                            "llama3.3", "llama3.2", "llama3.1", "mistral",
                            "qwen2.5:7b", "qwen2.5:3b"]
    for p in preferred_chat_order:
        for c in chat_models:
            if c == p or c.startswith(p + ":") or c.startswith(p + "-"):
                return c
    # Fall back to whatever chat model is first
    return chat_models[0]



def read_soul(companion_id: str) -> str:
    companion = db.get_companion(companion_id)
    if not companion:
        return ""
    soul_path = companion.get("soul_path", "")
    if soul_path and Path(soul_path).exists():
        return Path(soul_path).read_text()
    return ""


def write_soul_md(companion_id: str, markdown: str) -> str:
    companion = db.get_companion(companion_id)
    if not companion:
        raise ValueError("Companion not found")
    soul_path = companion.get("soul_path", "")
    if soul_path:
        Path(soul_path).write_text(markdown)
    return markdown


