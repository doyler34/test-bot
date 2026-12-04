"""Conflict's control points, and which save bases are them.

A side wins Conflict by holding enough control points (the mission header's m_iControlPointsCap): that starts
a countdown (m_fVictoryTimeout), which pauses while enough of them are being captured and stops if one is lost.
The save keeps the seconds left on a running countdown; this keeps where each map's control points are, read
from the vanilla worlds (worlds/MP/CTI_Campaign_*.ent, m_bIsControlPoint), so the panel can tell who holds them.
Cain and the HQ Commander worlds set it on a prefab instead and aren't listed."""

CONTROL_POINTS = {
    "Everon": (("Levie military base", 7449, 4306), ("Military hospital", 3939, 8456), ("Chotain", 7473, 6698),
               ("Lamentin", 1089, 6029), ("Morton", 4982, 3847), ("Saint-Philippe", 4406, 11035),
               ("Saint-Pierre", 10173, 1540)),
    "Arland": (("Beauregard", 3297, 2860), ("Military base", 1413, 1858)),
    "Montignac": (("Cemetery", 4750, 7299), ("Industrial", 4514, 6886), ("Farm complex", 5149, 7069)),
    "Western Everon": (("Le Moule", 2595, 5385), ("Calvary Hill", 3504, 5819), ("Richemont", 3802, 5006)),
}
# A base HQ this close to a control point is it.
REACH = 300


def mark(bases):
    """(map, {base id: control point name}) for the map whose control points all have a base on them,
    or ("", {}) when none fits."""
    placed = [b for b in bases if b.get("x") is not None]
    for world, points in CONTROL_POINTS.items():
        found = {}
        for name, x, z in points:
            near = min(placed, key=lambda b: (b["x"] - x) ** 2 + (b["z"] - z) ** 2, default=None)
            if near is None or (near["x"] - x) ** 2 + (near["z"] - z) ** 2 > REACH ** 2:
                break
            found[near["id"]] = name
        else:
            return world, found
    return "", {}
