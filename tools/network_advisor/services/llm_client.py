"""
LLM client for AP placement reasoning via Ollama (OpenAI-compatible API).
"""
import logging
from typing import List, Dict, Optional

from shared.config import get_settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are a Wi-Fi network placement advisor. Given information about a building floor, "
    "existing access point placements, and algorithm-recommended positions, provide a clear, "
    "concise explanation of why the recommended positions make sense. Mention coverage gaps, "
    "load balancing, and construction considerations. Keep your response under 300 words."
)


async def explain_placement(
    floor_info: Dict,
    existing_aps: List[Dict],
    recommendations: List[Dict],
    snapshot: Optional[Dict] = None,
) -> str:
    """
    Send placement context to local LLM and get a natural-language explanation.

    Falls back to a canned summary if Ollama is unreachable.
    """
    settings = get_settings()

    user_prompt = _build_user_prompt(floor_info, existing_aps, recommendations, snapshot)

    try:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key="not-needed",
            timeout=30.0,
        )

        response = await client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=512,
            temperature=0.7,
        )

        text = response.choices[0].message.content or ""
        # Strip <think>...</think> blocks from reasoning models
        import re
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        return text if text else _fallback_summary(floor_info, recommendations)

    except Exception as e:
        logger.warning("LLM call failed, using fallback: %s", e)
        return _fallback_summary(floor_info, recommendations)


def _build_user_prompt(
    floor_info: Dict,
    existing_aps: List[Dict],
    recommendations: List[Dict],
    snapshot: Optional[Dict],
) -> str:
    parts = []

    parts.append(f"Floor: {floor_info.get('floor_label', 'Floor ' + str(floor_info.get('floor_number', 1)))}")
    if floor_info.get("square_feet"):
        parts.append(f"Square footage: {floor_info['square_feet']} sq ft")
    if floor_info.get("construction_type"):
        parts.append(f"Construction: {floor_info['construction_type']}")

    if existing_aps:
        parts.append(f"\nCurrently placed APs ({len(existing_aps)}):")
        for ap in existing_aps:
            name = ap.get("name", ap.get("ap_mac", "Unknown"))
            pos = f"({ap.get('x_percent', '?')}%, {ap.get('y_percent', '?')}%)"
            clients = ap.get("num_sta", "?")
            parts.append(f"  - {name} at {pos}, {clients} clients")
    else:
        parts.append("\nNo APs currently placed on this floor.")

    if recommendations:
        parts.append(f"\nAlgorithm recommends {len(recommendations)} new position(s):")
        for rec in recommendations:
            parts.append(f"  - ({rec['x_percent']}%, {rec['y_percent']}%) — {rec.get('reason', 'N/A')}")

    if snapshot:
        parts.append(f"\nNetwork summary: {snapshot.get('total_clients', 0)} total clients, "
                      f"{snapshot.get('aps_online', 0)}/{snapshot.get('ap_count', 0)} APs online")

    return "\n".join(parts)


def _fallback_summary(floor_info: Dict, recommendations: List[Dict]) -> str:
    n = len(recommendations)
    sqft = floor_info.get("square_feet", "unknown")
    label = floor_info.get("floor_label", f"Floor {floor_info.get('floor_number', 1)}")

    if n == 0:
        return f"No additional APs are needed for {label}. Current coverage appears sufficient."

    reasons = {}
    for rec in recommendations:
        r = rec.get("reason", "Coverage")
        reasons[r] = reasons.get(r, 0) + 1

    reason_text = ", ".join(f"{count} for {reason.lower()}" for reason, count in reasons.items())
    return (
        f"Based on coverage analysis of {label} ({sqft} sq ft), "
        f"{n} additional AP(s) are recommended: {reason_text}. "
        f"The suggested positions are spaced to maximize signal coverage "
        f"while accounting for construction material attenuation."
    )
