from __future__ import annotations

import math
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import typer

from compshare_cli.commands import minimax
from compshare_cli.commands.common import runtime
from compshare_cli.errors import UsageError
from compshare_cli.i18n import tr

UPLOAD_HELP = "Upload and register a video generation reference asset."
_MAX_DURATION = 86400


class AssetKind(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"


_CONTENT_TYPES = {
    **minimax._IMAGE_MIME,
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".m4v": "video/x-m4v",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
}
_MAX_BYTES = {"image": 30 << 20, "video": 50 << 20, "audio": 15 << 20}


def upload(
    ctx: typer.Context,
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    kind: Optional[AssetKind] = typer.Option(
        None, help="Reference kind. Defaults to the kind inferred from the file extension."
    ),
    width: Optional[int] = typer.Option(None, min=256, max=5760, help="Actual width in pixels."),
    height: Optional[int] = typer.Option(None, min=256, max=5760, help="Actual height in pixels."),
    duration: Optional[int] = typer.Option(
        None, min=1, max=_MAX_DURATION, help="Actual duration in whole seconds."
    ),
    duration_seconds: Optional[float] = typer.Option(
        None, help="Actual duration in seconds, including fractional seconds."
    ),
    folder_id: Optional[str] = typer.Option(None, help="Destination asset folder ID."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
) -> None:
    content_type = _CONTENT_TYPES.get(file.suffix.lower())
    if not content_type:
        raise UsageError(tr("Unsupported file extension for a video reference asset."))
    file_kind = content_type.split("/", 1)[0]
    if kind is not None and kind.value != file_kind:
        raise UsageError(tr("--kind does not match the file extension."))

    details: dict[str, Any] = {"file_kind": file_kind}
    if folder_id:
        details["folder_id"] = folder_id
    extra: dict[str, Any] = {}
    if file_kind != "audio":
        if width is None or height is None:
            raise UsageError(tr("Image and video assets require --width and --height."))
        if file_kind == "video" and (5 * width < 2 * height or 2 * width > 5 * height):
            raise UsageError(tr("Video asset aspect ratio must be between 2:5 and 5:2."))
        extra.update(width=width, height=height)
    if file_kind != "image":
        if duration_seconds is not None:
            if not math.isfinite(duration_seconds) or not 0 < duration_seconds <= _MAX_DURATION:
                raise UsageError(tr("--duration-seconds must be greater than 0 and at most 86400."))
            whole_seconds = max(1, int(duration_seconds))
            if duration is not None and duration != whole_seconds:
                raise UsageError(tr("--duration must match --duration-seconds in whole seconds."))
            duration = whole_seconds
            extra["duration_seconds"] = duration_seconds
        if duration is None:
            raise UsageError(tr("Video and audio assets require --duration or --duration-seconds."))
        extra["duration"] = duration

    minimax._upload_asset(
        runtime(ctx),
        "video",
        file,
        content_type,
        _MAX_BYTES[file_kind],
        extra,
        yes,
        metadata=details,
    )
