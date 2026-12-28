"""Portable, additive backups of local stories, independent of player state."""

from __future__ import annotations

import shutil
import stat
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Annotated, Literal
from uuid import UUID
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from familybox.content.local import (
    SUPPORTED_ARTWORK_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    write_manifest,
)
from familybox.domain.models import Content, ContentTrack, ContentType, Tag
from familybox.persistence.database import Database

_MANIFEST = "familybox.json"
_MAX_MANIFEST = 4 * 1024 * 1024
_CHUNK = 1024 * 1024
_Title = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"\S")]


class BackupError(ValueError):
    """A safe, actionable message for the person transferring stories."""


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class _Chapter(_Record):
    title: _Title
    extension: str
    duration_seconds: float | None = Field(ge=0)
    metadata: dict[str, JsonValue]


class _Card(_Record):
    uid: str = Field(min_length=2, max_length=64, pattern="^[0-9A-F]+$")
    name: str | None = Field(max_length=100)


class _Story(_Record):
    id: UUID
    title: _Title
    content_type: ContentType
    metadata: dict[str, JsonValue]
    cover: str | None
    chapters: list[_Chapter] = Field(min_length=1)
    cards: list[_Card]

    def records(self) -> tuple[Content, list[ContentTrack]]:
        # Both archive member names and local paths are generated here. A ZIP
        # never gets to supply a filesystem path, even through the manifest.
        key = str(self.id)
        if self.cover is not None and self.cover not in SUPPORTED_ARTWORK_EXTENSIONS:
            raise ValueError("Unknown cover format")
        content = Content(
            id=key,
            title=self.title,
            content_type=self.content_type,
            provider="local",
            provider_reference=key,
            local_path=key,
            metadata=self.metadata,
            artwork_path=f"{key}/cover{self.cover}" if self.cover else None,
        )
        tracks = []
        for index, chapter in enumerate(self.chapters):
            if chapter.extension not in SUPPORTED_AUDIO_EXTENSIONS:
                raise ValueError("Unknown chapter format")
            tracks.append(
                ContentTrack(
                    content_id=key,
                    track_index=index,
                    title=chapter.title,
                    local_path=f"{key}/{index + 1:03d}{chapter.extension}",
                    duration_seconds=chapter.duration_seconds,
                    metadata=chapter.metadata,
                )
            )
        return content, tracks


class _Library(_Record):
    format: Literal["familybox-library-v1"]
    stories: list[_Story] = Field(min_length=1)


@dataclass(frozen=True)
class ImportResult:
    added: int
    skipped: int
    cards: int


def _paths(content: Content, tracks: list[ContentTrack]) -> Iterator[str]:
    if content.artwork_path:
        yield content.artwork_path
    for track in tracks:
        if not track.local_path:
            raise ValueError("Missing local track")
        yield track.local_path


def _check_space(directory: Path, size: int) -> None:
    if shutil.disk_usage(directory).free < size + 16 * _CHUNK:
        raise BackupError("Not enough free space. Try transferring one story at a time.")


def export_library(
    database: Database, media: Path, cache: Path, *, content_id: str | None = None
) -> IO[bytes]:
    """Return a seekable, self-deleting temporary file for an HTTP download."""
    stories: list[_Story] = []
    files: dict[str, Path] = {}
    cards: dict[str, list[_Card]] = {}
    for tag in database.list_tags():
        cards.setdefault(tag.content_id, []).append(_Card(uid=tag.uid, name=tag.name))
    for item in database.list_content():
        if item.provider != "local" or (content_id is not None and content_id != item.id):
            continue
        tracks = database.list_content_tracks(item.id)
        story = _Story(
            id=UUID(item.id),
            title=item.title,
            content_type=item.content_type,
            metadata=item.metadata,
            cards=cards.get(item.id, []),
            cover=Path(item.artwork_path).suffix if item.artwork_path else None,
            chapters=[
                _Chapter(
                    title=track.title,
                    extension=Path(track.local_path or "").suffix,
                    duration_seconds=track.duration_seconds,
                    metadata=track.metadata,
                )
                for track in tracks
            ],
        )
        stories.append(story)
        names = _paths(*story.records())
        for name, stored in zip(names, _paths(item, tracks), strict=True):
            source = media / stored
            if (
                source.is_symlink()
                or not source.is_file()
                or source.resolve().parent != media.resolve() / str(story.id)
            ):
                raise BackupError("A story file is missing or unavailable. Check the library.")
            files[name] = source
    if not stories:
        raise BackupError("No local stories are available to back up.")
    manifest = _Library(format="familybox-library-v1", stories=stories).model_dump_json().encode()
    if len(manifest) > _MAX_MANIFEST:
        raise BackupError("This library is too large. Download individual stories instead.")
    _check_space(cache, sum(p.stat().st_size for p in files.values()) + len(manifest))
    # Ownership transfers to the streaming HTTP response on success.
    output = tempfile.TemporaryFile(dir=cache)  # noqa: SIM115
    try:
        with ZipFile(output, "w", compression=ZIP_STORED) as archive:
            archive.writestr(_MANIFEST, manifest)
            for name, source in files.items():
                archive.write(source, name)
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def _read_library(archive: ZipFile) -> _Library:
    members = archive.infolist()
    if len(members) != len(set(archive.namelist())):
        raise ValueError("Repeated member")
    for info in members:
        if (
            info.compress_type != ZIP_STORED
            or info.file_size != info.compress_size
            or info.flag_bits & 1
            or info.orig_filename != info.filename
            or stat.S_ISLNK(info.external_attr >> 16)
        ):
            raise ValueError("Unsupported ZIP entry")
    if archive.getinfo(_MANIFEST).file_size > _MAX_MANIFEST:
        raise ValueError("Oversized manifest")
    return _Library.model_validate_json(archive.read(_MANIFEST))


def restore_library(
    database: Database, media: Path, source: IO[bytes], *, include_cards: bool = False
) -> ImportResult:
    """Validate and stage every new story before changing the live library."""
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=media) as temporary:
        staging = Path(temporary)
        stories: list[tuple[Content, list[ContentTrack]]] = []
        tags: list[Tag] = []
        seen: set[str] = set()
        expected = {_MANIFEST}
        try:
            with ZipFile(source) as archive:
                library = _read_library(archive)
                for story in library.stories:
                    content, tracks = story.records()
                    if content.id in seen:
                        raise ValueError("Duplicate story")
                    seen.add(content.id)
                    expected.update(_paths(content, tracks))
                    tags.extend(
                        Tag(uid=card.uid, name=card.name, content_id=content.id)
                        for card in story.cards
                    )
                    if database.get_content(content.id) is None:
                        stories.append((content, tracks))
                if expected != set(archive.namelist()) or len({t.uid for t in tags}) != len(tags):
                    raise ValueError("Invalid files or cards")
                _check_space(
                    media,
                    sum(
                        archive.getinfo(name).file_size
                        for item, tracks in stories
                        for name in _paths(item, tracks)
                    ),
                )
                for item, tracks in stories:
                    (staging / item.id).mkdir()
                    for name in _paths(item, tracks):
                        with archive.open(name) as data, (staging / name).open("xb") as dest:
                            shutil.copyfileobj(data, dest, length=_CHUNK)
                        if (staging / name).stat().st_size != archive.getinfo(name).file_size:
                            raise ValueError("Truncated media")
                    write_manifest(staging / item.id / "metadata.json", item, tracks)
        except BackupError:
            raise
        except (BadZipFile, KeyError, ValueError, EOFError, RuntimeError, OverflowError) as exc:
            raise BackupError("Choose an intact FamilyBox ZIP. No stories were changed.") from exc

        moved: list[Path] = []
        try:
            for item, _ in stories:
                destination = media / item.id
                if destination.exists() or destination.is_symlink():
                    raise BackupError("A story folder already exists. No stories were changed.")
                (staging / item.id).rename(destination)
                moved.append(destination)
            added_cards = database.add_library(stories, tags if include_cards else ())
        except BaseException:
            for destination in moved:
                destination.rename(staging / destination.name)
            raise
        return ImportResult(len(stories), len(seen) - len(stories), added_cards)
