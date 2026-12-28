"""A local library can move between players without transferring their state."""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient

from familybox.config import Settings
from familybox.content.archive import BackupError, export_library, restore_library
from familybox.content.local import LocalContentProvider
from familybox.domain.models import ContentType, PlaybackState
from familybox.main import create_app
from familybox.persistence.database import Database


@pytest.fixture
def library(tmp_path: Path) -> bytes:
    root = tmp_path / "source"
    root.mkdir()
    first, second, cover = root / "First.m4a", root / "Last.m4b", root / "Art.png"
    first.write_bytes(b"first chapter")
    second.write_bytes(b"other chapter")
    cover.write_bytes(b"cover")
    with Database(root / "source.db") as db:
        local = LocalContentProvider(root / "media", db)
        book = local.import_content(
            [second, first], title="Clouds & stars", artwork=cover, metadata={"author": "Parent"}
        )
        db.assign_tag("AABB", book.id, "Cloud card")
        another = local.import_content(first, title="Train", content_type=ContentType.AUDIO)
        db.assign_tag("0022", another.id, "Train card")
        with export_library(db, local.media_root, root) as output:
            return output.read()


def _import(client: TestClient, data: bytes, *, cards: bool = False) -> str:
    response = client.post(
        "/library/restore",
        files={"backup": ("FamilyBox.zip", data, "application/zip")},
        data={"include_cards": "on"} if cards else {},
    )
    assert response.status_code == 200
    return response.text


def test_move_stories_and_keep_destination_state(settings: Settings, library: bytes) -> None:
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        db = runtime.database
        assert "No local stories" in client.get("/library/backup").text
        runtime.parent_controls.save(28, "8106", "8106")
        assert "Added 2 stories and 0 card assignments" in _import(client, library)
        book, train = db.list_content()
        assert book.title == "Clouds & stars"
        assert book.metadata == {"author": "Parent"}
        assert train.content_type == ContentType.AUDIO
        assert (settings.media_dir / book.artwork_path).read_bytes() == b"cover"
        assert (settings.media_dir / book.id / "metadata.json").is_file()
        tracks = runtime.local_content.resolve(book).tracks
        assert [t.title for t in tracks] == ["Last", "First"]
        assert [Path(t.source).read_bytes() for t in tracks] == [b"other chapter", b"first chapter"]
        assert db.list_tags() == []
        assert db.get_last_card(settings.device_id) is None
        assert db.get_playback_state(settings.device_id, book.id) is None
        assert runtime.playback.status().volume_limit == 28
        runtime.local_content.update_content(book.id, title="Destination name")
        db.assign_tag("0022", book.id, "Keep me")
        saved = PlaybackState(device_id=settings.device_id, content_id=book.id, position_seconds=8)
        db.save_playback_state(saved)
        text = _import(client, library, cards=True)
        assert "0 stories and 1 card assignment" in text and "Skipped 2 existing stories" in text
        assert db.get_content(book.id).title == "Destination name"
        assert db.get_tag("0022").content_id == book.id
        assert db.get_tag("0022").name == "Keep me"
        assert db.get_tag("AABB").content_id == book.id
        assert db.get_playback_state(settings.device_id, book.id) == saved
        assert runtime.playback.status().content_id is None
        assert "0 stories and 0 card assignments" in _import(client, library, cards=True)
        assert len(db.list_content()) == len(db.list_tags()) == 2

        response = client.get("/library/backup", params={"content_id": book.id})
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["cache-control"] == "no-store"
        assert int(response.headers["content-length"]) == len(response.content)
        with ZipFile(io.BytesIO(response.content)) as archive:
            assert archive.testzip() is None
            assert len(archive.infolist()) == 4
            manifest = archive.read("familybox.json")
            stories = json.loads(manifest)["stories"]
            assert [item["title"] for item in stories] == ["Destination name"]
            assert len(stories[0]["cards"]) == 2
            assert train.id.encode() not in manifest
            for excluded in [
                b"/Users/",
                b"provider_reference",
                b"position_seconds",
                b"pin_hash",
                b"volume_limit",
                settings.device_id.encode(),
            ]:
                assert excluded not in manifest
        assert not list(settings.cache_dir.iterdir())
    with TestClient(create_app(settings)) as client:
        assert client.app.state.runtime.database.get_tag("AABB").content_id == book.id
        assert client.get("/api/status").json()["playback"]["volume_limit"] == 28


def test_export_missing_media_is_not_a_partial_download(settings: Settings, library: bytes) -> None:
    with TestClient(create_app(settings)) as client:
        _import(client, library)
        track = next(settings.media_dir.glob("*/001.m4a"))
        track.unlink()
        assert "file is missing" in client.get("/library/backup").text
        track.symlink_to(settings.database_path)
        assert "file is missing" in client.get("/library/backup").text


def _modified(data: bytes, case: str) -> bytes:
    if case == "bad-zip":
        return b"not a backup"
    if case == "corrupt-last":
        marker = data.rindex(b"first chapter")
        return data[:marker] + b"?" + data[marker + 1 :]
    with ZipFile(io.BytesIO(data)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files.pop("familybox.json"))
    story = manifest["stories"][-1]
    if case == "escape":
        files["../../unexpected"] = b"must never escape"
    elif case == "missing-chapter":
        files.popitem()
    elif case == "version":
        manifest["format"] = "future"
    elif case == "id":
        story["id"] = "../somewhere"
    elif case == "extension":
        story["chapters"][0]["extension"] = "/../../unsafe"
    elif case == "duplicate":
        manifest["stories"].append(story)
    elif case == "bad-card":
        story["cards"][0]["uid"] = "ABC"
    elif case == "missing-manifest":
        manifest = None
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED if case == "compressed" else 0) as archive:
        if manifest is not None:
            archive.writestr("familybox.json", json.dumps(manifest))
        for name, blob in files.items():
            archive.writestr(name, blob)
    return output.getvalue()


@pytest.mark.parametrize(
    "problem",
    [
        "bad-zip",
        "escape",
        "missing-chapter",
        "missing-manifest",
        "corrupt-last",
        "version",
        "extension",
        "id",
        "duplicate",
        "bad-card",
        "compressed",
    ],
)
def test_invalid_backup_adds_nothing(settings: Settings, library: bytes, problem: str) -> None:
    with TestClient(create_app(settings)) as client:
        result = _import(client, _modified(library, problem), cards=True)
        assert "intact FamilyBox ZIP" in result
        assert not client.app.state.runtime.database.list_content()
        assert not client.app.state.runtime.database.list_tags()
        assert not list(settings.media_dir.iterdir())
        assert not (settings.root_dir / "unexpected").exists()


def test_occupied_folder_and_database_failure_roll_back(settings: Settings, library: bytes) -> None:
    with TestClient(create_app(settings)) as client:
        db = client.app.state.runtime.database
        with ZipFile(io.BytesIO(library)) as archive:
            last = json.loads(archive.read("familybox.json"))["stories"][-1]
        target = settings.media_dir / last["id"]
        target.mkdir()
        existing = target / "only-copy"
        existing.write_bytes(b"untouched")
        assert "already exists" in _import(client, library)
        assert not db.list_content()
        assert list(settings.media_dir.iterdir()) == [target]
        assert existing.read_bytes() == b"untouched"
        target.rename(settings.root_dir / "original")
        db.connection.execute("""
            CREATE TRIGGER fail_on_second BEFORE INSERT ON content
            WHEN new.title = 'Train' BEGIN SELECT RAISE(ABORT, 'storage failed'); END
        """)
        with pytest.raises(sqlite3.IntegrityError):
            restore_library(db, settings.media_dir, io.BytesIO(library), include_cards=True)
        assert not db.list_content()
        assert not db.list_tags()
        assert not list(settings.media_dir.iterdir())


def test_short_on_space(
    settings: Settings, library: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    usage = shutil.disk_usage(settings.media_dir)._replace(free=0)
    with Database(settings.database_path) as db:
        monkeypatch.setattr(shutil, "disk_usage", lambda _: usage)
        with pytest.raises(BackupError, match="free space"):
            restore_library(db, settings.media_dir, io.BytesIO(library))
        assert not db.list_content()
        assert not list(settings.media_dir.iterdir())


def test_foreign_sites_cannot_set_pin_or_import(settings: Settings, library: bytes) -> None:
    with TestClient(create_app(settings)) as client:
        headers = {"origin": "https://elsewhere.example"}
        assert (
            client.post(
                "/device/volume-limit",
                headers=headers,
                data={"maximum": 80, "pin": "9080", "confirm": "9080"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/library/restore", headers=headers, files={"backup": ("test.zip", library)}
            ).status_code
            == 403
        )
        assert not client.app.state.runtime.database.list_content()
        assert not client.app.state.runtime.parent_controls.configured
