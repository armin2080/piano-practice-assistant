# Rotation specification

This document defines the exact behavior of the balanced-repertoire engine in
`app/services/recommendations.py`. The engine is deterministic: the same
database state and the same active repertoire always produce the same next
piece. It has no dependency on FastAPI or Alexa.

## Terms

| Term | Meaning |
| --- | --- |
| **Active song** | A song whose `is_archived` flag is false. |
| **Cycle** | One pass through the active repertoire. At most one cycle is open (`completed_at IS NULL`). |
| **Cycle entry** | A `(cycle, song)` row with `played_at` set or unset. Exactly one entry per song per cycle. |
| **Pending** | An entry with `played_at IS NULL`. |
| **Played** | An entry with `played_at` set. |
| **Current recommendation** | The persisted song and cycle stored in `app_state`, not an Alexa session attribute. |
| **Skip set** | Persisted song IDs skipped during the current recommendation sequence. |
| **History** | An append-only `play_history` row created only when a play is confirmed. |

## Invariants

1. A song appears at most once in a cycle (`uq_cycle_entries_cycle_song`).
2. Every active song has a pending or played entry in the open cycle.
3. At most one cycle is open at a time.
4. A play is recorded **only** by explicit confirmation (`complete_current`).
   Asking for a recommendation, launching the skill, or skipping never writes
   history.
5. Recommending the same piece again does not change the current recommendation
   and does not increment `total_plays`.
6. All timestamps are stored as UTC and read back as timezone-aware UTC.
7. The database — not the Alexa session — is the source of truth.

## Choosing a recommendation

`get_or_recommend()`:

1. Load (or create) the singleton `app_state` row.
2. Validate the stored current recommendation:
   - the song still exists and is active,
   - the cycle still exists and is open,
   - the cycle entry exists and is not already played.
3. If valid, return it unchanged with `reason = "current"`,
   `already_current = true`.
4. If invalid, clear it and call the selection algorithm.

The selection algorithm:

1. Obtain the open cycle. If none exists, create one containing every active
   song as pending. Set `started_new_cycle = true`.
   - On the very first use this is the first cycle; it is not reported as
     `cycle_completed`.
2. Synchronize membership:
   - add a pending entry for every active song missing from the cycle,
   - remove pending entries for songs that are no longer active (defensive
     repair for manual database edits).
3. If every entry is played (or there are no entries), close the cycle and
   create a new one with all active songs. Set `cycle_completed = true`.
4. Collect pending entries.
5. Remove skip-set IDs that are no longer pending.
6. If the skip set covers every pending candidate, clear the skip set and set
   `all_skipped_reset = true`. This prevents a dead end.
7. Sort candidates by:
   1. never played (`last_played_at IS NULL`) before played,
   2. oldest `last_played_at` first,
   3. smallest song ID last (stable tie-breaker).
8. Persist the selected song, cycle, and recommendation timestamp.
9. Return counts for the cycle.

The ordering is global across cycles, not just within the current cycle. A piece
that was played last week is preferred over one played yesterday, even if both
are pending in the new cycle.

## Confirming a play

`complete_current()`:

1. Validate the current recommendation using the same checks as step 2 above.
2. If invalid, record nothing and return a machine-readable reason:
   - `no_current_recommendation`
   - `stale_recommendation`
   - `song_unavailable`
   - `already_played`
3. On success, in one transaction:
   - set the cycle entry's `played_at`,
   - increment the song's `total_plays`,
   - set the song's `last_played_at`,
   - append a `play_history` row with cycle ID and number,
   - clear the current recommendation and the skip set,
   - select the next recommendation (which may roll the cycle over).
4. Return the recorded song, timestamp, cycle, and next recommendation.

The API maps an unrecorded result to HTTP `409 Conflict`. Alexa explains the
situation and offers a fresh suggestion without writing history.

## Skipping

`skip_current()`:

1. If there is a valid current recommendation, add its song ID to the persisted
   skip set and clear the current recommendation.
2. Select the next pending candidate, excluding skipped IDs.
3. If the current recommendation was already invalid, do not add anything to
   the skip set; just select a fresh candidate.
4. A skip never increments play counts and never writes history.
5. When every pending candidate is skipped, clear the skip set, allow the best
   candidate again, and set `all_skipped_reset = true`. With one active song
   this means the same song is offered again.
6. Confirming a play and starting a new cycle clear the skip set.

The skip set is stored as a JSON list in `app_state.skipped_song_ids_json` and
is pruned to currently pending IDs whenever recommendations are selected.

## Repertoire changes mid-cycle

### Adding a song

The song is added to the **current open cycle** as a pending entry immediately.
Because never-played pieces sort first, it may be recommended before older
pending pieces on the next recommendation. It does not start a new cycle. If no
cycle is open yet, the first recommendation creates one containing all active
songs.

### Archiving a song

- The song is excluded from recommendations immediately.
- Its pending entry in the open cycle is removed.
- Played entries and all play history are preserved.
- If it is the current recommendation, the current recommendation is cleared
  and a replacement is selected.
- Future cycles do not include it.
- Archiving the last active song leaves the app with no recommendation; the
  empty-repertoire behavior applies.

### Restoring a song

- The song becomes active again.
- If the open cycle has no entry for it, a pending entry is added on the next
  recommendation.
- If the open cycle already has a played entry for it (for example, it was
  archived after being played), it stays played for that cycle and becomes
  eligible in the next cycle.
- Its historical play counts and last-played timestamp are retained, so it does
  not automatically jump ahead of never-played pieces.

### Deleting a song

Hard deletion removes the song, its cycle entries, and its play history. Use
archive for normal repertoire changes; deletion is intended for mistakes.

## Empty repertoire

With no active songs:

- `get_or_recommend()` returns `song = null`, `reason = "no_active_songs"`.
- The current recommendation and skip set are cleared.
- Alexa says the repertoire is empty and ends the session.
- Existing play history is untouched (it can only belong to songs that were
  active previously; deleting those songs removes their history).

## Worked examples

Assume A, B, C added in that order with no play history.

| Step | Action | Result |
| --- | --- | --- |
| 1 | Ask for a recommendation | A, cycle 1, pending 3 |
| 2 | Ask again | A, `already_current` |
| 3 | Confirm A | History A; next B |
| 4 | Confirm B | History B; next C |
| 5 | Confirm C | History C; cycle 1 closes; cycle 2 starts; next A |
| 6 | Skip A | Skip A; next B; no history written |
| 7 | Skip B | Skip B; next C |
| 8 | Skip C | All pending skipped; skip set resets; next A |

Now suppose A, B, C exist and A has been played in cycle 1, then D is added:

| Step | Action | Result |
| --- | --- | --- |
| 1 | Add D | D joins the open cycle as pending |
| 2 | Ask for a recommendation | D (never played sorts first), still cycle 1 |
| 3 | Confirm D | History D; next B or C (oldest last-played) |

## Deterministic testing

Services accept an optional `now_fn` clock and operate on a SQLAlchemy
`Session`. Tests use a fake clock and a temporary SQLite database to assert
ordering, cycle rollover, skips, and persistence across a simulated restart
without sleeping or relying on wall-clock time.
