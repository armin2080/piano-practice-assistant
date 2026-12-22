"""Tests for the balanced repertoire rotation engine."""

from __future__ import annotations

from app.models import PlayHistory
from app.repositories import RotationRepository


def test_normal_rotation_and_new_cycle(session, clock, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")
    c = repertoire.create_song(title="C")

    first = recommendations.get_or_recommend()
    assert first.song.id == a.id
    assert first.cycle.number == 1

    clock.advance()
    completed = recommendations.complete_current()
    assert completed.recorded is True
    assert completed.played_song.id == a.id
    assert completed.next.song.id == b.id

    clock.advance()
    completed = recommendations.complete_current()
    assert completed.next.song.id == c.id

    clock.advance()
    completed = recommendations.complete_current()
    assert completed.next.song.id == a.id
    assert completed.next.cycle.number == 2
    assert completed.next.cycle_completed is True
    assert completed.next.started_new_cycle is True

    play_count = session.query(PlayHistory).count()
    assert play_count == 3
    assert a.total_plays == b.total_plays == c.total_plays == 1

    cycle_one = RotationRepository(session).get_by_number(1)
    assert cycle_one.completed_at is not None
    assert all(entry.played_at is not None for entry in cycle_one.entries)
    cycle_two = RotationRepository(session).get_by_number(2)
    assert cycle_two.completed_at is None
    assert len(cycle_two.entries) == 3


def test_recommendation_again_does_not_record_play(session, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    repertoire.create_song(title="B")

    first = recommendations.get_or_recommend()
    second = recommendations.get_or_recommend()
    third = recommendations.get_or_recommend()

    assert first.song.id == a.id
    assert second.song.id == a.id
    assert third.song.id == a.id
    assert second.already_current is True
    assert a.total_plays == 0
    assert session.query(PlayHistory).count() == 0


def test_new_song_added_mid_cycle_enters_current_cycle(session, clock, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")

    assert recommendations.get_or_recommend().song.id == a.id
    clock.advance()
    recommendations.complete_current()

    c = repertoire.create_song(title="C")
    # B was recommended before C existed. C joins the same cycle as pending,
    # and is available when the user skips B.
    current = recommendations.get_or_recommend()
    assert current.song.id == b.id
    assert current.cycle.number == 1
    assert current.total_in_cycle == 3
    assert current.completed_in_cycle == 1

    skipped = recommendations.skip_current()
    assert skipped.recommendation.song.id == c.id
    assert skipped.recommendation.cycle.number == 1

    clock.advance()
    assert recommendations.complete_current().next.song.id == b.id
    clock.advance()
    completed = recommendations.complete_current()
    assert completed.next.song.id == a.id
    assert completed.next.cycle.number == 2


def test_single_song_repertoire(session, clock, repertoire, recommendations):
    song = repertoire.create_song(title="Only")

    assert recommendations.get_or_recommend().song.id == song.id
    clock.advance()
    completed = recommendations.complete_current()

    assert completed.recorded is True
    assert completed.next.song.id == song.id
    assert completed.next.cycle.number == 2
    assert completed.next.cycle_completed is True
    assert song.total_plays == 1


def test_skip_single_song_does_not_record_play(session, repertoire, recommendations):
    song = repertoire.create_song(title="Only")
    recommendations.get_or_recommend()

    skipped = recommendations.skip_current()
    assert skipped.had_current is True
    assert skipped.recommendation.song.id == song.id
    assert skipped.same_song is True
    assert skipped.recommendation.all_skipped_reset is True
    assert song.total_plays == 0
    assert session.query(PlayHistory).count() == 0


def test_skipping_cycles_through_other_songs(session, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")
    c = repertoire.create_song(title="C")

    assert recommendations.get_or_recommend().song.id == a.id

    first_skip = recommendations.skip_current()
    assert first_skip.skipped_song.id == a.id
    assert first_skip.recommendation.song.id == b.id
    assert first_skip.recommendation.all_skipped_reset is False

    second_skip = recommendations.skip_current()
    assert second_skip.skipped_song.id == b.id
    assert second_skip.recommendation.song.id == c.id

    third_skip = recommendations.skip_current()
    assert third_skip.skipped_song.id == c.id
    assert third_skip.recommendation.song.id == a.id
    assert third_skip.recommendation.all_skipped_reset is True

    assert a.total_plays == b.total_plays == c.total_plays == 0
    assert session.query(PlayHistory).count() == 0


def test_stale_expected_song_does_not_advance_or_record(
    session, clock, repertoire, recommendations
):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")
    assert recommendations.get_or_recommend().song.id == a.id

    clock.advance()
    recorded = recommendations.complete_current(expected_song_id=a.id)
    assert recorded.recorded is True
    assert recorded.next.song.id == b.id

    # A duplicate request carrying A must not record B.
    clock.advance()
    stale = recommendations.complete_current(expected_song_id=a.id)
    assert stale.recorded is False
    assert stale.reason == "stale_recommendation"
    assert session.query(PlayHistory).count() == 1
    assert recommendations.get_or_recommend().song.id == b.id

    stale_skip = recommendations.skip_current(expected_song_id=a.id)
    assert stale_skip.stale is True
    assert stale_skip.skipped_song is None
    assert recommendations.get_or_recommend().song.id == b.id
    assert session.query(PlayHistory).count() == 1


def test_complete_without_recommendation_records_nothing(session, repertoire, recommendations):
    repertoire.create_song(title="A")
    result = recommendations.complete_current()

    assert result.recorded is False
    assert result.reason == "no_current_recommendation"
    assert result.next is None
    assert session.query(PlayHistory).count() == 0


def test_archiving_pending_song_and_restoring_it(session, clock, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")
    c = repertoire.create_song(title="C")

    recommendations.get_or_recommend()
    clock.advance()
    recommendations.complete_current()

    repertoire.archive_song(b.id)
    assert recommendations.get_or_recommend().song.id == c.id

    repertoire.restore_song(b.id)
    # C is still current; skipping it deliberately moves to the restored song.
    result = recommendations.skip_current()
    assert result.recommendation.song.id == b.id
    assert b.is_archived is False
    assert session.query(PlayHistory).count() == 1
    assert a.total_plays == 1


def test_archiving_completed_song_keeps_history_and_skips_it_in_new_cycle(
    session, clock, repertoire, recommendations
):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")

    recommendations.get_or_recommend()
    clock.advance()
    recommendations.complete_current()
    repertoire.archive_song(a.id)

    assert session.query(PlayHistory).count() == 1
    assert a.total_plays == 1

    clock.advance()
    completed = recommendations.complete_current()
    assert completed.played_song.id == b.id
    assert completed.next.cycle.number == 2
    assert completed.next.song.id == b.id  # A is archived and excluded

    repertoire.restore_song(a.id)
    result = recommendations.skip_current()
    assert result.recommendation.song.id == a.id
    assert result.recommendation.cycle.number == 2


def test_archiving_current_recommendation_clears_it(session, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")

    assert recommendations.get_or_recommend().song.id == a.id
    repertoire.archive_song(a.id)

    assert recommendations.get_or_recommend().song.id == b.id
    assert session.query(PlayHistory).count() == 0


def test_archiving_all_songs_and_restoring_one(session, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")

    recommendations.get_or_recommend()
    repertoire.archive_song(a.id)
    repertoire.archive_song(b.id)

    result = recommendations.get_or_recommend()
    assert result.song is None
    assert result.reason == "no_active_songs"

    repertoire.restore_song(a.id)
    restored = recommendations.get_or_recommend()
    assert restored.song.id == a.id
    assert restored.cycle.number == 2


def test_delete_song_removes_history(session, clock, repertoire, recommendations):
    a = repertoire.create_song(title="A")
    repertoire.create_song(title="B")

    recommendations.get_or_recommend()
    clock.advance()
    recommendations.complete_current()
    assert session.query(PlayHistory).count() == 1

    repertoire.delete_song(a.id)
    assert session.query(PlayHistory).count() == 0
    assert repertoire.list_songs(status="active")[0].title == "B"
