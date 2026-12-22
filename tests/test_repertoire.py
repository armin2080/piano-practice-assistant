"""Repertoire, history, and persistence tests."""

from __future__ import annotations

from app.core.database import Database
from app.models import PlayHistory
from app.services.history import HistoryService
from app.services.recommendations import RecommendationService
from app.services.repertoire import RepertoireService, SongValidationError
from app.services.statistics import StatisticsService


def test_song_creation_and_modification(session, clock, repertoire):
    song = repertoire.create_song(
        title="  Clair   de Lune ",
        composer="  Claude Debussy ",
        notes="  Pedal carefully.\n",
    )
    assert song.title == "Clair de Lune"
    assert song.composer == "Claude Debussy"
    assert song.notes == "Pedal carefully."
    assert song.total_plays == 0
    assert song.added_at == clock.current

    clock.advance()
    updated = repertoire.update_song(
        song.id, title="Clair de Lune (Suite bergamasque)", composer=None
    )
    assert updated.title == "Clair de Lune (Suite bergamasque)"
    assert updated.composer is None
    assert updated.notes == "Pedal carefully."


def test_cycle_status_reports_pending_and_played(repertoire, recommendations):
    song = repertoire.create_song(title="A")
    repertoire.create_song(title="B")

    before = repertoire.cycle_status(song.id)
    assert before.cycle_number is None
    assert before.in_cycle is False
    assert before.is_pending is False

    recommendations.get_or_recommend()
    pending = repertoire.cycle_status(song.id)
    assert pending.cycle_number == 1
    assert pending.in_cycle is True
    assert pending.is_pending is True
    assert pending.played_at is None

    recommendations.complete_current()
    played = repertoire.cycle_status(song.id)
    assert played.cycle_number == 1
    assert played.in_cycle is True
    assert played.is_pending is False
    assert played.played_at is not None


def test_blank_title_is_rejected(repertoire):
    try:
        repertoire.create_song(title="   ")
    except SongValidationError as exc:
        assert "title" in str(exc).lower()
    else:  # pragma: no cover
        raise AssertionError("Blank titles must be rejected")


def test_archive_and_restore(session, repertoire):
    song = repertoire.create_song(title="A", composer="Composer")
    repertoire.archive_song(song.id)

    assert song.is_archived is True
    assert song.archived_at is not None
    assert repertoire.list_songs(status="active") == []
    assert [s.id for s in repertoire.list_songs(status="archived")] == [song.id]

    repertoire.restore_song(song.id)
    assert song.is_archived is False
    assert song.archived_at is None
    assert [s.id for s in repertoire.list_songs(status="active")] == [song.id]


def test_play_history_persists(session, clock, repertoire, recommendations):
    song = repertoire.create_song(title="A")
    recommendations.get_or_recommend()
    clock.advance(seconds=120)
    result = recommendations.complete_current()

    records = HistoryService(session).list(song_id=song.id)
    assert len(records) == 1
    record = records[0]
    assert record.song_id == song.id
    assert record.played_at == result.played_at
    assert record.cycle_number == 1
    assert record.song.title == "A"

    stats = StatisticsService(session, now_fn=clock).get()
    assert stats.total_plays == 1
    assert stats.most_played[0].id == song.id


def test_state_and_history_persist_across_restart(tmp_path, clock):
    db_path = tmp_path / "persist.db"
    database = Database(f"sqlite:///{db_path}")
    database.create_all()
    session = database.session()
    repertoire = RepertoireService(session, now_fn=clock)
    recommendations = RecommendationService(session, now_fn=clock)

    a = repertoire.create_song(title="A")
    b = repertoire.create_song(title="B")
    first = recommendations.get_or_recommend()
    assert first.song.id == a.id
    clock.advance()
    recommendations.complete_current()
    assert recommendations.get_or_recommend().song.id == b.id
    session.close()
    database.dispose()

    # Simulate an application restart by opening the same SQLite file.
    reopened = Database(f"sqlite:///{db_path}")
    reopened.create_all()
    session = reopened.session()
    repertoire = RepertoireService(session, now_fn=clock)
    recommendations = RecommendationService(session, now_fn=clock)

    current = recommendations.get_or_recommend()
    assert current.song.id == b.id
    assert current.already_current is True

    clock.advance()
    completed = recommendations.complete_current()
    assert completed.recorded is True
    assert completed.played_song.id == b.id
    assert completed.next.song.id == a.id
    assert completed.next.cycle.number == 2

    assert session.query(PlayHistory).count() == 2
    session.close()
    reopened.dispose()
