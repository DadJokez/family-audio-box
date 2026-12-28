from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient

import familybox.runtime as runtime_module
from familybox.config import Settings
from familybox.hardware.fake import FakeButtonController, FakeVolumeController
from familybox.hardware.interfaces import ButtonAction
from familybox.hardware.unavailable import (
    UnavailableAudioOutput,
    UnavailableButtonController,
    UnavailableNfcReader,
    UnavailablePowerMonitor,
    UnavailableVolumeController,
)
from familybox.main import create_app
from familybox.runtime import FamilyBoxRuntime


def _wait_for(predicate: Callable[[], bool], timeout: float = 1.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not reached before timeout")


def _import_story(client: TestClient, title: str = "The Railway Children") -> str:
    response = client.post(
        "/library/import",
        data={"title": title},
        files=[
            ("audio_files", ("01-arrival.mp3", b"chapter one", "audio/mpeg")),
            ("audio_files", ("02-journey.m4b", b"chapter two", "audio/mp4")),
        ],
        follow_redirects=False,
    )
    assert response.status_code == 303
    return response.headers["location"].split("/", maxsplit=3)[2].split("?", maxsplit=1)[0]


def test_pages_health_and_local_import(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/healthz").json()["status"] == "ok"
        for path, marker in (
            ("/now-playing", "The story on this box"),
            ("/library", "Stories stored on this box"),
            ("/tags", "What each object plays"),
            ("/device", "Test player"),
        ):
            response = client.get(path)
            assert response.status_code == 200
            assert marker in response.text

        assert "Development computer (simulated hardware)" in client.get("/device").text

        content_id = _import_story(client)
        detail = client.get(f"/library/{content_id}")
        assert detail.status_code == 200
        assert "The Railway Children" in detail.text
        assert "01-arrival" in detail.text
        assert "02-journey" in detail.text
        assert (settings.media_dir / content_id / "001.mp3").is_file()
        assert (settings.media_dir / content_id / "002.m4b").is_file()


def test_web_upload_uses_numeric_filename_order(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        detail = client.post(
            "/library/import",
            data={"title": "Numbered chapters"},
            files=[
                ("audio_files", ("10 End.mp3", b"end", "audio/mpeg")),
                ("audio_files", ("2 Start.m4b", b"start", "audio/mp4")),
            ],
        )
        assert detail.status_code == 200
        assert detail.text.index("2 Start") < detail.text.index("10 End")


def test_live_uid_clears_on_removal_and_returns_on_rescan(settings: Settings) -> None:
    uid = "04A1B2C3"
    with TestClient(create_app(settings)) as client:

        def nfc_status() -> dict[str, str | None]:
            return client.get("/api/status").json()["nfc"]

        client.post("/api/dev/nfc", data={"uid": uid})
        _wait_for(lambda: nfc_status()["uid"] == uid)
        client.post("/api/dev/nfc/remove")
        _wait_for(lambda: nfc_status()["uid"] is None)
        assert nfc_status()["last_unknown_uid"] == uid
        client.post("/api/dev/nfc", data={"uid": uid})
        _wait_for(lambda: nfc_status()["uid"] == uid)


def test_unknown_tag_assignment_starts_and_removal_pauses(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        content_id = _import_story(client, "A Child's Garden of Verses")
        runtime: FamilyBoxRuntime = client.app.state.runtime

        placed = client.post("/api/dev/nfc", data={"uid": "04:A1:B2:C3:D4:E5:80"})
        assert placed.status_code == 200
        assert placed.json()["uid"] == "04A1B2C3D4E580"
        _wait_for(lambda: runtime.database.get_last_unknown_tag() is not None)

        tags_page = client.get("/tags")
        assert "04A1B2C3D4E580" in tags_page.text
        assigned = client.post(
            "/tags/assign",
            data={
                "uid": "04A1B2C3D4E580",
                "content_id": content_id,
                "name": "Wooden fox",
            },
            follow_redirects=False,
        )
        assert assigned.status_code == 303
        _wait_for(lambda: runtime.playback.current_content_id == content_id)
        assert runtime.playback.status().paused is False

        response = client.post("/api/volume", data={"volume": "37"})
        assert response.status_code == 200
        assert response.json()["playback"]["volume"] == 37

        client.post("/api/dev/nfc/remove")
        _wait_for(lambda: runtime.playback.status().paused)
        state = runtime.database.get_playback_state(settings.device_id, content_id)
        assert state is not None


def test_complete_simulated_player_flow_survives_restart(settings: Settings) -> None:
    uid = "04A1B2C3D4E580"
    app = create_app(settings)
    with TestClient(app) as client:
        content_id = _import_story(client, "Restartable Story")
        runtime: FamilyBoxRuntime = client.app.state.runtime
        assert isinstance(runtime.buttons, FakeButtonController)
        assert isinstance(runtime.volume, FakeVolumeController)

        client.post("/api/dev/nfc", data={"uid": uid})
        _wait_for(lambda: runtime.database.get_last_unknown_tag() is not None)
        assigned = client.post(
            "/tags/assign",
            data={"uid": uid, "content_id": content_id, "name": "Blue figure"},
            follow_redirects=False,
        )
        assert assigned.status_code == 303
        _wait_for(lambda: runtime.playback.current_content_id == content_id)

        runtime.buttons.press(ButtonAction.NEXT)
        _wait_for(lambda: runtime.playback.status().track_index == 1)
        runtime.volume.rotate(2)
        _wait_for(lambda: runtime.playback.status().volume == 60)
        runtime.volume.press()
        _wait_for(lambda: runtime.playback.status().volume == 0)
        assert not runtime.playback.status().paused
        runtime.volume.press()
        _wait_for(lambda: runtime.playback.status().volume == 60)
        runtime.buttons.press(ButtonAction.PLAY_PAUSE)
        _wait_for(lambda: runtime.playback.status().paused)
        runtime.buttons.press(ButtonAction.PLAY_PAUSE)
        _wait_for(lambda: not runtime.playback.status().paused)

        runtime.playback.seek(12)
        client.post("/api/dev/nfc/remove")
        _wait_for(lambda: runtime.playback.status().paused)
        saved = runtime.database.get_playback_state(settings.device_id, content_id)
        assert saved is not None
        assert saved.track_index == 1
        assert saved.position_seconds >= 12

    restarted_app = create_app(settings)
    with TestClient(restarted_app) as client:
        restarted: FamilyBoxRuntime = client.app.state.runtime
        client.post("/api/dev/nfc", data={"uid": uid})
        _wait_for(lambda: restarted.playback.current_content_id == content_id)
        status = restarted.playback.status()
        assert status.track_index == 1
        assert status.position_seconds >= 12
        assert status.paused is False


def test_only_the_last_played_card_resumes(settings: Settings) -> None:
    moon, train, second_moon = "0401", "0402", "0403"

    def place(uid: str) -> None:
        assert client.post("/api/dev/nfc", data={"uid": uid}).is_success
        _wait_for(lambda: runtime.player.detected_uid == uid and not runtime.playback.status().paused)

    def remove() -> None:
        assert client.post("/api/dev/nfc/remove").is_success
        _wait_for(lambda: runtime.player.detected_uid is None and runtime.playback.status().paused)

    def assert_start(content_id: str) -> None:
        status = runtime.playback.status()
        assert status.content_id == content_id
        assert status.track_index == 0
        assert status.position_seconds < 1

    with TestClient(create_app(settings)) as client:
        runtime: FamilyBoxRuntime = client.app.state.runtime
        a = _import_story(client, "Moon")
        b = _import_story(client, "Train")
        for uid, story in [(moon, a), (train, b), (second_moon, a)]:
            runtime.database.assign_tag(uid, story)
        place(moon)
        runtime.playback.next()
        runtime.playback.seek(12)
        remove()
        place(moon)
        assert runtime.playback.status().track_index == 1
        assert runtime.playback.status().position_seconds >= 12
        place(train)
        assert_start(b)
        runtime.playback.seek(9)
        runtime.playback.pause()
        place(moon)
        assert_start(a)
        runtime.playback.next()
        runtime.playback.seek(7)
        remove()
        place(second_moon)
        assert_start(a)
        runtime.playback.seek(5)
        client.post("/api/dev/nfc", data={"uid": "DEADBEEF"})
        _wait_for(lambda: runtime.player.last_unknown_uid == "DEADBEEF")
        assert runtime.playback.status().paused
        place(second_moon)
        assert runtime.playback.status().position_seconds >= 5
        remove()

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        place(train)
        assert_start(b)
        runtime.playback.seek(8)
        remove()

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        place(train)
        assert runtime.playback.status().position_seconds >= 8


def test_edit_unassign_and_delete_workflows(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        content_id = _import_story(client)

        edited = client.post(
            f"/library/{content_id}/edit",
            data={"title": "Railway Stories"},
            files={"artwork": ("cover.jpg", b"jpeg bytes", "image/jpeg")},
            follow_redirects=False,
        )
        assert edited.status_code == 303
        runtime: Any = client.app.state.runtime
        content = runtime.database.get_content(content_id)
        assert content.title == "Railway Stories"
        assert (settings.media_dir / content_id / "cover.jpg").is_file()
        assert client.get(f"/artwork/{content_id}").content == b"jpeg bytes"

        runtime.database.assign_tag("01020304", content_id, "Card")
        unassigned = client.post("/tags/01020304/delete", follow_redirects=False)
        assert unassigned.status_code == 303
        assert runtime.database.get_tag("01020304") is None

        deleted = client.post(f"/library/{content_id}/delete", follow_redirects=False)
        assert deleted.status_code == 303
        assert runtime.database.get_content(content_id) is None
        assert not (settings.media_dir / content_id).exists()


def test_virtual_cards_follow_library_assignments(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        content_id = _import_story(client, "Test story")
        detail = client.get(f"/library/{content_id}")
        uid = detail.context["virtual_uid"]
        assert "Create virtual card" in detail.text
        client.post("/tags/assign", data={"uid": uid, "content_id": content_id})
        assert "Create virtual card" not in client.get(f"/library/{content_id}").text
        shelf = client.get("/now-playing")
        assert f'data-card="{uid}"' in shelf.text
        assert "Test story" in shelf.text
        client.post("/api/dev/nfc", data={"uid": uid})
        _wait_for(lambda: client.get("/api/status").json()["playback"]["playing"])
        assert 'aria-pressed="true"' in client.get("/now-playing").text
        client.post("/api/dev/nfc/remove")
        _wait_for(lambda: client.get("/api/status").json()["playback"]["paused"])
        client.post(f"/tags/{uid}/delete")
        assert "data-card=" not in client.get("/now-playing").text


def test_card_actions_are_bound_to_the_selected_story(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        runtime: FamilyBoxRuntime = client.app.state.runtime
        a, b = _import_story(client, "Moon"), _import_story(client, "Train")
        runtime.database.assign_tag("0401", a)
        runtime.database.assign_tag("0402", b)
        client.post("/api/dev/nfc", data={"uid": "0402"})
        _wait_for(lambda: runtime.playback.current_content_id == b)
        # An old tab may still show Moon as playing. It must never pause Train.
        pause = {"uid": "0401", "action": "pause"}
        assert client.post("/api/dev/nfc", data=pause).json()["action"] == "play"
        _wait_for(lambda: runtime.playback.current_content_id == a)
        assert client.post("/api/dev/nfc", data=pause).json()["action"] == "pause"
        assert runtime.playback.status().paused
        assert client.post("/api/dev/nfc", data={**pause, "uid": "0101"}).status_code == 409
        assert runtime.nfc_reader.read_uid() == "0401"
        client.post(f"/library/{a}/edit", data={"title": "New Moon"})
        assert client.get("/api/status").json()["playback"]["title"] == "New Moon"
        client.post(f"/library/{b}/delete")
        assert runtime.nfc_reader.read_uid() == "0401"
        client.post(f"/library/{a}/delete")
        _wait_for(lambda: runtime.player.detected_uid is None)
        assert runtime.playback.current_content_id is None


def test_dev_hardware_endpoints_are_hidden_when_disabled(settings: Settings) -> None:
    disabled = replace(settings, dev_endpoints=False)
    app = create_app(disabled)
    with TestClient(app) as client:
        assert client.post("/api/dev/nfc", data={"uid": "01020304"}).status_code == 404
        content_id = _import_story(client)
        client.post("/tags/assign", data={"uid": "01020304", "content_id": content_id})
        assert "data-shelf" not in client.get("/now-playing").text
        assert "Create virtual card" not in client.get(f"/library/{content_id}").text


def test_pi_hardware_failures_leave_diagnostic_ui_available(
    settings: Settings,
    monkeypatch: Any,
) -> None:
    def fail_initialization(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise RuntimeError("bench wiring fault")

    for adapter_name in (
        "Pn532NfcReader",
        "GpioButtonController",
        "GpioVolumeController",
        "RaspberryPiPowerMonitor",
        "Max98357aAudioOutput",
    ):
        monkeypatch.setattr(runtime_module, adapter_name, fail_initialization)

    pi_settings = replace(settings, hardware_mode="raspberry_pi", audio_mode="fake")
    app = create_app(pi_settings)
    with TestClient(app) as client:
        response = client.get("/device")
        assert response.status_code == 200
        assert "Needs attention" in response.text
        assert "bench wiring fault" in response.text

        runtime: FamilyBoxRuntime = client.app.state.runtime
        assert isinstance(runtime.nfc_reader, UnavailableNfcReader)
        assert isinstance(runtime.buttons, UnavailableButtonController)
        assert isinstance(runtime.volume, UnavailableVolumeController)
        assert isinstance(runtime.power_monitor, UnavailablePowerMonitor)
        assert isinstance(runtime.audio_output, UnavailableAudioOutput)


def test_parent_limit_controls_browser_and_encoder_across_restart(settings: Settings) -> None:
    def save(limit: int, pin: str, confirm: str = "") -> str:
        return client.post(
            "/device/volume-limit", data={"maximum": limit, "pin": pin, "confirm": confirm}
        ).text

    def playback() -> dict[str, Any]:
        return client.get("/api/status").json()["playback"]

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        assert playback()["volume_limit"] == 100
        assert "PINs must match" in save(37, "0284", "0283")
        assert "4 to 8 digits" in save(37, "abc", "abc")
        assert playback()["volume_limit"] == 100
        assert "Volume limit saved" in save(37, "0284", "0284")
        assert playback()["volume"] == 37
        assert client.post("/api/volume", data={"volume": 100}).json()["playback"]["volume"] == 37
        assert "Incorrect parent PIN" in save(80, "9999", "9999")
        assert playback()["volume_limit"] == 37
        runtime.volume.rotate(-1)
        _wait_for(lambda: playback()["volume"] == 32)
        runtime.volume.rotate(9)
        # Queue the press behind every detent, including turns at the ceiling.
        runtime.volume.press()
        _wait_for(lambda: playback()["volume"] == 0)
        # A stale browser pressing Mute can never turn the sound back on.
        assert client.post("/api/controls/mute").json()["playback"]["volume"] == 0
        assert client.post("/api/controls/unmute").json()["playback"]["volume"] == 37
        assert client.post("/api/controls/unmute").json()["playback"]["volume"] == 37
        assert client.post("/api/controls/mute").json()["playback"]["volume"] == 0
        assert "Volume limit saved" in save(21, "0284")
        assert client.post("/api/controls/unmute").json()["playback"]["volume"] == 21
        assert "0284" not in client.get("/device").text
        assert "0284" not in client.get("/api/status").text
    with TestClient(create_app(settings)) as client:
        assert playback()["volume_limit"] == playback()["volume"] == 21
        assert "Incorrect parent PIN" in save(98, "1234")
        assert "Volume limit saved" in save(78, "0284")
        assert playback()["volume"] == 21
    with TestClient(create_app(replace(settings, device_id="other"))) as client:
        assert playback()["volume_limit"] == 100


def test_timer_start_modify_cancel_and_invalid_requests(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        url = "/api/sleep-timer"
        assert client.get("/api/status").json()["playback"]["sleep_remaining"] == 0
        state = client.post(url, data={"minutes": 15, "fade": "on"}).json()["playback"]
        assert 898 <= state["sleep_remaining"] <= 900
        assert state["fade_seconds"] == 60
        for minutes in [-1, 181, 1.5, ""]:
            assert client.post(url, data={"minutes": minutes}).status_code == 422
        state = client.post(url, data={"minutes": 30}).json()["playback"]
        assert state["fade_seconds"] == 0
        assert 1798 <= state["sleep_remaining"] <= 1800
        assert client.post(url, data={"minutes": 0}).json()["playback"]["sleep_remaining"] == 0
        assert client.post(url, data={"minutes": 1}).is_success
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/status").json()["playback"]["sleep_remaining"] == 0
