from __future__ import annotations

import math
from ipaddress import ip_address
from time import time
from typing import Any, List, Optional
from urllib.parse import urlsplit

import typer

from compshare_cli.commands import aigc, video_upload
from compshare_cli.commands.common import confirm_details, runtime
from compshare_cli.commands.video_catalog import catalog_model, validate_catalog
from compshare_cli.errors import UsageError
from compshare_cli.i18n import tr
from compshare_cli.output import Renderer
from compshare_cli.runtime import Runtime

app = typer.Typer(help="Generate videos and manage video tasks.", no_args_is_help=True)
_MODELS = "/video/v1/models"
_TASKS = "/video/v1/tasks"
_H3 = "minimax-h3"
_OFFSET = typer.Option(0, min=0, help="Number of results to skip.")
_LIMIT = typer.Option(20, min=1, max=100, help="Results per page (1-100).")
_TASK_ID = typer.Argument(..., help="Video task ID.")


def _catalog(state: Runtime) -> dict:
    response = aigc._request(state, "GET", _MODELS)
    if not isinstance(response.get("models"), list) or not all(
        isinstance(item, dict) and item.get("Id") for item in response["models"]
    ):
        aigc._fail(state, "invalid_response", tr("AIGC API returned an invalid response."))
    return response


@app.command("models", help="List video models. Use --model or --json for full specifications.")
def models(
    ctx: typer.Context,
    model: Optional[str] = typer.Option(None, help="Filter by model."),
) -> None:
    state = runtime(ctx)
    response = _catalog(state)
    renderer = Renderer(state.json_output, state.show_sensitive)
    if model:
        selected = catalog_model(response["models"], model)
        response["models"] = [selected] if selected else []
    if model or state.json_output:
        renderer.data(response)
        return
    renderer.table(
        response["models"],
        (
            ("Id", "MODEL"),
            ("Status", "STATUS"),
            ("MaxBatchSize", "MAX BATCH"),
            ("MaxPromptLength", "MAX PROMPT"),
        ),
    )
    typer.echo(
        tr("Run 'compshare aigc video models --model ID' for modes, sizes, and media rules.")
    )


@app.command("skills", help="List video prompt optimization Skills.")
def skills(
    ctx: typer.Context,
    keyword: Optional[str] = typer.Option(None, help="Search Skills by keyword."),
    offset: int = _OFFSET,
    limit: int = _LIMIT,
) -> None:
    state = runtime(ctx)
    query: dict[str, Any] = {"offset": offset, "limit": limit}
    if keyword:
        query["keyword"] = keyword
    response = aigc._request(state, "GET", "/video/v1/skills", query=query)
    Renderer(state.json_output, state.show_sensitive).data(
        response,
        rows=response.get("items", []),
        columns=(("SkillId", "SKILL ID"), ("SkillName", "NAME"), ("Official", "OFFICIAL")),
    )


app.command("upload", help=video_upload.UPLOAD_HELP)(video_upload.upload)


def _media(params: dict) -> list[dict[str, str]]:
    items = []
    for role, kind, keys in (
        ("first_frame", "image", [params["first_frame"]]),
        ("last_frame", "image", [params["last_frame"]]),
        ("reference", "image", params["reference_image"]),
        ("reference", "video", params["reference_video"]),
        ("reference", "audio", params["reference_audio"]),
    ):
        for key in keys or ():
            if key is None:
                continue
            key = key.strip()
            if not key or "://" in key or key.lower().startswith(("data:", "//")):
                raise UsageError(tr("Use an object_key from 'aigc video upload' for video media."))
            items.append({"Role": role, "Kind": kind, "ObjectKey": key})
    return items


def _payload(params: dict, *, quote: bool) -> dict:
    """Build the common /quotes and /tasks body from the parsed command options."""
    model = params["model"].strip()
    if not model:
        raise UsageError(tr("--model cannot be empty."))
    h3 = model == _H3
    text, frames, references = (
        ("text_to_video", "image_to_video", "reference_to_video")
        if h3
        else ("T2V", "FLF2V", "Ref2V")
    )
    media = _media(params)
    has_frames = any(item["Role"] != "reference" for item in media)
    has_references = any(item["Role"] == "reference" for item in media)
    if has_frames and has_references:
        raise UsageError(tr("Frame inputs cannot be combined with reference inputs."))
    inferred = frames if has_frames else references if has_references else text
    mode = params["mode"] if params["mode"] is not None else inferred
    if mode not in (text, frames, references):
        raise UsageError(
            tr("Video model {model} does not support mode {mode}.", model=model, mode=mode)
        )
    if mode != inferred and (media or h3 or not quote):
        raise UsageError(tr("The supplied media do not match video mode {mode}.", mode=mode))
    prompt = params["prompt"].strip()
    if not prompt and ((h3 and mode == text) or (not h3 and not quote)):
        raise UsageError(tr("Prompt cannot be empty."))
    if h3 and len(prompt) > 15000:
        raise UsageError(tr("Prompt cannot exceed 15000 characters."))
    if (
        model == "minimax-h3-lite"
        and not quote
        and has_references
        and not any(item["Kind"] in {"image", "video"} for item in media)
    ):
        raise UsageError(tr("Provide at least one reference image or reference video."))
    duration = params["duration"]
    if not math.isfinite(duration) or duration <= 0:
        raise UsageError(tr("--duration must be a positive number of seconds."))
    options: dict[str, Any] = {"PromptOptimization": params["optimize_prompt"]}
    if params["skill_id"] is not None:
        if not params["optimize_prompt"] or not params["skill_id"].strip():
            raise UsageError(tr("A nonempty --skill-id requires --optimize-prompt."))
        options["SkillId"] = params["skill_id"].strip()
    if params["super_resolution"] is not None:
        target = params["super_resolution"].strip().lower()
        if not h3 or target not in {"1080p", "2k", "4k"}:
            raise UsageError(tr("--super-resolution requires minimax-h3 and 1080p, 2k, or 4k."))
        options.update(UseSuperResolution=True, SuperResolutionTarget=target)

    video_input: dict[str, Any] = {
        "Mode": mode,
        "Prompt": prompt,
        "Width": params["width"],
        "Height": params["height"],
        "Duration": int(duration) if duration.is_integer() else duration,
        "BatchSize": params["batch_size"],
        "Options": options,
    }
    if media:
        video_input["Media"] = media
    scheduled_at = params["scheduled_at"]
    if scheduled_at is not None:
        now = int(time())
        if not now < scheduled_at <= now + 7 * 86400:
            raise UsageError(tr("--scheduled-at must be in the future and within 7 days."))
        video_input["ScheduledAt"] = scheduled_at
    if params["mute_audio"]:
        video_input["MuteAudio"] = True
    if params["watermark"]:
        video_input["AIGCWatermark"] = True
    return {"model": model, "input": video_input}


def _valid_callback_url(endpoint: str) -> bool:
    # Do not resolve hostnames during a local preview. The gateway checks at dial time.
    if len(endpoint.encode()) > 1024 or any(ord(c) < 32 or c == "\x7f" for c in endpoint):
        return False
    try:
        parsed = urlsplit(endpoint)
        host = (parsed.hostname or "").rstrip(".")
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.username is not None
            or parsed.fragment
            or parsed.port == 0
            or not host
            or host == "localhost"
            or any(c.isspace() for c in host)
        ):
            return False
    except ValueError:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        return True
    return address.is_global and not address.is_multicast


# Quote and create expose identical generation options. Only create can submit tasks.
_PROMPT = typer.Argument("", help="Video prompt. See the model catalog for length limits.")
_MODEL = typer.Option(..., help="Model ID from 'aigc video models'.")
_WIDTH = typer.Option(..., min=1, help="Generation width in pixels.")
_HEIGHT = typer.Option(..., min=1, help="Generation height in pixels.")
_DURATION = typer.Option(..., help="Video duration in seconds.")
_BATCH = typer.Option(1, min=1, help="Number of videos to generate.")
_SCHEDULED_AT = typer.Option(None, help="Scheduled start time in Unix seconds, within 7 days.")
_MODE = typer.Option(None, help="Model mode. Inferred from the media when omitted.")
_FIRST = typer.Option(None, help="First-frame image object key.")
_LAST = typer.Option(None, help="Last-frame image object key.")
_IMAGE = typer.Option(None, help="Reference image object key. Repeat for multiple images.")
_VIDEO = typer.Option(None, help="Reference video object key. Repeat for multiple videos.")
_AUDIO = typer.Option(None, help="Reference audio object key. Repeat for multiple clips.")
_OPTIMIZE = typer.Option(False, "--optimize-prompt", help="Enable prompt optimization.")
_SKILL = typer.Option(None, help="Skill ID for --optimize-prompt.")
_MUTE = typer.Option(False, "--mute-audio", help="Remove the video audio track.")
_WATERMARK = typer.Option(False, "--watermark", help="Add an AIGC watermark.")
_SUPER_RESOLUTION = typer.Option(None, help="Upscale MiniMax H3 from 768p to 1080p, 2k, or 4k.")


@app.command("quote", help="Calculate the total point cost without submitting video tasks.")
def quote(
    ctx: typer.Context,
    prompt: str = _PROMPT,
    model: str = _MODEL,
    width: int = _WIDTH,
    height: int = _HEIGHT,
    duration: float = _DURATION,
    batch_size: int = _BATCH,
    scheduled_at: Optional[int] = _SCHEDULED_AT,
    mode: Optional[str] = _MODE,
    first_frame: Optional[str] = _FIRST,
    last_frame: Optional[str] = _LAST,
    reference_image: Optional[List[str]] = _IMAGE,
    reference_video: Optional[List[str]] = _VIDEO,
    reference_audio: Optional[List[str]] = _AUDIO,
    optimize_prompt: bool = _OPTIMIZE,
    skill_id: Optional[str] = _SKILL,
    mute_audio: bool = _MUTE,
    watermark: bool = _WATERMARK,
    super_resolution: Optional[str] = _SUPER_RESOLUTION,
) -> None:
    state = runtime(ctx)
    payload = _payload(ctx.params, quote=True)
    validate_catalog(_catalog(state)["models"], payload, quote=True)
    response = aigc._request(state, "POST", "/video/v1/quotes", body=payload)
    Renderer(state.json_output, state.show_sensitive).data(response)


@app.command("create", help="Create one or more video tasks.")
def create(
    ctx: typer.Context,
    prompt: str = _PROMPT,
    model: str = _MODEL,
    width: int = _WIDTH,
    height: int = _HEIGHT,
    duration: float = _DURATION,
    batch_size: int = _BATCH,
    scheduled_at: Optional[int] = _SCHEDULED_AT,
    mode: Optional[str] = _MODE,
    first_frame: Optional[str] = _FIRST,
    last_frame: Optional[str] = _LAST,
    reference_image: Optional[List[str]] = _IMAGE,
    reference_video: Optional[List[str]] = _VIDEO,
    reference_audio: Optional[List[str]] = _AUDIO,
    optimize_prompt: bool = _OPTIMIZE,
    skill_id: Optional[str] = _SKILL,
    mute_audio: bool = _MUTE,
    watermark: bool = _WATERMARK,
    super_resolution: Optional[str] = _SUPER_RESOLUTION,
    callback_url: Optional[str] = typer.Option(
        None, envvar="COMPSHARE_VIDEO_CALLBACK_URL", help="Public HTTP(S) URL for task callbacks."
    ),
    callback_token: Optional[str] = typer.Option(
        None, envvar="COMPSHARE_VIDEO_CALLBACK_TOKEN", help="Token sent in X-Callback-Token."
    ),
    idempotency_key: Optional[str] = typer.Option(
        None, help="Idempotency key; generated automatically when omitted."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview locally without calling the API."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
) -> None:
    state = runtime(ctx)
    payload = _payload(ctx.params, quote=False)
    if callback_url is not None:
        endpoint = callback_url.strip()
        if not _valid_callback_url(endpoint):
            raise UsageError(tr("--callback-url requires a public HTTP(S) URL."))
        payload["callback_url"] = endpoint
    if callback_token:
        if not callback_url:
            raise UsageError(tr("--callback-token requires --callback-url."))
        token = callback_token.strip()
        if (
            not token
            or len(token.encode()) > 512
            or any((ord(c) < 32 and c != "\t") or c == "\x7f" for c in token)
        ):
            raise UsageError(tr("--callback-token must be a valid header value of 1-512 bytes."))
        payload["callback_token"] = token
    key = aigc._new_key(idempotency_key)
    renderer = Renderer(state.json_output, state.show_sensitive)
    if dry_run:
        renderer.data({"dry_run": True, "idempotency_key": key, "request": payload})
        return
    fields = [
        ("MODEL", payload["model"]),
        ("MODE", payload["input"]["Mode"]),
        ("SIZE", f"{width} × {height}"),
        ("DURATION", f"{duration:g}s"),
        ("BATCH SIZE", batch_size),
        ("IDEMPOTENCY KEY", key),
    ]
    if scheduled_at is not None:
        fields.append(("SCHEDULED AT", str(scheduled_at)))
    confirm_details(state, "Create plan", fields, "Confirm this operation?", yes)
    validate_catalog(_catalog(state)["models"], payload, quote=False)
    response = aigc._request(state, "POST", _TASKS, body=payload, idempotency_key=key)
    ids = response.get("task_ids")
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, str) and i.strip() for i in ids)
    ):
        aigc._fail(
            state,
            "invalid_response",
            tr("AIGC API returned an invalid response."),
            {"idempotency_key": key, "response": response},
        )
    renderer.details(
        "Operation submitted",
        [("TASK ID", task_id) for task_id in ids] + [("IDEMPOTENCY KEY", key)],
        response={**response, "idempotency_key": key},
    )


@app.command("list", help="List video tasks.")
def list_tasks(
    ctx: typer.Context,
    model: Optional[str] = typer.Option(None, help="Filter by model."),
    offset: int = _OFFSET,
    limit: int = _LIMIT,
) -> None:
    state = runtime(ctx)
    query: dict[str, Any] = {"offset": offset, "limit": limit}
    if model:
        query["model"] = model
    response = aigc._request(state, "GET", _TASKS, query=query)
    Renderer(state.json_output, state.show_sensitive).data(
        response,
        rows=response.get("items", []),
        columns=(("JobId", "TASK ID"), ("Model", "MODEL"), ("Mode", "MODE"), ("Status", "STATUS")),
    )


@app.command("show", help="Show a video task and its status.")
def show(
    ctx: typer.Context,
    task_id: str = _TASK_ID,
    model: Optional[str] = typer.Option(None, help="Filter by model."),
) -> None:
    state = runtime(ctx)
    path = aigc._media_task_path(_TASKS, task_id)
    response = aigc._request(state, "GET", path, query={"model": model} if model else None)
    Renderer(state.json_output, state.show_sensitive).data(response)


@app.command("output", help="Get playback and download links. Use --show-sensitive to reveal them.")
def output(ctx: typer.Context, task_id: str = _TASK_ID) -> None:
    state = runtime(ctx)
    path = aigc._media_task_path(_TASKS, task_id)
    response = aigc._request(state, "GET", f"{path}/output")
    Renderer(state.json_output, state.show_sensitive).data(response)


@app.command("cancel", help="Cancel an unfinished video task.")
def cancel(
    ctx: typer.Context,
    task_id: str = _TASK_ID,
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
) -> None:
    state = runtime(ctx)
    path = aigc._media_task_path(_TASKS, task_id)
    confirm_details(
        state,
        "Operation plan",
        [("TASK ID", task_id), ("ACTION", "cancel")],
        "Confirm this operation?",
        yes,
    )
    response = aigc._request(state, "POST", f"{path}/cancel")
    Renderer(state.json_output, state.show_sensitive).data(response)
