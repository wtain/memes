"""Who belongs to a concept (docs/superpowers/specs/2026-12-23-concept-looks-design.md, "Rules"). Pure."""
from dataclasses import dataclass

from Storage.models import MemberLevel, Verdict

MARGIN = 0.003  # how far a proposed threshold sits from the decision it is derived from
CLUSTER_DISTANCE = 0.12


@dataclass(frozen=True)
class Look:
    id: int
    sure_max: float | None
    possible_max: float


@dataclass(frozen=True)
class Member:
    level: str
    distance: float | None
    look_id: int | None


def member_level(distances: dict[int, float], looks: list[Look], verdict: str | None) -> Member | None:
    """distances: look id -> distance of the image from that look's centre (a look may be left out when the image is
    nowhere near it). The first rule that applies wins: rejected, approved, sure, possible."""
    if verdict == Verdict.REJECTED:
        return None
    known = [(distances[look.id], look) for look in looks if look.id in distances]
    nearest = min(known, key=lambda pair: pair[0], default=None)
    if verdict == Verdict.APPROVED:
        return Member(MemberLevel.APPROVED, nearest[0] if nearest else None, nearest[1].id if nearest else None)
    for level, limit in ((MemberLevel.SURE, lambda look: look.sure_max), (MemberLevel.POSSIBLE, lambda look: look.possible_max)):
        within = [(d, look) for d, look in known if limit(look) is not None and d <= limit(look)]
        if within:
            distance, look = min(within, key=lambda pair: pair[0])
            return Member(level, distance, look.id)
    return None


def propose_thresholds(approved: list[float], rejected: list[float],
                       margin: float = MARGIN) -> tuple[float | None, float | None]:
    """(sure_max, possible_max) suggested by the decisions of one look: possible just past the farthest approval, sure
    just under the nearest reject. Never sure above possible."""
    if not approved:
        return None, None
    reach = max(approved) + margin
    if not rejected:
        return reach, max(reach, CLUSTER_DISTANCE)
    return min(max(0.0, min(rejected) - margin), reach), reach
