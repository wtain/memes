"""Groups similar images for concept suggestions (docs/superpowers/specs/2026-12-23-concept-looks-design.md, stage 1).

Pure numpy. Every row of `x` is a unit vector, so a dot product is the cosine similarity.

Grouping compares each image with the running centre of a group, not with single members: linking close pairs chains a
library into one blob."""
from dataclasses import dataclass

import numpy as np

NEIGHBOURS = 10  # neighbourhood used for density and for the neighbour share
_CHUNK = 1024


@dataclass(frozen=True)
class Suggestion:
    rows: np.ndarray  # member rows, nearest the centre first
    centre: np.ndarray
    distinct: int  # different images: near-duplicates count once
    share: float  # mean fraction of a member's neighbours that are members too


def knn(x: np.ndarray, k: int, on_rows=None) -> tuple[np.ndarray, np.ndarray]:
    """Indices and similarities of each row's k nearest other rows, nearest first (fewer when there are fewer rows)."""
    n = len(x)
    k = max(0, min(k, n - 1))
    idx = np.zeros((n, k), dtype=np.int64)
    sim = np.zeros((n, k), dtype=np.float32)
    if k == 0:
        return idx, sim
    for start in range(0, n, _CHUNK):
        scores = x[start:start + _CHUNK] @ x.T
        rows = np.arange(len(scores))
        scores[rows, start + rows] = -np.inf
        top = np.argpartition(-scores, k - 1, axis=1)[:, :k]
        top = np.take_along_axis(top, np.argsort(-np.take_along_axis(scores, top, axis=1), axis=1), axis=1)
        idx[start:start + len(scores)] = top
        sim[start:start + len(scores)] = np.take_along_axis(scores, top, axis=1)
        if on_rows:
            on_rows(len(scores))
    return idx, sim


def leader_clusters(x: np.ndarray, order: np.ndarray, max_distance: float, on_step=None) -> np.ndarray:
    """One pass in `order`: a row joins the closest group centre when within max_distance, else starts a group."""
    labels = np.full(len(x), -1, dtype=np.int64)
    sums = np.zeros_like(x)
    centres = np.zeros_like(x)
    count = 0
    for row in order:
        best = -1
        if count:
            similarity = centres[:count] @ x[row]
            candidate = int(np.argmax(similarity))
            if 1.0 - float(similarity[candidate]) <= max_distance:
                best = candidate
        if best < 0:
            best, count = count, count + 1
        labels[row] = best
        sums[best] += x[row]
        centres[best] = sums[best] / np.linalg.norm(sums[best])
        if on_step:
            on_step()
    return labels


def build_suggestions(x: np.ndarray, *, max_distance: float, dup_distance: float, min_distinct: int,
                      on_step=None, on_neighbours=None) -> list[Suggestion]:
    """Groups with at least min_distinct different images, ordered by neighbour share and size together."""
    if len(x) < 2:
        return []
    neighbours, similarity = knn(x, NEIGHBOURS, on_neighbours)
    order = np.argsort(1.0 - similarity.mean(axis=1), kind="stable")  # densest first
    labels = leader_clusters(x, order, max_distance, on_step)

    groups: dict[int, list[int]] = {}
    for row in order:
        groups.setdefault(int(labels[row]), []).append(int(row))

    found = []
    for label, members in groups.items():
        if len(members) < min_distinct:
            continue
        rows = np.array(members)
        distinct = len(set(leader_clusters(x[rows], np.arange(len(rows)), dup_distance).tolist()))
        if distinct < min_distinct:
            continue
        total = x[rows].sum(axis=0)
        centre = total / np.linalg.norm(total)
        rows = rows[np.argsort(1.0 - x[rows] @ centre, kind="stable")]
        wanted = min(NEIGHBOURS, len(rows) - 1)
        share = float((labels[neighbours[rows][:, :wanted]] == label).mean())
        found.append(Suggestion(rows=rows, centre=centre, distinct=distinct, share=share))
    found.sort(key=lambda s: s.share * np.log(s.distinct), reverse=True)
    return found
