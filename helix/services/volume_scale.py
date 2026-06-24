# Scale reagent volumes, sample masses, and solution amounts — not equipment counts.

import re

_SCALABLE_QTY_RE = re.compile(
    r"(?<![\d.])(?P<num>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>"
    r"µL|μL|uL|ul|"
    r"mL|ml|ML|"
    r"(?<![a-zA-Z])L(?![a-zA-Z])|"
    r"mg|g|kg|ng|pg"
    r")\b",
    re.IGNORECASE,
)

# Volume is container/equipment rating, not a reagent amount to scale
_CONTAINER_SPEC_AFTER = re.compile(
    r"^\s*(?:"
    r"(?:(?:micro)?centrifuge\s+)?tubes?|"
    r"beakers?|cylinders?|flasks?|bottles?|plates?"
    r")\b",
    re.IGNORECASE,
)

# Whole line is equipment / consumable count — never scale
_FIXED_LINE_RE = re.compile(
    r"\d+\s*×|"
    r"\b\d+\s*(?:pieces?|pcs?|sheets?)\b|"
    r"\b(?:cheesecloth|measuring\s+cylinder|glass\s+rod|pipette\s+tip|"
    r"vortex|microcentrifuge|thermometer|balance)\b",
    re.IGNORECASE,
)


def _format_num(value):
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    text = f"{value:.3g}"
    if "e" in text.lower():
        return text
    return text.rstrip("0").rstrip(".")


def _is_container_spec(text, match):
    after = text[match.end() : match.end() + 50]
    return bool(_CONTAINER_SPEC_AFTER.match(after))


def is_scalable_line(text):
    """
    True for reagents, solutions, and sample masses (50 g banana, 10 g NaCl, 250 µL buffer).
    False for 2 × beakers, 1 piece cheesecloth, equipment names.
    """
    if not text or _FIXED_LINE_RE.search(text):
        return False

    for m in _SCALABLE_QTY_RE.finditer(text):
        if not _is_container_spec(text, m):
            return True
    return False


def guess_material_scalable(text):
    """Hint for AI / storage; scaling uses is_scalable_line at apply time."""
    return is_scalable_line(text)


def normalize_material_item(entry):
    if isinstance(entry, dict):
        text = (entry.get("text") or entry.get("item") or "").strip()
        if not text:
            return None
        scalable = is_scalable_line(text)
        if "scalable" in entry and entry["scalable"] is False and scalable:
            scalable = True
        elif "scalable" in entry and entry["scalable"] is True:
            scalable = True
        return {"text": text, "scalable": scalable}
    text = str(entry).strip()
    if not text:
        return None
    return {"text": text, "scalable": is_scalable_line(text)}


def materials_as_texts(materials):
    out = []
    for m in materials or []:
        if isinstance(m, dict):
            out.append(m.get("text", ""))
        else:
            out.append(str(m))
    return [t for t in out if t]


def scale_text(text, factor):
    if not text or factor == 1.0:
        return text

    def repl(match):
        if _is_container_spec(text, match):
            return f"{match.group('num')} {match.group('unit')}"
        num = float(match.group("num"))
        return f"{_format_num(num * factor)} {match.group('unit')}"

    return _SCALABLE_QTY_RE.sub(repl, str(text))


def scale_materials(materials, factor):
    scaled = []
    for entry in materials or []:
        item = normalize_material_item(entry)
        if not item:
            continue
        if is_scalable_line(item["text"]):
            scaled.append({**item, "text": scale_text(item["text"], factor), "scalable": True})
        else:
            scaled.append({**item, "scalable": False})
    return scaled


def _strip_step_prefix(text):
    return re.sub(r"^step\s*\d+\s*[:\.\-\)]\s*", "", text.strip(), flags=re.IGNORECASE)


def _format_step_line(step_num, instruction):
    body = _strip_step_prefix(instruction)
    return f"Step {step_num}: {body}" if body else f"Step {step_num}"


def scale_steps(steps, factor):
    out = []
    for i, step in enumerate(steps, start=1):
        instruction = scale_text(step.get("instruction") or "", factor)
        safety = scale_text(step.get("safety") or "", factor) if step.get("safety") else ""
        instruction = _strip_step_prefix(instruction)
        out.append({
            "step": step.get("step", i),
            "instruction": instruction,
            "line": _format_step_line(i, instruction),
            "safety": safety.strip(),
        })
    return out
