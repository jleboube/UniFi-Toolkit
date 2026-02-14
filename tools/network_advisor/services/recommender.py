"""
Local AP placement recommendation algorithm.

Calculates optimal positions based on floor square footage,
construction type, and existing AP placements.
"""
import math
from typing import List, Dict

from tools.network_advisor.analyzer import BASE_SQFT_PER_AP, CONSTRUCTION_PENALTY


def recommend_placements(
    floor_sqft: int,
    construction_type: str,
    existing_placements: List[Dict],
    image_width: int,
    image_height: int,
) -> List[Dict]:
    """
    Generate recommended AP placement positions for a floor.

    Args:
        floor_sqft: Square footage of this floor
        construction_type: One of wood, drywall, concrete, mixed
        existing_placements: List of {x_percent, y_percent} for already-placed APs
        image_width: Floorplan image width in pixels
        image_height: Floorplan image height in pixels

    Returns:
        List of {x_percent, y_percent, reason} for suggested positions
    """
    if floor_sqft <= 0:
        return []

    penalty = CONSTRUCTION_PENALTY.get(construction_type, 1.0)
    effective_sqft_per_ap = BASE_SQFT_PER_AP / penalty
    needed = max(1, round(floor_sqft / effective_sqft_per_ap))
    to_add = max(0, needed - len(existing_placements))

    if to_add == 0:
        return []

    aspect_ratio = image_width / image_height if image_height > 0 else 1.0

    # Grid layout within 10–90% margins
    margin = 10.0
    usable = 100.0 - 2 * margin  # 80% range

    cols = max(1, math.ceil(math.sqrt(to_add * aspect_ratio)))
    rows = max(1, math.ceil(to_add / cols))

    candidates = []
    count = 0
    for r in range(rows):
        for c in range(cols):
            if count >= to_add:
                break
            x = margin + (c + 0.5) * (usable / cols)
            y = margin + (r + 0.5) * (usable / rows)
            candidates.append({"x_percent": round(x, 2), "y_percent": round(y, 2)})
            count += 1

    # Nudge candidates away from existing placements
    min_distance = 15.0  # minimum % Euclidean distance
    for cand in candidates:
        _nudge_from_existing(cand, existing_placements, min_distance, margin)

    # Assign reasons
    results = []
    for cand in candidates:
        reason = _determine_reason(cand, existing_placements)
        results.append({
            "x_percent": cand["x_percent"],
            "y_percent": cand["y_percent"],
            "reason": reason,
        })

    return results


def _nudge_from_existing(
    candidate: Dict,
    existing: List[Dict],
    min_dist: float,
    margin: float,
):
    """Nudge a candidate position away from existing placements if too close."""
    max_iterations = 10
    for _ in range(max_iterations):
        too_close = False
        for ex in existing:
            ex_x = ex.get("x_percent", 50)
            ex_y = ex.get("y_percent", 50)
            dist = math.sqrt(
                (candidate["x_percent"] - ex_x) ** 2
                + (candidate["y_percent"] - ex_y) ** 2
            )
            if dist < min_dist and dist > 0:
                too_close = True
                # Push away from existing placement
                dx = candidate["x_percent"] - ex_x
                dy = candidate["y_percent"] - ex_y
                scale = (min_dist - dist) / dist
                candidate["x_percent"] += dx * scale * 0.5
                candidate["y_percent"] += dy * scale * 0.5
                break

        if not too_close:
            break

    # Clamp to margins
    candidate["x_percent"] = round(max(margin, min(100 - margin, candidate["x_percent"])), 2)
    candidate["y_percent"] = round(max(margin, min(100 - margin, candidate["y_percent"])), 2)


def _determine_reason(candidate: Dict, existing: List[Dict]) -> str:
    """Determine the reason label for a recommended position."""
    if not existing:
        return "Coverage gap"

    # Find nearest existing AP
    min_dist = float("inf")
    nearest = None
    for ex in existing:
        dist = math.sqrt(
            (candidate["x_percent"] - ex.get("x_percent", 50)) ** 2
            + (candidate["y_percent"] - ex.get("y_percent", 50)) ** 2
        )
        if dist < min_dist:
            min_dist = dist
            nearest = ex

    if min_dist > 40:
        return "Coverage gap"
    return "Load balance"
