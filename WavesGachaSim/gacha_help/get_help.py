"""鸣潮模拟抽卡 - 帮助图生成"""
import json
from typing import Any, Dict
from pathlib import Path

from PIL import Image

from gsuid_core.sv import get_plugin_available_prefix
from gsuid_core.help.model import PluginHelp
from gsuid_core.help.draw_new_plugin_help import get_new_help

from ..version import WavesGachaSim_version

ICON = Path(__file__).parent.parent.parent / "ICON.png"
HELP_DATA = Path(__file__).parent / "help.json"

XWUID_HELP_PATH = (
    Path(__file__).parent.parent.parent.parent
    / "XutheringWavesUID"
    / "XutheringWavesUID"
    / "wutheringwaves_help"
)
TEXT_PATH = XWUID_HELP_PATH / "texture2d"
ICON_PATH = XWUID_HELP_PATH / "icon_path"


def get_help_data() -> Dict[str, PluginHelp]:
    """读取 help.json"""
    return json.loads(HELP_DATA.read_text(encoding="utf-8"))


PREFIX = get_plugin_available_prefix("WavesGachaSim")


def _load_rgba(fp: Path) -> Image.Image | None:
    if not fp.exists():
        return None
    with Image.open(fp) as im:
        return im.convert("RGBA")


async def get_help(pm: int = 6) -> str | bytes:
    """生成帮助图"""
    plugin_icon = _load_rgba(ICON)
    kwargs: dict[str, Any] = dict(
        plugin_name="WavesGachaSim",
        plugin_info={f"v{WavesGachaSim_version}": ""},
        plugin_help=get_help_data(),
        plugin_prefix=PREFIX,
        help_mode="dark",
        banner_sub_text="试试你的运气吧！",
        enable_cache=True,
        pm=pm,
        plugin_icon=plugin_icon,
    )

    for key, fp in (
        ("banner_bg", TEXT_PATH / "banner_bg.jpg"),
        ("help_bg", TEXT_PATH / "bg.jpg"),
        ("cag_bg", TEXT_PATH / "cag_bg.png"),
        ("item_bg", TEXT_PATH / "item.png"),
    ):
        im = _load_rgba(fp)
        if im is not None:
            kwargs[key] = im

    if ICON_PATH.exists():
        kwargs["icon_path"] = ICON_PATH

    return await get_new_help(**kwargs)
