from __future__ import annotations

import json
import socket
import threading
from pathlib import Path
from unittest.mock import Mock, call
from uuid import uuid4

import pytest

from familybox.playback.mpv import MpvClient, MpvCommandError, MpvUnavailableError


def test_resume_waits_for_the_requested_chapter_before_seeking(monkeypatch):
    client = MpvClient()
    command = Mock()
    monkeypatch.setattr(client, "command", command)
    # The old chapter is still closing, then the new one has no position yet.
    properties = Mock(side_effect=[0, 1, MpvCommandError("property unavailable"), 1, 0.0])
    monkeypatch.setattr(client, "get_property", properties)
    client.load_playlist(["a.m4a", "b.m4a"], start_index=1, position_seconds=12.5)
    assert command.call_args_list == [
        call("stop"),
        call("playlist-clear"),
        call("loadfile", "a.m4a", "append"),
        call("loadfile", "b.m4a", "append"),
        call("set_property", "pause", True),
        call("playlist-play-index", 1),
        call("seek", 12.5, "absolute+exact"),
    ]
    assert properties.call_args_list == [
        call("playlist-playing-pos"),
        call("playlist-playing-pos"),
        call("time-pos"),
        call("playlist-playing-pos"),
        call("time-pos"),
    ]


def test_resume_timeout_never_seeks_the_wrong_file(monkeypatch):
    client = MpvClient(command_timeout_seconds=0.005)
    command = Mock()
    monkeypatch.setattr(client, "command", command)
    monkeypatch.setattr(client, "get_property", lambda name: -1)
    with pytest.raises(MpvCommandError, match="did not load"):
        client.load_playlist(["a.m4a"], position_seconds=10)
    assert call("seek", 10, "absolute+exact") not in command.call_args_list


def test_seek_during_chapter_change_waits_for_selected_track(monkeypatch):
    client = MpvClient()
    command = Mock()
    # The requested chapter is 1 while chapter 0 closes. Chapter 1 then
    # opens but has no playback time until its first frame is ready.
    properties = Mock(side_effect=[1, 0, 1, None, 1, 0.0])
    monkeypatch.setattr(client, "command", command)
    monkeypatch.setattr(client, "get_property", properties)
    client.next()
    client.seek(2)
    assert properties.call_args_list == [
        call("playlist-pos"),
        call("playlist-playing-pos"),
        call("playlist-playing-pos"),
        call("time-pos"),
        call("playlist-playing-pos"),
        call("time-pos"),
    ]
    assert command.call_args_list == [
        call("playlist-next", "weak"),
        call("seek", 2.0, "absolute+exact"),
    ]


@pytest.mark.parametrize("index", [None, -1])
def test_seek_with_no_selection_stops_immediately(monkeypatch, index):
    client = MpvClient()
    command = Mock(return_value=index)
    monkeypatch.setattr(client, "command", command)
    with pytest.raises(MpvCommandError, match="no selected track"):
        client.seek(5)
    command.assert_called_once_with("get_property", "playlist-pos")


@pytest.fixture
def socket_path():
    path = Path("/tmp") / f"familybox-test-{uuid4().hex}.sock"
    yield path
    path.unlink(missing_ok=True)


def test_reuses_one_ipc_connection_for_multiple_commands(socket_path):
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen(1)
    received = []

    def serve():
        connection, _ = server.accept()
        with connection, connection.makefile("rwb") as stream:
            for data in (False, 73):
                request = json.loads(stream.readline())
                received.append(request)
                stream.write(
                    json.dumps(
                        {
                            "request_id": request["request_id"],
                            "error": "success",
                            "data": data,
                        }
                    ).encode()
                    + b"\n"
                )
                stream.flush()

    thread = threading.Thread(target=serve)
    thread.start()
    client = MpvClient(socket_path=socket_path, manage_process=False)

    assert client.get_property("pause") is False
    assert client.get_property("volume") == 73
    client.close()
    thread.join(timeout=2)
    server.close()

    assert [request["command"] for request in received] == [
        ["get_property", "pause"],
        ["get_property", "volume"],
    ]
    assert thread.is_alive() is False


@pytest.mark.parametrize("name", ["time-pos", "duration", "eof-reached", "missing"])
def test_only_per_file_status_can_be_absent_between_tracks(socket_path, name):
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen(1)

    def serve():
        connection, _ = server.accept()
        with connection, connection.makefile("rwb") as stream:
            request = json.loads(stream.readline())
            stream.write(
                json.dumps(
                    {
                        "request_id": request["request_id"],
                        "error": "property unavailable",
                    }
                ).encode()
                + b"\n"
            )
            stream.flush()

    thread = threading.Thread(target=serve)
    thread.start()
    client = MpvClient(socket_path=socket_path, manage_process=False)

    if name == "missing":
        with pytest.raises(MpvCommandError, match="property unavailable"):
            client.get_property(name)
    else:
        assert client.get_property(name) is None

    client.close()
    thread.join(timeout=2)
    server.close()


def test_removes_verified_stale_socket_before_starting(socket_path):
    stale_server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale_server.bind(str(socket_path))
    stale_server.close()
    client = MpvClient(
        socket_path=socket_path,
        executable="/definitely/missing/mpv",
    )

    with pytest.raises(MpvUnavailableError, match="unable to start"):
        client.start()

    assert socket_path.exists() is False


def test_refuses_to_replace_an_active_ipc_socket(socket_path):
    active_server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    active_server.bind(str(socket_path))
    active_server.listen(1)
    client = MpvClient(socket_path=socket_path)

    with pytest.raises(MpvUnavailableError, match="already active"):
        client.start()

    assert socket_path.exists() is True
    active_server.close()
