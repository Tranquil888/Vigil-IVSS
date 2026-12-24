import numpy as np

from vigil.analysis.unknowns import StrangerGrouper


def unit(vector):
    vector = np.asarray(vector, dtype=np.float32)
    return vector / np.linalg.norm(vector)


def test_similar_visits_join_one_cluster():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)
    second = grouper.assign("front", unit([0.99, 0.01, 0]), now=130.0)
    assert first.id == second.id
    assert second.n_visits == 2


def test_different_faces_get_different_clusters():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)
    second = grouper.assign("front", unit([0, 1, 0]), now=110.0)
    assert first.id != second.id


def test_after_the_window_a_new_cluster_starts():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)
    second = grouper.assign("front", unit([1, 0, 0]), now=200.0)
    assert first.id != second.id


def test_clusters_do_not_cross_cameras():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)
    second = grouper.assign("back", unit([1, 0, 0]), now=101.0)
    assert first.id != second.id


def test_new_cluster_is_flagged_as_new():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    assert grouper.assign("front", unit([1, 0, 0]), now=1.0).is_new is True
    assert grouper.assign("front", unit([1, 0, 0]), now=2.0).is_new is False


def test_configure_keeps_live_clusters_and_ids():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)

    grouper.configure(120.0, 0.5)
    again = grouper.assign("front", unit([1, 0, 0]), now=130.0)

    assert again.id == first.id
    assert again.n_visits == 2
    assert grouper.window_s == 120.0
    assert grouper.threshold == 0.5


def test_seed_next_id_never_reuses_an_existing_cluster():
    grouper = StrangerGrouper()
    grouper.seed_next_id(40)

    assignment = grouper.assign("front", unit([1, 0, 0]), now=1.0)

    assert assignment.id == 40


def test_expired_clusters_are_dropped_to_bound_memory():
    grouper = StrangerGrouper(window_s=60, threshold=0.6)
    first = grouper.assign("front", unit([1, 0, 0]), now=100.0)
    assert grouper.cluster_count() == 1

    second = grouper.assign("front", unit([0, 1, 0]), now=300.0)

    assert second.id != first.id
    assert grouper.cluster_count() == 1


def test_stranger_grouper_ignores_clusters_from_another_embedding_space():
    grouper = StrangerGrouper(window_s=60.0, threshold=0.9)
    first = grouper.assign("front", np.ones(128, dtype=np.float32) / np.sqrt(128), 0.0)
    second = grouper.assign("front", np.ones(512, dtype=np.float32) / np.sqrt(512), 1.0)
    assert first.id != second.id
    assert second.is_new is True


def test_stranger_grouper_clear_keeps_monotonic_ids():
    grouper = StrangerGrouper(window_s=60.0, threshold=0.6)
    first = grouper.assign("front", np.array([1.0, 0.0, 0.0], dtype=np.float32), 0.0)
    grouper.clear()
    assert grouper.cluster_count() == 0
    second = grouper.assign("front", np.array([1.0, 0.0, 0.0], dtype=np.float32), 1.0)
    assert second.id > first.id


def test_stranger_grouper_survives_concurrent_clear_and_assign():
    import threading

    grouper = StrangerGrouper(window_s=60.0, threshold=0.9)
    errors = []

    def assign_many():
        try:
            for index in range(300):
                grouper.assign(
                    "front",
                    np.array([1.0, float(index % 3), 0.0], dtype=np.float32),
                    float(index),
                )
        except Exception as err:
            errors.append(err)

    def clear_many():
        try:
            for _index in range(300):
                grouper.clear()
        except Exception as err:
            errors.append(err)

    first = threading.Thread(target=assign_many)
    second = threading.Thread(target=clear_many)
    first.start()
    second.start()
    first.join(3.0)
    second.join(3.0)
    assert errors == []
