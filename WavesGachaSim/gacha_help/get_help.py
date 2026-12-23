"""鸣潮模拟抽卡 - 帮助图生成"""

import json
from typing import Dict, Tuple, Optional
from pathlib import Path
from importlib.util import find_spec

from PIL import Image

from gsuid_core.sv import get_plugin_available_prefix
from gsuid_core.pool import to_thread
from gsuid_core.help.model import PluginHelp
from gsuid_core.help.draw_new_plugin_help import get_new_help

from ..version import WavesGachaSim_version

ICON = Path(__file__).parent.parent.parent / "ICON.png"
HELP_DATA = Path(__file__).parent / "help.json"
ICON_PATH = Path(__file__).parent / "icon_path"


def _resolve_xwuid_text_dir() -> Optional[Path]:
    """优先从已加载的 XWUID 包 spec 定位背景素材目录，回退兄弟目录相对路径"""
    try:
        spec = find_spec("plugins.XutheringWavesUID.XutheringWavesUID")
    except Exception:
        spec = None
    if spec is not None and spec.origin:
        candidate = Path(spec.origin).parent / "wutheringwaves_help" / "texture2d"
        if candidate.is_dir():
            return candidate
    legacy = (
        Path(__file__).resolve().parents[3]
        / "XutheringWavesUID"
        / "XutheringWavesUID"
        / "wutheringwaves_help"
        / "texture2d"
    )
    return legacy if legacy.is_dir() else None


def get_help_data() -> Dict[str, PluginHelp]:
    """读取 help.json"""
    return json.loads(HELP_DATA.read_text(encoding="utf-8"))


def _load_rgba(fp: Path) -> Optional[Image.Image]:
    if not fp.exists():
        return None
    with Image.open(fp) as im:
        return im.convert("RGBA")


@to_thread
def _load_help_images() -> Tuple[
    Image.Image,
    Optional[Image.Image],
    Optional[Image.Image],
    Optional[Image.Image],
    Optional[Image.Image],
]:
    plugin_icon = _load_rgba(ICON) or Image.new("RGBA", (128, 128), (40, 40, 60, 255))
    text_dir = _resolve_xwuid_text_dir()
    if text_dir is None:
        return plugin_icon, None, None, None, None
    return (
        plugin_icon,
        _load_rgba(text_dir / "banner_bg.jpg"),
        _load_rgba(text_dir / "bg.jpg"),
        _load_rgba(text_dir / "cag_bg.png"),
        _load_rgba(text_dir / "item.png"),
    )


async def get_help(pm: int = 6) -> str | bytes:
    """生成帮助图"""
    plugin_icon, banner_bg, help_bg, cag_bg, item_bg = await _load_help_images()
    return await get_new_help(
        plugin_name="WavesGachaSim",
        plugin_info={f"v{WavesGachaSim_version}": ""},
        plugin_icon=plugin_icon,
        plugin_help=get_help_data(),
        plugin_prefix=get_plugin_available_prefix("WavesGachaSim"),
        help_mode="dark",
        banner_sub_text="试试你的运气吧！",
        enable_cache=True,
        pm=pm,
        banner_bg=banner_bg,
        help_bg=help_bg,
        cag_bg=cag_bg,
        item_bg=item_bg,
        icon_path=ICON_PATH,
    )
