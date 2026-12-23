import numpy as np

from batch.utils.look_clustering import build_suggestions, knn, leader_clusters

PARAMS = {"max_distance": 0.12, "dup_distance": 0.03, "min_distinct": 5}


def _at(*degrees):
    """Unit vectors in the plane; the cosine distance of two is 1 - cos(angle between them)."""
    radians = np.radians(np.array(degrees, dtype=np.float32))
    return np.stack([np.cos(radians), np.sin(radians)], axis=1).astype(np.float32)


def test_knn_returns_nearest_other_rows_first():
    idx, sim = knn(_at(0, 10, 50), 2)
    assert idx.tolist() == [[1, 2], [0, 2], [1, 0]]
    assert sim[0, 0] > sim[0, 1]


def test_knn_with_fewer_rows_than_k():
    idx, _ = knn(_at(0, 10), 10)
    assert idx.tolist() == [[1], [0]]


def test_a_chain_of_close_neighbours_does_not_become_one_group():
    x = _at(0, 20, 40, 60, 80, 100)  # each step is 0.06 apart, the ends 1.17
    labels = leader_clusters(x, np.arange(len(x)), 0.12)
    assert len(set(labels.tolist())) >= 3
    assert labels[0] != labels[-1]


def test_two_groups_of_different_images_are_two_suggestions():
    x = _at(0, 16, 32, -16, -32, 180, 196, 212, 164, 148)
    found = build_suggestions(x, max_distance=0.4, dup_distance=0.03, min_distinct=5)  # each group spans 64 degrees
    assert sorted(sorted(s.rows.tolist()) for s in found) == [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9]]
    assert all(s.distinct == 5 and s.share > 0.99 for s in found)
    for s in found:
        assert np.isclose(np.linalg.norm(s.centre), 1.0)
        distances = 1 - x[s.rows] @ s.centre
        assert distances.tolist() == sorted(distances.tolist())  # nearest the centre first


def test_copies_of_one_image_count_once_and_are_not_a_group():
    assert build_suggestions(_at(0, 0, 0, 0, 0), **PARAMS) == []


def test_bigger_and_cleaner_groups_come_first():
    x = _at(*[0 + 16 * i for i in (-2, -1, 0, 1, 2)], *[180 + 15 * i for i in (-3, -2, -1, 0, 1, 2, 3)])
    found = build_suggestions(x, max_distance=0.4, dup_distance=0.03, min_distinct=5)
    assert [s.distinct for s in found] == sorted((s.distinct for s in found), reverse=True)


def test_an_empty_library_gives_nothing():
    assert build_suggestions(np.zeros((0, 512), dtype=np.float32), **PARAMS) == []
    assert build_suggestions(_at(0), **PARAMS) == []


def test_the_neighbour_search_reports_every_row():
    x = np.eye(5, dtype=np.float32)
    counted = []
    build_suggestions(x, max_distance=0.1, dup_distance=0.01, min_distinct=2, on_neighbours=counted.append)
    assert sum(counted) == 5
