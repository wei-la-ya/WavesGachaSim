"""XWUID 跨插件调用桥接：统一走 Core 规范命名空间 plugins.XutheringWavesUID...，避免二次执行对方入口"""

from typing import Dict, List, Optional
from pathlib import Path
from functools import lru_cache

from gsuid_core.logger import logger

from .pool_types import RawPoolFields


@lru_cache(maxsize=512)
def _char_name_to_id_cached(name: str) -> str:
    from plugins.XutheringWavesUID.XutheringWavesUID.utils.name_convert import char_name_to_char_id

    cid = char_name_to_char_id(name)
    return str(cid) if cid else ""


def char_name_to_id(name: str) -> str:
    if not name:
        return ""
    try:
        return _char_name_to_id_cached(name)
    except Exception as e:
        logger.debug(f"[模拟抽卡] XWUID 角色名转 ID({name}) 失败: {e}")
        return ""


@lru_cache(maxsize=512)
def _weapon_name_to_id_cached(name: str) -> str:
    from plugins.XutheringWavesUID.XutheringWavesUID.utils.name_convert import weapon_name_to_weapon_id
    from plugins.XutheringWavesUID.XutheringWavesUID.utils.ascension.weapon import get_weapon_id

    wid = weapon_name_to_weapon_id(name) or get_weapon_id(name, loose=True)
    return str(wid) if wid else ""


def weapon_name_to_id(name: str) -> str:
    if not name:
        return ""
    try:
        return _weapon_name_to_id_cached(name)
    except Exception as e:
        logger.debug(f"[模拟抽卡] XWUID 武器名转 ID({name}) 失败: {e}")
        return ""


@lru_cache(maxsize=512)
def _char_attr_cached(char_id: str) -> int:
    from plugins.XutheringWavesUID.XutheringWavesUID.utils.ascension.char import get_char_model

    model = get_char_model(char_id)
    if model is None:
        return 0
    return int(model.attributeId)


def char_attribute_id(char_id: str) -> int:
    if not char_id:
        return 0
    try:
        return _char_attr_cached(char_id)
    except Exception as e:
        logger.debug(f"[模拟抽卡] XWUID get_char_model({char_id}) 查询失败: {e}")
        return 0


@lru_cache(maxsize=512)
def _weapon_type_cached(weapon_id: str) -> int:
    from plugins.XutheringWavesUID.XutheringWavesUID.utils.ascension.weapon import get_weapon_model

    model = get_weapon_model(weapon_id)
    if model is None:
        return 0
    return int(model.type)


def weapon_type_id(weapon_id: str) -> int:
    if not weapon_id:
        return 0
    try:
        return _weapon_type_cached(weapon_id)
    except Exception as e:
        logger.debug(f"[模拟抽卡] XWUID get_weapon_model({weapon_id}) 查询失败: {e}")
        return 0


def parse_waves_pool(raw: Dict[str, object]) -> Optional[RawPoolFields]:
    """用 XWUID WavesPool 模型校验原始卡池数据；未安装或校验失败返回 None 交由调用方兜底"""
    try:
        from plugins.XutheringWavesUID.XutheringWavesUID.wutheringwaves_up.model import WavesPool

        wp = WavesPool.model_validate(raw)
    except Exception:
        return None
    return RawPoolFields(
        pool_type=wp.pool_type,
        five_ids=list(wp.five_star_ids),
        five_names=list(wp.five_star_names),
        four_ids=list(wp.four_star_ids),
        four_names=list(wp.four_star_names),
        name=wp.name,
        title=wp.title,
        start_time=wp.start_time,
        end_time=wp.end_time,
        pic=wp.pic,
    )


def external_image_candidates(item_type: str, rid: str) -> List[tuple[Path, str]]:
    """返回 XWUID 本地静态立绘的 (目录, 文件 stem) 候选（只读路径构造，不访问他方配置/数据文件）"""
    if not rid or item_type not in ("character", "weapon"):
        return []
    try:
        from plugins.XutheringWavesUID.XutheringWavesUID.utils.resource.RESOURCE_PATH import (
            AVATAR_PATH,
            WEAPON_PATH,
            ROLE_PILE_PATH,
        )
    except Exception:
        return []

    if item_type == "character":
        return [
            (Path(str(ROLE_PILE_PATH)), f"role_pile_{rid}"),
            (Path(str(AVATAR_PATH)), f"role_head_{rid}"),
        ]
    return [(Path(str(WEAPON_PATH)), f"weapon_{rid}")]


async def get_bound_game_uid(user_id: str, bot_id: str) -> str:
    """静默读取 XWUID 当前绑定特征码，未绑定或查询不可用时返回空串"""
    if not user_id or not bot_id:
        return ""
    try:
        from plugins.XutheringWavesUID.XutheringWavesUID.utils.database.models import WavesBind

        uid = await WavesBind.get_uid_by_game(user_id, bot_id)
    except Exception as e:
        logger.debug(f"[模拟抽卡] 未读取到 XWUID 当前特征码: {e}")
        return ""
    if not uid or not uid.isdigit():
        return ""
    return uid
