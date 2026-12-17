from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Optional

from compshare_cli.errors import UsageError
from compshare_cli.i18n import tr


def catalog_model(models: list, model_id: str) -> Optional[dict]:
    """Resolve the legacy H3 ID only when its own catalog entry has been retired."""
    by_id = {item["Id"]: item for item in models if isinstance(item, dict) and item.get("Id")}
    if model_id == "minimax-h3" and model_id not in by_id:
        return by_id.get("minimax-h3-std")
    return by_id.get(model_id)


def _seconds(value: object) -> Optional[Decimal]:
    if type(value) not in (int, float):
        return None
    seconds = Decimal(str(value))
    return seconds if seconds.is_finite() else None


def _validate_duration(duration: object, limits: dict) -> None:
    seconds = _seconds(duration)
    lower = _seconds(limits.get("Min"))
    upper = _seconds(limits.get("Max"))
    step = _seconds(limits.get("Step"))
    if seconds is None:
        return
    if (lower is not None and seconds < lower) or (upper is not None and seconds > upper):
        raise UsageError(
            tr(
                "Duration {duration} is outside the selected video model's range.",
                duration=duration,
            )
        )
    if lower is not None and step is not None and step > 0 and (seconds - lower) % step:
        raise UsageError(
            tr(
                "Duration must use {step}-second steps starting at {minimum} seconds.",
                step=step,
                minimum=lower,
            )
        )


def _validate_media(mode: dict, media: list, *, partial: bool) -> None:
    count = Counter((item["Role"], item["Kind"]) for item in media)
    minimum = mode.get("MinMediaItems")
    maximum = mode.get("MaxMediaItems")
    if not partial and type(minimum) is int and len(media) < minimum:
        raise UsageError(
            tr("The selected video mode requires at least {minimum} media items.", minimum=minimum)
        )
    if type(maximum) is int and len(media) > maximum:
        raise UsageError(
            tr("The selected video mode accepts at most {maximum} media items.", maximum=maximum)
        )
    if not partial:
        if len(media) == 1 and mode["Mode"] in {"FLF2V", "image_to_video"}:
            role = media[0]["Role"]
            flag = "AllowFirstFrameOnly" if role == "first_frame" else "AllowLastFrameOnly"
            if mode.get(flag) is not True:
                raise UsageError(
                    tr("The selected video mode does not allow {role} by itself.", role=role)
                )
        if mode.get("RequireVisualReference") is True and not (
            count[("reference", "image")] or count[("reference", "video")]
        ):
            raise UsageError(tr("Provide at least one reference image or reference video."))

    media_rules = mode.get("MediaRules")
    if not isinstance(media_rules, list):
        return
    for rule in media_rules:
        if not isinstance(rule, dict):
            continue
        role, kind = rule.get("Role"), rule.get("Kind")
        if not isinstance(role, str) or not isinstance(kind, str):
            continue
        actual = count.pop((role, kind), 0)
        minimum = rule.get("Min")
        maximum = rule.get("Max")
        if not partial and type(minimum) is int and actual < minimum:
            raise UsageError(
                tr(
                    "This video mode requires at least {minimum} {role}/{kind} items.",
                    minimum=minimum,
                    role=role,
                    kind=kind,
                )
            )
        if type(maximum) is int and actual > maximum:
            raise UsageError(
                tr(
                    "This video mode accepts at most {maximum} {role}/{kind} items.",
                    maximum=maximum,
                    role=role,
                    kind=kind,
                )
            )
    if count:
        role, kind = next(iter(count))
        raise UsageError(
            tr(
                "The selected video mode does not support {role}/{kind} media.",
                role=role,
                kind=kind,
            )
        )


def _validate_features(features: dict, video_input: dict) -> None:
    options = video_input.get("Options") or {}
    skill = options.get("SkillId")
    requested = {
        "MuteAudio": video_input.get("MuteAudio") is True,
        "AIGCWatermark": video_input.get("AIGCWatermark", options.get("AIGCWatermark")) is True,
        "PromptOptimization": options.get("PromptOptimization", bool(skill)) is True,
        "Skill": bool(skill),
        "ScheduledStart": bool(video_input.get("ScheduledAt")),
    }
    for feature, enabled in requested.items():
        if enabled and features.get(feature) is False:
            raise UsageError(
                tr("The selected video model does not support {feature}.", feature=feature)
            )


def _validate_size(model: dict, mode: dict, video_input: dict) -> None:
    sizes = mode.get("Sizes")
    if sizes is None:
        sizes = model.get("Sizes")
    if not isinstance(sizes, list):
        return
    width, height = video_input.get("Width"), video_input.get("Height")
    for size in sizes:
        if not isinstance(size, dict) or (size.get("Width"), size.get("Height")) != (width, height):
            continue
        # H3 advertises the final output sizes alongside the generation sizes.
        resolution = str(size.get("Resolution") or "").lower()
        if model["Id"] == "minimax-h3" and resolution in {"1080p", "2k", "4k"}:
            raise UsageError(
                tr(
                    "For H3, use 768p dimensions and --super-resolution {target}.",
                    target=resolution,
                )
            )
        if (
            resolution
            and resolution != "768p"
            and video_input.get("Options", {}).get("UseSuperResolution")
        ):
            raise UsageError(tr("--super-resolution requires 768p dimensions."))
        return
    raise UsageError(
        tr(
            "The selected video mode does not support size {width} × {height}.",
            width=width,
            height=height,
        )
    )


def validate_catalog(models: list, payload: dict, *, quote: bool) -> None:
    """Validate a structurally valid video request against the active model catalog."""
    model_id = payload["model"]
    model = catalog_model(models, model_id)
    if model is None or model.get("Status") != "available":
        raise UsageError(
            tr(
                "Video model {model} is unavailable. Run `compshare aigc video models`.",
                model=model_id,
            )
        )

    video_input = payload["input"]
    mode_id = video_input["Mode"]
    if model["Id"] != model_id:
        # Check legacy arguments against Std, preserving the wire format for the API.
        mode_id = {
            "text_to_video": "T2V",
            "image_to_video": "FLF2V",
            "reference_to_video": "Ref2V",
        }.get(mode_id, mode_id)
        if not quote and not video_input.get("Prompt"):
            raise UsageError(tr("Prompt cannot be empty."))
    modes = model.get("Modes")
    mode = (
        next(
            (item for item in modes if isinstance(item, dict) and item.get("Mode") == mode_id), None
        )
        if isinstance(modes, list)
        else None
    )
    if mode is None:
        raise UsageError(
            tr("Video model {model} does not support mode {mode}.", model=model_id, mode=mode_id)
        )

    limit = model.get("MaxPromptLength")
    if type(limit) is not int or limit <= 0:
        limit = 15000 if model_id == "minimax-h3" else 7000
    if len(video_input.get("Prompt") or "") > limit:
        raise UsageError(
            tr("Video prompt exceeds the selected model's {limit}-character limit.", limit=limit)
        )

    _validate_size(model, mode, video_input)
    duration = model.get("Duration")
    if isinstance(duration, dict):
        _validate_duration(video_input.get("Duration", duration.get("Default")), duration)
    max_batch = model.get("MaxBatchSize")
    if type(max_batch) is int and video_input.get("BatchSize", 1) > max_batch:
        raise UsageError(
            tr(
                "The selected video model accepts a batch size of at most {maximum}.",
                maximum=max_batch,
            )
        )

    features = model.get("Features")
    if isinstance(features, dict):
        _validate_features(features, video_input)
    _validate_media(
        mode, video_input.get("Media") or [], partial=quote and model_id != "minimax-h3"
    )
