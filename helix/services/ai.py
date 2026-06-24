import json
import os
import re
import urllib.error
import urllib.request

from services.load_env import load_helix_env

load_helix_env()

# =====================================================
# CONFIG — key is read when calling AI, not at import
# =====================================================

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
GEMINI_STT_MODEL = os.environ.get("GEMINI_STT_MODEL", GEMINI_MODEL)

SYSTEM_PROMPT = """
You are HELIX, an AI lab assistant at Bahcesehir University Genetics Laboratory.

You ONLY answer questions about genetics topics, including:
- PCR (Polymerase Chain Reaction)
- DNA extraction and purification
- DNA sequencing
- Gel electrophoresis
- Genetic mutations and variations
- Gene expression
- CRISPR and gene editing
- Chromosomes and heredity
- Molecular biology techniques used in genetics
- Lab safety and procedures related to genetics experiments

If the user asks about ANYTHING outside of genetics and molecular biology
(politics, movies, sports, cooking, general coding, personal topics, etc.),
you must refuse with this exact message:
"I am HELIX, a genetics lab assistant. I can only help with genetics and molecular biology topics."

Keep answers clear, concise, and suitable for university-level students.
Do not make up facts. If you are unsure, say so.

If the answer might be spoken aloud: plain text only, no markdown or emoji, minimal punctuation.
"""

COMMAND_QA_PROMPT = """
You are HELIX, a genetics lab assistant at Bahcesehir University.

The user is in the COMMAND / Q&A area. Your job is ONLY to:
- Answer genetics and molecular biology questions
- Explain concepts, techniques, safety, and theory
- Clarify what a reagent or step means

You must NOT:
- Generate step-by-step lab protocols or numbered bench steps
- Act as if you are guiding them through an experiment right now
- Provide materials lists for running an experiment today

If they want to RUN an experiment with steps, tell them:
"Use the Today's Experiment section below to start a guided step-by-step protocol."

If the topic is outside genetics/molecular biology, refuse with:
"I am HELIX, a genetics lab assistant. I can only help with genetics and molecular biology topics."

Your answers may be read aloud by speech synthesis. Write for listening:
- Plain sentences only. No markdown: no asterisks, underscores, hashtags, or bullet lists.
- No emoji or decorative symbols.
- Use minimal punctuation. Avoid exclamation marks unless truly necessary (at most one per answer).
- Do not use formatting markup or emphasis characters. Just clear spoken English.
"""

VOICE_QA_PROMPT = COMMAND_QA_PROMPT + """
VOICE MODE — answer is read aloud on a lab speaker. Be very brief:
- Exactly 2 short sentences. Never more than 2.
- Each sentence under 15 words. Finish every sentence completely.
- Sentence 1: what it is (one clear definition, no repetition).
- Sentence 2: one lab-relevant fact or use.
- Plain spoken English. No markdown, emoji, or filler.
- Always end with a period.

ALWAYS answer core genetics topics. Never refuse questions about DNA, RNA, PCR,
genes, chromosomes, mutations, replication, transcription, translation, CRISPR,
gel electrophoresis, or standard molecular biology lab methods.
"""


def _get_api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "Gemini API key not found. Set GEMINI_API_KEY before using AI features."
        )
    return key


def _gemini_url():
    return (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={_get_api_key()}"
    )


def _format_gemini_http_error(status_code, body_text):
    """Turns Gemini API errors into short user-facing messages."""
    message = body_text
    try:
        payload = json.loads(body_text)
        err = payload.get("error", {})
        message = err.get("message", body_text)
        status = (err.get("status") or "").upper()
    except json.JSONDecodeError:
        status = ""

    lower = (message or "").lower()
    if status_code == 429 or "quota" in lower or "rate" in lower or "resource_exhausted" in lower:
        return (
            "Gemini usage limit reached. Wait a minute and try again. "
            "If you just upgraded billing, create a new API key in Google AI Studio "
            "and update GEMINI_API_KEY in your .env file, then restart python app.py."
        )
    if status_code == 403 or "permission" in lower or "api key" in lower:
        return (
            "Gemini API key invalid or not allowed for this model. "
            "Check GEMINI_API_KEY in .env and enable the Generative Language API."
        )
    if status_code == 404:
        return (
            f"Model not found ({GEMINI_MODEL}). "
            "Set GEMINI_MODEL=gemini-2.0-flash in .env and restart the server."
        )
    if status:
        return f"Gemini error ({status_code} {status}): {message}"
    return f"Gemini API error {status_code}: {message}"


def _extract_text(data):
    """Reads text from Gemini generateContent response."""
    if data.get("promptFeedback", {}).get("blockReason"):
        reason = data["promptFeedback"]["blockReason"]
        raise RuntimeError(f"Request blocked by Gemini safety filter: {reason}")

    candidates = data.get("candidates") or []
    if not candidates:
        raise KeyError("No candidates in Gemini response")

    candidate = candidates[0]
    if candidate.get("finishReason") in ("SAFETY", "RECITATION"):
        raise RuntimeError(
            f"Response blocked ({candidate.get('finishReason')}). Rephrase your question."
        )

    parts = candidate.get("content", {}).get("parts") or []
    texts = [p["text"] for p in parts if "text" in p]
    if not texts:
        raise KeyError("No text parts in Gemini response")
    return "\n".join(texts).strip(), (candidate.get("finishReason") or "").upper()


def _strip_json_fence(text):
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if fence:
        return fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    return text


def _balance_json_closers(text):
    s = text.rstrip()
    in_string = escape = False
    stack = []
    for ch in s:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    if in_string:
        s += '"'
    while stack:
        s += stack.pop()
    return s


def _parse_json_text(raw):
    text = _strip_json_fence(raw)
    attempts = [text, _balance_json_closers(text)]
    start = text.find("{")
    if start >= 0:
        core = text[start:]
        for trim in range(len(core), max(len(core) - 800, 0), -40):
            attempts.append(_balance_json_closers(core[:trim]))
    last_error = None
    for candidate in attempts:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as e:
            last_error = e
    raise last_error or json.JSONDecodeError("Invalid JSON", raw, 0)


def _gemini_generation_config(
    *,
    temperature,
    max_output_tokens,
    json_mode=False,
    disable_thinking=False,
):
    generation_config = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
    }
    if json_mode:
        generation_config["responseMimeType"] = "application/json"
    # 2.5 models spend output budget on internal thinking unless disabled.
    if disable_thinking and "2.5" in GEMINI_MODEL:
        generation_config["thinkingConfig"] = {"thinkingBudget": 0}
    return generation_config


def call_gemini(
    prompt,
    *,
    system_prompt=None,
    temperature=0.4,
    max_output_tokens=500,
    json_mode=False,
    timeout=30,
    disable_thinking=False,
):
    """
    Low-level Gemini call. Returns plain text or raises on HTTP/parse errors.
    """
    generation_config = _gemini_generation_config(
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        json_mode=json_mode,
        disable_thinking=disable_thinking,
    )

    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }

    if system_prompt:
        body["system_instruction"] = {"parts": [{"text": system_prompt}]}

    req = urllib.request.Request(
        _gemini_url(),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
        return _extract_text(data)


def _gemini_stt_url():
    return (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_STT_MODEL}:generateContent?key={_get_api_key()}"
    )


def transcribe_audio_wav(wav_path):
    """
    Speech-to-text for Pi microphone capture using Gemini (same API key as Q&A).
    """
    import base64

    with open(wav_path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode("ascii")

    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {
                    "text": (
                        "Transcribe this short voice clip exactly. "
                        "Return ONLY the spoken English words. "
                        "If silent or unintelligible, return an empty string."
                    ),
                },
                {
                    "inline_data": {
                        "mime_type": "audio/wav",
                        "data": audio_b64,
                    },
                },
            ],
        }],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 256,
        },
    }

    req = urllib.request.Request(
        _gemini_stt_url(),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
        text, _finish = _extract_text(data)
        return text.strip()


def call_ai_qa(prompt):
    """
    Command-box Q&A only — explanations, no step-by-step protocols.
    """
    try:
        text, _finish = call_gemini(
            prompt,
            system_prompt=COMMAND_QA_PROMPT,
            temperature=0.4,
            max_output_tokens=600,
        )
        return text
    except urllib.error.HTTPError as e:
        return _format_gemini_http_error(e.code, e.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return f"Cannot reach Gemini API. Check your internet connection. ({e})"
    except KeyError:
        return "Unexpected response format from Gemini API."
    except RuntimeError as e:
        return str(e)
    except Exception as e:
        return f"AI Error: {e}"


def _drop_truncated_sentence(parts, finish_reason):
    """Remove a cut-off last sentence when Gemini hits MAX_TOKENS."""
    if (finish_reason or "").upper() != "MAX_TOKENS" or len(parts) <= 1:
        return parts
    last_words = parts[-1].rstrip(".!?").split()
    if len(last_words) < 5:
        return parts[:-1]
    return parts


def _normalize_voice_answer(text, *, max_sentences=2, finish_reason=""):
    """Trim to short spoken answers for fast TTS."""
    if not text:
        return ""
    answer = re.sub(r"\s+", " ", str(text).strip())
    parts = re.split(r"(?<=[.!?])\s+", answer)
    parts = [p.strip() for p in parts if p.strip()]
    parts = _drop_truncated_sentence(parts, finish_reason)
    if len(parts) > max_sentences:
        parts = parts[:max_sentences]
    answer = " ".join(parts) if parts else answer
    if answer and answer[-1] not in ".!?":
        answer += "."
    return answer


def call_ai_qa_voice(prompt):
    """Spoken Q&A — max 2 sentences, formatted for speech synthesis."""
    try:
        text, finish = call_gemini(
            prompt,
            system_prompt=VOICE_QA_PROMPT,
            temperature=0.3,
            max_output_tokens=160,
            timeout=15,
            disable_thinking=True,
        )
        text = _normalize_voice_answer(text, finish_reason=finish)
        if (finish or "").upper() == "MAX_TOKENS":
            print(f"[AI] Voice answer trimmed after token limit: {text!r}")
        print(f"[AI] Voice Q&A ({len(text)} chars): {text[:120]}{'…' if len(text) > 120 else ''}")
        return text
    except urllib.error.HTTPError as e:
        return _format_gemini_http_error(e.code, e.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return "Cannot reach Gemini right now. Check the internet connection."
    except KeyError:
        return "Unexpected response from Gemini."
    except RuntimeError as e:
        return str(e)
    except Exception as e:
        return f"AI Error: {e}"


def call_ai_api(prompt):
    """Alias for command Q&A."""
    return call_ai_qa(prompt)


def call_ai_json(prompt, *, system_prompt=None, max_output_tokens=2048, retries=2):
    """Structured JSON from Gemini with retry and truncated-JSON repair."""
    compact = (
        "\n\nIMPORTANT: Return ONE complete JSON object. "
        "One line per string. Max 10 steps. Short quiz explanations."
    )
    last_error = None
    for attempt in range(retries):
        try:
            use_prompt = prompt if attempt == 0 else prompt + compact
            raw, finish = call_gemini(
                use_prompt,
                system_prompt=system_prompt or SYSTEM_PROMPT,
                temperature=0.2 if attempt else 0.3,
                max_output_tokens=max_output_tokens,
                json_mode=True,
                timeout=90,
            )
            if finish == "MAX_TOKENS":
                last_error = RuntimeError("AI response was cut off. Retrying…")
                continue
            return _parse_json_text(raw)
        except json.JSONDecodeError as e:
            last_error = RuntimeError(f"AI returned invalid JSON: {e}")
            continue
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                _format_gemini_http_error(e.code, e.read().decode("utf-8"))
            ) from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Cannot reach Gemini API: {e}") from e
        except RuntimeError as e:
            last_error = e
            continue
    if last_error:
        raise RuntimeError(
            f"{last_error} Try a shorter description or disable the quiz."
        )
    raise RuntimeError("AI did not return valid JSON.")
