"""Per-player volume ceiling for a trusted home network."""

import hashlib
import re
import secrets
import threading
import time

from familybox.persistence.database import Database
from familybox.playback.manager import PlaybackManager


def _digest(pin: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), salt, 600_000)


class ParentControls:
    def __init__(self, database: Database, playback: PlaybackManager) -> None:
        self.database = database
        self.playback = playback
        self._lock = threading.Lock()
        self._failures = 0
        self._retry_at = 0.0

    @property
    def configured(self) -> bool:
        return self.database.get_volume_limit(self.playback.device_id) is not None

    def load(self) -> None:
        saved = self.database.get_volume_limit(self.playback.device_id)
        if saved:
            self.playback.set_volume_limit(saved[0])

    def save(self, maximum: int, pin: str, confirm: str = "") -> None:
        if not 1 <= maximum <= 100:
            raise ValueError("Choose a volume limit from 1 to 100.")
        if not re.fullmatch(r"[0-9]{4,8}", pin):
            raise ValueError("Use a parent PIN of 4 to 8 digits.")
        # Serialize first-time setup as well as concurrent attempts from other tabs.
        with self._lock:
            device_id = self.playback.device_id
            saved = self.database.get_volume_limit(device_id)
            if saved:
                previous, salt, digest = saved
                if time.monotonic() < self._retry_at:
                    raise ValueError("Too many attempts. Wait a minute and try again.")
                if not secrets.compare_digest(_digest(pin, salt), digest):
                    self._failures += 1
                    if self._failures >= 5:
                        self._retry_at = time.monotonic() + 60
                        self._failures = 0
                    raise ValueError("Incorrect parent PIN. The limit is unchanged.")
            else:
                if pin != confirm:
                    raise ValueError("PINs must match. Enter the same PIN twice.")
                previous = 100
                salt = secrets.token_bytes(16)
                digest = _digest(pin, salt)
            self._failures = 0
            self.playback.set_volume_limit(maximum)
            try:
                self.database.save_volume_limit(device_id, maximum, salt, digest)
            except Exception:
                self.playback.set_volume_limit(previous)
                raise
