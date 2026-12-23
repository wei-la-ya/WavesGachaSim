"""鸣潮模拟抽卡 - 帮助一览注册"""
from PIL import Image

from gsuid_core.sv import get_plugin_available_prefix
from gsuid_core.help.utils import register_help

from .get_help import ICON

if ICON.exists():
    with Image.open(ICON) as _im:
        _icon = _im.convert("RGBA")
    _prefix = get_plugin_available_prefix("WavesGachaSim")
    register_help("WavesGachaSim", f"{_prefix}模拟抽卡帮助", _icon)
