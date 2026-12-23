"""鸣潮模拟抽卡 - 帮助一览注册与父插件子帮助挂载"""
import json
from typing import Dict
from pathlib import Path

from PIL import Image

from gsuid_core.sv import get_plugin_available_prefix
from gsuid_core.help import utils as _help_utils
from gsuid_core.logger import logger
from gsuid_core.help.model import PluginHelp
from gsuid_core.help.utils import register_help

from .get_help import ICON, HELP_DATA
from ..gacha_sim_config import GachaSimConfig

PLUGIN_NAME = "WavesGachaSim"
PARENT_PLUGIN_NAME = "XutheringWavesUID"
SUB_HELP_GROUP = "模拟抽卡"

_HELP_ICON: Image.Image | None = None
if ICON.exists():
    with Image.open(ICON) as _im:
        _HELP_ICON = _im.convert("RGBA")

register_help(PLUGIN_NAME, f"{get_plugin_available_prefix(PLUGIN_NAME)}模拟抽卡帮助", _HELP_ICON)


def _load_sub_help() -> Dict[str, PluginHelp]:
    help_json_path = Path(HELP_DATA)
    try:
        gacha_data = json.loads(help_json_path.read_text(encoding="utf-8"))
        items = (
            gacha_data["限定抽卡"]["data"]
            + gacha_data["常驻抽卡"]["data"]
            + gacha_data["卡池管理"]["data"]
        )
    except (OSError, ValueError, KeyError) as e:
        logger.warning(f"[模拟抽卡] 读取模拟抽卡 help.json 失败: {e}")
        return {}
    if not items:
        return {}
    return {SUB_HELP_GROUP: {"desc": "鸣潮模拟抽卡 — 试试你的运气吧！", "data": items}}


def sync_sub_help() -> None:
    """按 GachaSimInjectHelp 开关用官方接口挂载或摘除 XWUID 子帮助（幂等）"""
    if not hasattr(_help_utils, "unregister_sub_help"):
        if GachaSimConfig.get_config("GachaSimInjectHelp").data:
            logger.warning("[模拟抽卡] 当前 Core 不支持子帮助挂载接口，未附加到 XWUID 帮助")
        return

    prefix = get_plugin_available_prefix(PLUGIN_NAME)
    help_cmd = f"{prefix}模拟抽卡帮助"
    if GachaSimConfig.get_config("GachaSimInjectHelp").data:
        sub_help = _load_sub_help()
        if sub_help:
            _help_utils.register_help(
                PLUGIN_NAME,
                help_cmd,
                _HELP_ICON,
                parent=PARENT_PLUGIN_NAME,
                sub_help=sub_help,
                prefix=prefix,
            )
    else:
        _help_utils.unregister_sub_help(PLUGIN_NAME, parent=PARENT_PLUGIN_NAME)


def clear_sub_help() -> None:
    """摘除挂载到父插件的子帮助（不动自身在帮助一览中的独立条目）"""
    if hasattr(_help_utils, "unregister_sub_help"):
        _help_utils.unregister_sub_help(PLUGIN_NAME, parent=PARENT_PLUGIN_NAME)
