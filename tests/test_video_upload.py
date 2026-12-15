import json
from http.client import InvalidURL
from io import BytesIO
from urllib.error import URLError

import pytest
from typer.testing import CliRunner

from compshare_cli import cli
from compshare_cli.commands import minimax

runner = CliRunner()
UPLOAD_URL = "https://uploads.example.test/path?signature=private-upload-signature"
OBJECT_KEY = "aigc/uploads/clip"


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("COMPSHARE_MINIMAX_API_KEY", "sk-ml-test")


@pytest.mark.parametrize(
    ("filename", "options", "kind", "content_type", "extra"),
    [
        (
            "first.HEIC",
            ["--width", "1024", "--height", "576"],
            "image",
            "image/heic",
            {"width": 1024, "height": 576},
        ),
        (
            "clip.mp4",
            [
                "--kind",
                "video",
                "--width",
                "1920",
                "--height",
                "1080",
                "--duration-seconds",
                "5.125",
            ],
            "video",
            "video/mp4",
            {"width": 1920, "height": 1080, "duration": 5, "duration_seconds": 5.125},
        ),
        (
            "voice.wav",
            ["--kind", "audio", "--duration", "1", "--duration-seconds", "0.75"],
            "audio",
            "audio/wav",
            {"duration": 1, "duration_seconds": 0.75},
        ),
    ],
)
def test_video_upload_signs_uploads_and_registers(
    monkeypatch, tmp_path, filename, options, kind, content_type, extra
):
    calls = []
    file = tmp_path / filename
    content = b"sample bytes"
    file.write_bytes(content)
    registered_key = "aigc/assets/registered"
    responses = iter(
        (
            {"object_key": OBJECT_KEY, "upload_url": UPLOAD_URL},
            {},
            {"object_key": registered_key, "asset": {"URL": UPLOAD_URL}},
        )
    )

    def fake_urlopen(req, timeout):
        calls.append((req.method, req.full_url, dict(req.header_items()), req.data))
        return BytesIO(json.dumps(next(responses)).encode())

    monkeypatch.setattr(minimax.request, "urlopen", fake_urlopen)
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "aigc",
            "video",
            "upload",
            str(file),
            *options,
            "--folder-id",
            "folder-1",
            "--yes",
        ],
    )

    assert result.exit_code == 0, result.output
    assert [(method, url) for method, url, _, _ in calls] == [
        ("POST", "https://cp.compshare.cn/video/v1/upload_urls"),
        ("PUT", UPLOAD_URL),
        ("POST", "https://cp.compshare.cn/video/v1/assets"),
    ]
    metadata = {
        "file_name": filename,
        "file_size": len(content),
        "file_kind": kind,
        "content_type": content_type,
        "folder_id": "folder-1",
    }
    assert json.loads(calls[0][3]) == metadata
    assert calls[1][2] == {"Content-type": content_type}
    assert calls[1][3] == content
    assert json.loads(calls[2][3]) == {**metadata, "object_key": OBJECT_KEY, **extra}
    assert calls[0][2]["Authorization"] == calls[2][2]["Authorization"] == "Bearer sk-ml-test"
    assert json.loads(result.stdout)["data"] == {
        "object_key": registered_key,
        "asset": {"URL": "***"},
    }
    assert "private-upload-signature" not in result.stdout


@pytest.mark.parametrize(
    ("filename", "options"),
    [
        ("file.bin", ["--kind", "image", "--width", "1024", "--height", "576", "--yes"]),
        ("file.png", ["--kind", "video", "--width", "1024", "--height", "576", "--yes"]),
        ("file.png", ["--width", "1024", "--yes"]),
        ("file.mp4", ["--width", "1920", "--height", "256", "--duration", "5", "--yes"]),
        ("file.wav", ["--duration", "6", "--duration-seconds", "5.125", "--yes"]),
        ("file.wav", ["--duration-seconds", "NaN", "--yes"]),
        ("file.wav", ["--duration", "5"]),
    ],
)
def test_video_upload_rejects_invalid_metadata_or_missing_confirmation(
    monkeypatch, tmp_path, filename, options
):
    calls = []
    file = tmp_path / filename
    file.write_bytes(b"sample bytes")
    monkeypatch.setattr(minimax.request, "urlopen", lambda *args, **kwargs: calls.append(args))

    result = runner.invoke(cli.app, ["--json", "aigc", "video", "upload", str(file), *options])

    assert result.exit_code != 0
    assert calls == []


@pytest.mark.parametrize("exception", [URLError, InvalidURL])
def test_video_upload_hides_signed_url_on_transport_error(monkeypatch, tmp_path, exception):
    calls = []
    file = tmp_path / "clip.wav"
    file.write_bytes(b"sample bytes")

    def fake_urlopen(req, timeout):
        calls.append(req.method)
        if req.method == "PUT":
            raise exception(f"failed to send to {UPLOAD_URL}")
        signed = {"object_key": OBJECT_KEY, "upload_url": UPLOAD_URL}
        return BytesIO(json.dumps(signed).encode())

    monkeypatch.setattr(minimax.request, "urlopen", fake_urlopen)
    result = runner.invoke(
        cli.app, ["--json", "aigc", "video", "upload", str(file), "--duration", "1", "--yes"]
    )

    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout)["error"]["code"] == "upload_error"
    assert calls == ["POST", "PUT"]
    assert "private-upload-signature" not in result.stdout
