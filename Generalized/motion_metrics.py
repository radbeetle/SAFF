"""Framework-neutral per-track motion metrics used by inspection and qualification.

All measurements are taken from decoded local transform samples.  Rotation
distance is sign-invariant geodesic degrees; translation and scale distances
are Euclidean distances from frame zero.  "Meaningful" motion uses the same
effective-exact tolerances as the M3 differential harness.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROTATION_EPSILON_DEG = 0.01
TRANSLATION_EPSILON = 1e-5
SCALE_EPSILON = 1e-5


def _unit(q: Sequence[float]) -> tuple:
    norm = math.sqrt(sum(float(x) * float(x) for x in q))
    if norm <= 0.0 or not math.isfinite(norm):
        return (0.0, 0.0, 0.0, 1.0)
    return tuple(float(x) / norm for x in q)


def quaternion_angle_deg(a: Sequence[float], b: Sequence[float]) -> float:
    ua, ub = _unit(a), _unit(b)
    dot = abs(sum(x * y for x, y in zip(ua, ub)))
    return math.degrees(2.0 * math.acos(min(1.0, max(-1.0, dot))))


def track_motion(track: Any) -> Dict[str, float]:
    translations = list(getattr(track, "translations", []) or [])
    rotations = list(getattr(track, "rotations", []) or [])
    scales = list(getattr(track, "scales", []) or [])
    t0 = translations[0] if translations else (0.0, 0.0, 0.0)
    q0 = rotations[0] if rotations else (0.0, 0.0, 0.0, 1.0)
    s0 = scales[0] if scales else (1.0, 1.0, 1.0)
    return {
        "translation_range": max((math.dist(v, t0) for v in translations), default=0.0),
        "rotation_range_deg": max((quaternion_angle_deg(v, q0) for v in rotations), default=0.0),
        "scale_range": max((math.dist(v, s0) for v in scales), default=0.0),
    }


def summarize_tracks(tracks: Sequence[Any], names: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Return a compact classification and activity account for decoded tracks."""
    rows: List[Dict[str, Any]] = []
    frame_counts = []
    for index, track in enumerate(tracks):
        raw_name = names[index] if names is not None and index < len(names) else None
        name = raw_name if isinstance(raw_name, str) and raw_name.strip() else f"track_{index}"
        metrics = track_motion(track)
        rotations = list(getattr(track, "rotations", []) or [])
        frame_counts.append(len(rotations))
        rows.append({"index": index, "name": name, **metrics})
    frames = max(frame_counts) if frame_counts else 0
    trans = [r for r in rows if r["translation_range"] > TRANSLATION_EPSILON]
    rot = [r for r in rows if r["rotation_range_deg"] > ROTATION_EPSILON_DEG]
    scl = [r for r in rows if r["scale_range"] > SCALE_EPSILON]
    meaningful = bool(trans or rot or scl)
    if not rows:
        motion_class = "unknown"
    elif meaningful:
        motion_class = "animation"
    elif frames <= 1:
        motion_class = "static_pose"
    else:
        motion_class = "held_static"
    root_row = rows[0] if rows else None
    root = None
    if root_row is not None:
        root = {
            "index": 0,
            "name": root_row["name"],
            "translation_range": root_row["translation_range"],
            "rotation_range_deg": root_row["rotation_range_deg"],
            "scale_range": root_row["scale_range"],
            "meaningful": bool(
                root_row["translation_range"] > TRANSLATION_EPSILON
                or root_row["rotation_range_deg"] > ROTATION_EPSILON_DEG
                or root_row["scale_range"] > SCALE_EPSILON
            ),
        }
    return {
        "tracks_analyzed": len(rows),
        "frames": frames,
        "motion_class": motion_class,
        "meaningful_motion": meaningful,
        "animated_bone_count": len({r["index"] for r in trans + rot + scl}),
        "translation_changing_count": len(trans),
        "rotation_changing_count": len(rot),
        "scale_changing_count": len(scl),
        "translation_changing_bones": [r["name"] for r in trans],
        "rotation_changing_bones": [r["name"] for r in rot],
        "scale_changing_bones": [r["name"] for r in scl],
        "max_translation_range": max((r["translation_range"] for r in rows), default=0.0),
        "max_rotation_range_deg": max((r["rotation_range_deg"] for r in rows), default=0.0),
        "max_scale_range": max((r["scale_range"] for r in rows), default=0.0),
        "root": root,
        "thresholds": {
            "rotation_epsilon_deg": ROTATION_EPSILON_DEG,
            "translation_epsilon": TRANSLATION_EPSILON,
            "scale_epsilon": SCALE_EPSILON,
        },
    }

