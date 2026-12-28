from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from familybox.config import Settings
from familybox.domain.models import Device
from familybox.persistence.database import Database
from familybox.playback.fake import FakePlaybackEngine
from familybox.playback.manager import PlaybackManager
from familybox.services.parent_controls import ParentControls


@pytest.fixture
def controls(settings: Settings):
    with Database(settings.database_path) as db:
        db.save_device(Device(id=settings.device_id, name="Bedroom"))
        player = PlaybackManager(FakePlaybackEngine(), db, device_id=settings.device_id)
        try:
            yield ParentControls(db, player)
        finally:
            player.shutdown()


def test_limit_setup_is_serialized(controls):
    def configure(value):
        try:
            controls.save(value, str(value) * 2, str(value) * 2)
        except ValueError:
            return None
        return value

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(configure, [30, 40]))
    assert results.count(None) == 1
    assert controls.playback.status().volume_limit == next(x for x in results if x is not None)


def test_failed_attempts_are_limited(controls):
    controls.save(30, "0132", "0132")
    for _ in range(5):
        with pytest.raises(ValueError, match="Incorrect parent PIN"):
            controls.save(70, "9999")
    with pytest.raises(ValueError, match="Wait a minute"):
        controls.save(70, "0132")
    assert controls.playback.status().volume_limit == 30


def test_failed_persistence_never_leaves_a_higher_limit(controls):
    controls.save(30, "1234", "1234")
    controls.database.connection.execute("""
        CREATE TRIGGER fail_on_update BEFORE UPDATE ON volume_limits
        BEGIN SELECT RAISE(ABORT, 'failed to update'); END
    """)
    with pytest.raises(sqlite3.IntegrityError):
        controls.save(80, "1234")
    assert controls.playback.set_volume(100) == 30
    assert controls.playback.status().volume_limit == 30
