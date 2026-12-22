from vigil.analysis.decisions import ObservationVote, decide_observation, decide_tracklet
from vigil.analysis.gallery import PersonScore
from vigil.config.models import FaceConfig
from vigil.core.records import EventRecord, EventType
from vigil.notify.notifier import Notifier


def known_event(person_id=1, camera_id="front"):
    return EventRecord(
        camera_id=camera_id,
        type=EventType.KNOWN_FACE,
        ts_start=1.0,
        person_id=person_id,
    )


def test_per_person_threshold_accepts_a_distance_above_the_global_default():
    scores = [PersonScore(person_id=1, distance=0.32, threshold=0.35)]
    vote = decide_observation(scores, FaceConfig(known_threshold=0.28))

    assert vote.decision == "known"
    assert vote.person_id == 1
    assert vote.threshold == 0.35


def test_per_person_threshold_can_reject_a_distance_the_default_would_accept():
    scores = [PersonScore(person_id=1, distance=0.25, threshold=0.20)]
    vote = decide_observation(scores, FaceConfig(known_threshold=0.28))

    assert vote.decision == "uncertain"


def test_tracklet_uses_the_vote_threshold_for_the_candidate():
    votes = [
        ObservationVote("known", 1, 0.32, 10.0, threshold=0.35),
        ObservationVote("known", 1, 0.32, 8.0, threshold=0.35),
    ]
    decision = decide_tracklet(votes, FaceConfig(known_threshold=0.28, min_votes=2))

    assert decision.decision == "known"
    assert decision.person_id == 1


def test_muted_person_notification_is_recorded_but_not_shown():
    toasts = []
    notifier = Notifier(
        names={1: "Ann"},
        people_meta={1: {"name": "Ann", "notify_enabled": False}},
        toast_callback=lambda title, body: toasts.append((title, body)),
    )

    record = notifier.handle(known_event(), now=100.0)

    assert record.status == "disabled"
    assert record.reason == "person_notify_off"
    assert toasts == []


def test_watchlist_person_toast_is_marked_as_an_alert():
    toasts = []
    notifier = Notifier(
        names={1: "Ann"},
        people_meta={1: {"name": "Ann", "watchlist": True, "alias": "Annie"}},
        toast_callback=lambda title, body: toasts.append((title, body)),
    )

    record = notifier.handle(known_event(), now=100.0)

    assert record.status == "shown"
    assert "alert" in toasts[0][0].lower()
    assert "Annie" in toasts[0][1]
