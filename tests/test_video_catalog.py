import pytest

from compshare_cli.commands.video_catalog import validate_catalog
from compshare_cli.errors import UsageError


@pytest.fixture(autouse=True)
def english(monkeypatch):
    monkeypatch.setenv("COMPSHARE_LANG", "en")


@pytest.fixture
def catalog():
    return {
        "Id": "minimax-h3-lite",
        "Status": "available",
        "MaxPromptLength": 3,
        "MaxBatchSize": 2,
        "Sizes": [{"Width": 864, "Height": 480}, {"Width": 480, "Height": 864}],
        "Duration": {"Min": 4, "Max": 15, "Default": 5, "Step": 1},
        "Modes": [
            {"Mode": "T2V"},
            {
                "Mode": "FLF2V",
                "AllowFirstFrameOnly": True,
                "MinMediaItems": 1,
                "MaxMediaItems": 2,
                "MediaRules": [
                    {"Role": "first_frame", "Kind": "image", "Min": 0, "Max": 1},
                    {"Role": "last_frame", "Kind": "image", "Min": 0, "Max": 1},
                ],
            },
            {
                "Mode": "Ref2V",
                "MinMediaItems": 1,
                "MaxMediaItems": 2,
                "RequireVisualReference": True,
                "Sizes": [{"Width": 1344, "Height": 768}],
                "MediaRules": [
                    {"Role": "reference", "Kind": "image", "Min": 0, "Max": 1},
                    {"Role": "reference", "Kind": "audio", "Min": 0, "Max": 2},
                ],
            },
        ],
        "Features": {"MuteAudio": False, "PromptOptimization": True, "Skill": False},
    }


def request(catalog, **params):
    return {
        "model": catalog["Id"],
        "input": {"Mode": "T2V", "Prompt": "纸🚢船", "Width": 864, "Height": 480, **params},
    }


def media(role, kind):
    return {"Role": role, "Kind": kind, "ObjectKey": f"asset/{kind}"}


def test_resolution_fallback_and_unicode_prompt_limit(catalog):
    validate_catalog([catalog], request(catalog), quote=False)
    with pytest.raises(UsageError, match="3-character limit"):
        validate_catalog([catalog], request(catalog, Prompt="纸🚢船…"), quote=False)
    with pytest.raises(UsageError, match="864 × 864"):
        validate_catalog([catalog], request(catalog, Height=864), quote=False)


def test_h3_upscaling_uses_generation_dimensions(catalog):
    catalog.update(
        Id="minimax-h3",
        Modes=[{"Mode": "text_to_video"}],
        Sizes=[
            {"Width": 864, "Height": 480, "Resolution": "480p"},
            {"Width": 1344, "Height": 768, "Resolution": "768p"},
            {"Width": 1920, "Height": 1152, "Resolution": "1080p"},
        ],
    )
    payload = request(catalog, Mode="text_to_video", Width=1920, Height=1152)
    with pytest.raises(UsageError, match="--super-resolution 1080p"):
        validate_catalog([catalog], payload, quote=True)
    payload["input"].update(
        Width=864,
        Height=480,
        Options={"UseSuperResolution": True, "SuperResolutionTarget": "1080p"},
    )
    with pytest.raises(UsageError, match="768p"):
        validate_catalog([catalog], payload, quote=False)
    payload["input"].update(Width=1344, Height=768)
    validate_catalog([catalog], payload, quote=False)


def test_retired_h3_alias_cannot_bypass_std_constraints_or_explicit_unavailability(catalog):
    catalog["Id"] = "minimax-h3-std"
    catalog["Sizes"][0]["Resolution"] = "480p"
    payload = request(catalog, Mode="text_to_video", Options={"UseSuperResolution": True})
    payload["model"] = "minimax-h3"
    with pytest.raises(UsageError, match="768p"):
        validate_catalog([catalog], payload, quote=True)
    payload["input"].update(Options={}, BatchSize=3)
    with pytest.raises(UsageError, match="batch size"):
        validate_catalog([catalog], payload, quote=False)
    payload["input"]["BatchSize"] = 1
    with pytest.raises(UsageError, match="unavailable"):
        validate_catalog([catalog, {"Id": "minimax-h3", "Status": "offline"}], payload, quote=True)


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({"Mode": "T2I"}, "mode T2I"),
        ({"Duration": 3}, "outside"),
        ({"Duration": 16}, "outside"),
        ({"Duration": 4.25}, "1-second steps"),
        ({"BatchSize": 3}, "batch size of at most 2"),
        ({"MuteAudio": True}, "MuteAudio"),
        ({"Options": {"SkillId": "skill-1", "PromptOptimization": True}}, "Skill"),
    ],
)
def test_validates_model_specific_constraints(catalog, params, error):
    with pytest.raises(UsageError, match=error):
        validate_catalog([catalog], request(catalog, **params), quote=True)


def test_unavailable_model_uses_localized_command_hint(catalog, monkeypatch):
    monkeypatch.setenv("COMPSHARE_LANG", "zh")
    catalog["Status"] = "coming_soon"
    with pytest.raises(UsageError, match="不可用.*compshare aigc video models"):
        validate_catalog([catalog], request(catalog), quote=True)


def test_frame_only_restriction_and_config_model_quote(catalog):
    first = media("first_frame", "image")
    last = media("last_frame", "image")
    validate_catalog([catalog], request(catalog, Mode="FLF2V", Media=[first]), quote=False)
    validate_catalog([catalog], request(catalog, Mode="FLF2V", Media=[first, last]), quote=False)
    with pytest.raises(UsageError, match="last_frame by itself"):
        validate_catalog([catalog], request(catalog, Mode="FLF2V", Media=[last]), quote=False)
    validate_catalog([catalog], request(catalog, Mode="FLF2V", Media=[last]), quote=True)
    validate_catalog([catalog], request(catalog, Mode="FLF2V"), quote=True)

    catalog["Id"] = "minimax-h3"
    catalog["Modes"][1]["Mode"] = "image_to_video"
    with pytest.raises(UsageError, match="at least 1 media item"):
        validate_catalog([catalog], request(catalog, Mode="image_to_video"), quote=True)


def test_reference_mode_sizes_and_media_limits(catalog):
    image = media("reference", "image")
    audio = media("reference", "audio")
    video = media("reference", "video")
    validate_catalog(
        [catalog],
        request(catalog, Mode="Ref2V", Width=1344, Height=768, Media=[image]),
        quote=False,
    )
    with pytest.raises(UsageError, match="864 × 480"):
        validate_catalog([catalog], request(catalog, Mode="Ref2V", Media=[image]), quote=False)

    ref = {"Mode": "Ref2V", "Width": 1344, "Height": 768}
    with pytest.raises(UsageError, match="at least one reference image or reference video"):
        validate_catalog([catalog], request(catalog, **ref, Media=[audio]), quote=False)
    validate_catalog([catalog], request(catalog, **ref, Media=[audio]), quote=True)
    with pytest.raises(UsageError, match="at most 2 media items"):
        validate_catalog(
            [catalog], request(catalog, **ref, Media=[image, audio, audio]), quote=True
        )
    with pytest.raises(UsageError, match="at most 1 reference/image"):
        validate_catalog([catalog], request(catalog, **ref, Media=[image, image]), quote=True)
    with pytest.raises(UsageError, match="does not support reference/video"):
        validate_catalog([catalog], request(catalog, **ref, Media=[video]), quote=True)

    catalog["Modes"][2]["MediaRules"][1]["Min"] = 1
    with pytest.raises(UsageError, match="at least 1 reference/audio"):
        validate_catalog([catalog], request(catalog, **ref, Media=[image]), quote=False)
    validate_catalog([catalog], request(catalog, **ref, Media=[image]), quote=True)
