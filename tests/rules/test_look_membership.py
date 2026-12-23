import pytest

from repository.look_membership import Look, Member, member_level, propose_thresholds

CATS = Look(id=1, sure_max=0.05, possible_max=0.12)
WOLVES = Look(id=2, sure_max=0.08, possible_max=0.10)
NEW = Look(id=3, sure_max=None, possible_max=0.12)


def test_a_rejected_image_is_not_a_member_however_close():
    assert member_level({1: 0.0}, [CATS], "rejected") is None


def test_an_approved_image_is_a_member_however_far():
    assert member_level({}, [CATS], "approved") == Member("approved", None, None)
    assert member_level({1: 0.5, 2: 0.3}, [CATS, WOLVES], "approved") == Member("approved", 0.3, 2)


@pytest.mark.parametrize("distance, level", [(0.05, "sure"), (0.051, "possible"), (0.12, "possible")])
def test_thresholds_are_inclusive(distance, level):
    assert member_level({1: distance}, [CATS], None) == Member(level, distance, 1)


def test_outside_every_look_is_no_member():
    assert member_level({1: 0.121, 2: 0.5}, [CATS, WOLVES], None) is None
    assert member_level({}, [CATS], None) is None


def test_without_a_sure_threshold_nothing_is_sure():
    assert member_level({3: 0.0}, [NEW], None) == Member("possible", 0.0, 3)


def test_the_best_level_wins_across_looks():
    # possible for cats (nearer), sure for wolves
    assert member_level({1: 0.06, 2: 0.07}, [CATS, WOLVES], None) == Member("sure", 0.07, 2)


def test_thresholds_from_approvals_and_rejects():
    assert propose_thresholds([0.02, 0.06], [0.05, 0.09]) == (pytest.approx(0.047), pytest.approx(0.063))


def test_sure_is_never_above_possible():
    sure, possible = propose_thresholds([0.02], [0.08])
    assert sure == possible == pytest.approx(0.023)


def test_without_rejects_possible_reaches_at_least_the_clustering_distance():
    assert propose_thresholds([0.02, 0.04], []) == (pytest.approx(0.043), 0.12)
    assert propose_thresholds([0.2], []) == (pytest.approx(0.203), pytest.approx(0.203))


def test_a_reject_at_the_centre_leaves_nothing_sure():
    sure, possible = propose_thresholds([0.02], [0.001])
    assert sure == 0.0 and possible == pytest.approx(0.023)


def test_without_approvals_there_is_no_proposal():
    assert propose_thresholds([], [0.1]) == (None, None)
