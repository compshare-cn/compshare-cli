import json
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from typer.testing import CliRunner

from compshare_cli import cli
from compshare_cli.commands import aigc
from compshare_cli.errors import UsageError

runner = CliRunner()
SIZE = ["--width", "1920", "--height", "1080", "--duration", "4"]
MAGI = ["--model", "magi-2", *SIZE]
H3 = ["--model", "minimax-h3", "--width", "1344", "--height", "768", "--duration", "5"]
CATALOG = {
    "models": [
        {
            "Id": "magi-2",
            "Status": "available",
            "MaxPromptLength": 10,
            "Modes": [{"Mode": "T2V"}, {"Mode": "FLF2V"}, {"Mode": "Ref2V", "MinMediaItems": 1}],
            "Sizes": [{"Width": 1920, "Height": 1080}],
            "MaxBatchSize": 2,
        }
    ],
    "prompt_optimization_unit_price": "0.5",
}


@pytest.fixture
def api(monkeypatch):
    calls, responses = [], []
    monkeypatch.setenv("COMPSHARE_MINIMAX_API_KEY", "sk-ml-test")

    def urlopen(req, timeout):
        assert req.get_header("Authorization") == "Bearer sk-ml-test"
        assert req.full_url.startswith("https://cp.compshare.cn/")
        calls.append(req)
        return BytesIO(json.dumps(responses.pop(0)).encode())

    monkeypatch.setattr(aigc.request, "urlopen", urlopen)
    return calls, responses


def invoke(*args, code=0, sensitive=False):
    flags = ["--json", "--show-sensitive"] if sensitive else ["--json"]
    result = runner.invoke(cli.app, [*flags, "aigc", *args])
    assert result.exit_code == code, (result.output, result.exception)
    response = json.loads(result.stdout)
    return response["error" if code else "data"]


def test_video_create_callback_is_task_metadata_and_redacted(api, monkeypatch):
    calls, responses = api
    monkeypatch.setenv("COMPSHARE_VIDEO_CALLBACK_TOKEN", "test-secret")
    args = ("video", "create", "test", *MAGI, "--callback-url", "https://example.org/hook")
    preview = invoke(*args, "--dry-run")["request"]
    assert preview["callback_url"] == preview["callback_token"] == "***"
    assert not calls
    responses.extend([CATALOG, {"task_ids": ["video-a"]}])
    invoke(*args, "--yes")
    sent = json.loads(calls[-1].data)
    assert sent["callback_url"] == "https://example.org/hook"
    assert sent["callback_token"] == "test-secret"
    assert "test-secret" not in json.dumps(sent["input"])


@pytest.mark.parametrize(
    ("url", "token"),
    [
        ("http://", "token"),
        ("https://user:pass@example.org/hook", "token"),
        ("https://example.org/hook#fragment", "token"),
        ("https://example.org:xyz/hook", "token"),
        ("http://LOCALHOST./", "token"),
        ("http://127.0.0.1/hook", "token"),
        ("http://[::1]/hook", "token"),
        ("http://192.168.0.5/", "token"),
        ("https://example.org/" + "x" * 1005, "token"),
        ("https://example.org/", "汉" * 171),
        ("https://example.org/", "not\nvalid"),
    ],
)
def test_callback_rejected_before_request(api, url, token):
    calls, _ = api
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "aigc",
            "video",
            "create",
            "cat",
            *MAGI,
            "--callback-url",
            url,
            "--callback-token",
            token,
            "--yes",
        ],
    )
    assert isinstance(result.exception, UsageError)
    assert url not in str(result.exception) and token not in result.output
    assert not calls


def test_scheduled_batch_uses_same_timestamp_for_quote_and_tasks(api, monkeypatch):
    calls, responses = api
    now = 1800000000
    monkeypatch.setattr("compshare_cli.commands.video.time", lambda: now)
    deadline = now + 7 * 86400
    args = ["cat", *MAGI, "--batch-size", "2", "--scheduled-at", str(deadline)]
    responses.extend([CATALOG, {"quote": {"PointCost": 20}}, CATALOG, {"task_ids": ["x", "y"]}])
    invoke("video", "quote", *args)
    invoke(
        "video",
        "create",
        *args,
        "--callback-url",
        "https://example.org/" + "x" * 1004,
        "--callback-token",
        "a" * 512,
        "--yes",
    )
    quoted, created = (json.loads(calls[i].data) for i in (1, 3))
    assert quoted["input"] == created["input"]
    assert created["input"]["ScheduledAt"] == deadline and created["input"]["BatchSize"] == 2
    assert "callback_url" not in quoted and len(created["callback_token"]) == 512
    for stamp in [now - 1, now, deadline + 1]:
        result = runner.invoke(
            cli.app,
            ["--json", "aigc", "video", "quote", "cat", *MAGI, "--scheduled-at", str(stamp)],
        )
        assert isinstance(result.exception, UsageError)
    assert len(calls) == 4


def test_quote_and_create_use_same_input_and_refresh_catalog(api):
    calls, responses = api
    quote = {"model": "magi-2", "quote": {"PointCost": 32, "Items": [{"Quantity": 8}]}}
    responses.extend([CATALOG, quote, CATALOG, {"task_ids": ["job-1", "job-2"]}])
    args = [
        "纸船",
        *MAGI,
        "--batch-size",
        "2",
        "--optimize-prompt",
        "--skill-id",
        "sk-1",
        "--mute-audio",
        "--watermark",
        "--reference-image",
        "ref/a",
        "--reference-image",
        "ref/b",
        "--reference-video",
        "ref/c",
        "--reference-audio",
        "ref/d",
    ]
    assert invoke("video", "quote", *args) == quote
    created = invoke("video", "create", *args, "--idempotency-key", "my-key", "--yes")
    assert created == {"task_ids": ["job-1", "job-2"], "idempotency_key": "my-key"}
    assert [(r.method, urlsplit(r.full_url).path) for r in calls] == [
        ("GET", "/video/v1/models"),
        ("POST", "/video/v1/quotes"),
        ("GET", "/video/v1/models"),
        ("POST", "/video/v1/tasks"),
    ]
    assert calls[1].get_header("Idempotency-key") is None
    assert calls[3].get_header("Idempotency-key") == "my-key"
    assert (
        json.loads(calls[1].data)
        == json.loads(calls[3].data)
        == {
            "model": "magi-2",
            "input": {
                "Mode": "Ref2V",
                "Prompt": "纸船",
                "Width": 1920,
                "Height": 1080,
                "Duration": 4,
                "BatchSize": 2,
                "MuteAudio": True,
                "AIGCWatermark": True,
                "Options": {"PromptOptimization": True, "SkillId": "sk-1"},
                "Media": [
                    {"Role": "reference", "Kind": "image", "ObjectKey": "ref/a"},
                    {"Role": "reference", "Kind": "image", "ObjectKey": "ref/b"},
                    {"Role": "reference", "Kind": "video", "ObjectKey": "ref/c"},
                    {"Role": "reference", "Kind": "audio", "ObjectKey": "ref/d"},
                ],
            },
        }
    )


def test_dry_run_supports_h3_frames_and_independent_lite_model(monkeypatch):
    monkeypatch.delenv("COMPSHARE_MINIMAX_API_KEY", raising=False)
    preview = invoke(
        "video",
        "create",
        *H3,
        "--first-frame",
        "first",
        "--last-frame",
        "last",
        "--super-resolution",
        "2K",
        "--dry-run",
    )
    assert preview["dry_run"] and preview["idempotency_key"]
    video = preview["request"]["input"]
    assert video["Mode"] == "image_to_video"
    assert video["Media"] == [
        {"Role": "first_frame", "Kind": "image", "ObjectKey": "first"},
        {"Role": "last_frame", "Kind": "image", "ObjectKey": "last"},
    ]
    assert video["Options"] == {
        "PromptOptimization": False,
        "UseSuperResolution": True,
        "SuperResolutionTarget": "2k",
    }
    lite = invoke(
        "video",
        "create",
        "纸船",
        "--model",
        "minimax-h3-lite",
        "--width",
        "864",
        "--height",
        "480",
        "--duration",
        "5",
        "--dry-run",
    )
    assert lite["request"]["model"] == "minimax-h3-lite"
    assert lite["request"]["input"]["Mode"] == "T2V"
    assert "Media" not in lite["request"]["input"]


def test_configured_quote_accepts_missing_refs(api):
    calls, responses = api
    responses.extend([CATALOG, {"quote": {"PointCost": 20}}])
    assert invoke("video", "quote", *MAGI, "--mode", "Ref2V")["quote"]["PointCost"] == 20
    video = json.loads(calls[1].data)["input"]
    assert video["Mode"] == "Ref2V"
    assert "Media" not in video


@pytest.mark.parametrize(
    ("options", "mode", "wire_mode"),
    [
        ([], "T2V", "text_to_video"),
        (["--first-frame", "first", "--last-frame", "last"], "FLF2V", "image_to_video"),
        (["--reference-audio", "sound"], "Ref2V", "reference_to_video"),
    ],
)
def test_retired_h3_id_checks_std_catalog_and_preserves_legacy_request(
    api, options, mode, wire_mode
):
    calls, responses = api
    catalog = {
        "models": [
            {
                "Id": "minimax-h3-std",
                "Status": "available",
                "Modes": [{"Mode": mode}],
                "Sizes": [
                    {"Width": 1344, "Height": 768, "Resolution": "768p"},
                    {"Width": 2520, "Height": 1440, "Resolution": "2k"},
                ],
            }
        ]
    }
    responses.extend(
        [catalog, catalog, {"quote": {"PointCost": 100}}, catalog, {"task_ids": ["x"]}]
    )
    assert invoke("video", "models", "--model", "minimax-h3") == catalog
    args = ["纸船", *H3, "--super-resolution", "2K", *options]
    assert invoke("video", "quote", *args)["quote"]["PointCost"] == 100
    assert invoke("video", "create", *args, "--yes")["task_ids"] == ["x"]
    sent = json.loads(calls[-1].data)
    assert sent == json.loads(calls[2].data)
    assert sent["model"] == "minimax-h3" and sent["input"]["Mode"] == wire_mode
    assert sent["input"]["Options"]["SuperResolutionTarget"] == "2k"


@pytest.mark.parametrize(
    "args",
    [
        ["create", *MAGI, "--yes"],
        ["create", "cat", *MAGI, "--mode", "Ref2V", "--yes"],
        ["create", "cat", *MAGI, "--mode", "T2V", "--last-frame", "f", "--yes"],
        ["create", "cat", *MAGI, "--skill-id", "s", "--yes"],
        ["create", "cat", *MAGI, "--idempotency-key", "key\nvalue", "--yes"],
        ["create", "cat", *MAGI, "--super-resolution", "4k", "--yes"],
        ["create", "cat", *MAGI, "--first-frame", "f", "--reference-image", "i", "--yes"],
        ["create", "cat", *MAGI, "--reference-audio", "https://example.com/a", "--yes"],
        ["create", "cat", "--model", "minimax-h3-lite", *SIZE, "--reference-audio", "a", "--yes"],
        ["create", "cat", *MAGI],
        ["cancel", "task-1"],
        ["quote", *H3],
        ["quote", *H3, "--mode", "image_to_video"],
        ["quote", *H3, "--mode", "reference_to_video"],
    ],
)
def test_invalid_requests_and_unconfirmed_writes_do_not_contact_api(api, args):
    calls, _ = api
    result = runner.invoke(cli.app, ["--json", "aigc", "video", *args])
    assert isinstance(result.exception, UsageError)
    assert calls == []


def test_create_checks_live_model_prompt_limit_before_submit(api):
    calls, responses = api
    responses.append(CATALOG)
    result = runner.invoke(
        cli.app, ["--json", "aigc", "video", "create", "猫" * 11, *MAGI, "--yes"]
    )
    assert isinstance(result.exception, UsageError)
    assert "10" in str(result.exception)
    assert [r.method for r in calls] == ["GET"]


@pytest.mark.parametrize(
    "response,code",
    [
        ({"RetCode": 71, "Message": "duplicate"}, "api_error"),
        ({"task_ids": []}, "invalid_response"),
    ],
)
def test_failed_submit_keeps_original_idempotency_key(api, response, code):
    calls, responses = api
    responses.extend([CATALOG, response])
    error = invoke("video", "create", "cat", *MAGI, "--yes", code=1)
    assert error["code"] == code
    assert error["details"]["idempotency_key"] == calls[-1].get_header("Idempotency-key")
    if code == "api_error":
        assert error["message"] == "duplicate"


def test_model_details_keep_only_the_selected_model(api):
    _, responses = api
    responses.append({**CATALOG, "models": [*CATALOG["models"], {"Id": "wan-3-0"}]})
    assert invoke("video", "models", "--model", "magi-2") == CATALOG


def test_models_skills_and_task_pagination(api):
    calls, responses = api
    skills = {"items": [{"SkillId": "s1"}], "total": 1}
    tasks = {
        "items": [{"JobId": "t1", "Status": "running"}],
        "total": 1,
        "status_counts": {"running": 1},
    }
    responses.extend([CATALOG, skills, tasks])
    assert invoke("video", "models") == CATALOG
    assert invoke("video", "skills", "--keyword", "动画", "--offset", "3", "--limit", "8") == skills
    assert invoke("video", "list", "--model", "magi-2") == tasks
    assert [urlsplit(req.full_url).path for req in calls] == [
        "/video/v1/models",
        "/video/v1/skills",
        "/video/v1/tasks",
    ]
    assert parse_qs(urlsplit(calls[1].full_url).query) == {
        "offset": ["3"],
        "limit": ["8"],
        "keyword": ["动画"],
    }
    assert parse_qs(urlsplit(calls[2].full_url).query) == {
        "offset": ["0"],
        "limit": ["20"],
        "model": ["magi-2"],
    }


def test_task_details_output_and_cancel(api):
    calls, responses = api
    url = "https://example.test/video?signature=secret"
    output = {"model": "magi-2", "task_id": "t/1", "output": {"URL": url, "DownloadURL": url}}
    responses.extend(
        [
            {"task": {"Status": "queued", "InputMediaURLs": [url], "CoverURL": url}},
            output,
            output,
            {"task": {"Status": "cancelled"}},
        ]
    )
    details = invoke("video", "show", "t/1", "--model", "magi-2")
    assert details["task"] == {"Status": "queued", "InputMediaURLs": "***", "CoverURL": "***"}
    assert invoke("video", "output", "t/1")["output"] == {"URL": "***", "DownloadURL": "***"}
    assert invoke("video", "output", "t/1", sensitive=True) == output
    assert invoke("video", "cancel", "t/1", "--yes")["task"]["Status"] == "cancelled"
    assert [(r.method, r.full_url.split("/video/v1/tasks/")[1]) for r in calls] == [
        ("GET", "t%2F1?model=magi-2"),
        ("GET", "t%2F1/output"),
        ("GET", "t%2F1/output"),
        ("POST", "t%2F1/cancel"),
    ]
