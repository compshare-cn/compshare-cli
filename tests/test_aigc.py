import io
import json
from urllib import error as urlerror

import pytest
from typer.testing import CliRunner

from compshare_cli import cli
from compshare_cli.commands import aigc

runner = CliRunner()


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def _document(output: str) -> dict:
    payload = json.loads(output)
    assert payload["schema_version"] == "1"
    return payload


@pytest.fixture(autouse=True)
def api_key(monkeypatch) -> None:
    monkeypatch.setenv("COMPSHARE_MINIMAX_API_KEY", "sk-ml-test")


@pytest.mark.parametrize(
    ("args", "path", "payload"),
    [
        (
            ["audio", "pricing"],
            "/audio/v1/pricing",
            {"items": []},
        ),
        (
            ["packages"],
            "/minimax/v2/query/point_packages",
            {"items": [], "total": 0},
        ),
        (
            ["points"],
            "/minimax/v2/query/point_usage_summary",
            {"total_points": 100, "reserved_points": 10, "available_points": 90},
        ),
    ],
)
def test_read_commands_use_documented_endpoints(monkeypatch, args, path, payload) -> None:
    captured = {}

    def fake_urlopen(req, timeout):
        assert req.get_header("Authorization") == "Bearer sk-ml-test"
        assert timeout == 60.0
        captured.update(url=req.full_url, method=req.get_method())
        return FakeResponse(payload)

    monkeypatch.setattr(aigc.request, "urlopen", fake_urlopen)
    result = runner.invoke(cli.app, ["--json", "aigc", *args])

    assert result.exit_code == 0, result.output
    assert captured == {"url": f"https://cp.compshare.cn{path}", "method": "GET"}
    assert _document(result.stdout)["data"] == payload


def test_missing_api_key_is_a_structured_configuration_error(monkeypatch) -> None:
    monkeypatch.delenv("COMPSHARE_MINIMAX_API_KEY")
    result = runner.invoke(cli.app, ["--json", "aigc", "points"])

    assert result.exit_code == 2
    payload = _document(result.stdout)
    assert payload["error"]["code"] == "configuration_error"
    assert "COMPSHARE_MINIMAX_API_KEY" in payload["error"]["message"]


def test_http_error_preserves_api_details_without_exposing_key(monkeypatch) -> None:
    body = json.dumps(
        {
            "type": "error",
            "error": {"type": "bad_request_error", "message": "invalid request"},
            "request_id": "request-1",
        }
    ).encode()

    def fail(req, timeout):
        raise urlerror.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(aigc.request, "urlopen", fail)
    result = runner.invoke(cli.app, ["--json", "aigc", "points"])

    assert result.exit_code == 1
    assert "sk-ml-test" not in result.stdout
    error = _document(result.stdout)["error"]
    assert error["code"] == "api_error"
    assert error["message"] == "invalid request"
    assert error["details"]["http_status"] == 400


def test_http_error_accepts_the_production_string_error_shape(monkeypatch) -> None:
    body = json.dumps({"error": "invalid api key"}).encode()

    def fail(req, timeout):
        raise urlerror.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(body))

    monkeypatch.setattr(aigc.request, "urlopen", fail)
    result = runner.invoke(cli.app, ["--json", "aigc", "points"])

    assert result.exit_code == 1
    assert _document(result.stdout)["error"]["message"] == "invalid api key"
