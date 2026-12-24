"""鸣潮抽卡模拟器 - 卡池管理"""

import os
import json
import uuid
import asyncio
from typing import Dict, List, Optional
from pathlib import Path
from datetime import datetime, timezone, timedelta

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.data_store import get_res_path

from .api import fetch_pool_list
from .pool_types import PoolItem, GachaPool, RawPoolFields
from .xwuid_bridge import char_name_to_id, parse_waves_pool, weapon_name_to_id

CONFIG_DIR = Path(__file__).parent / "config"

POOL_DATA_DIR = get_res_path() / "WavesGachaSim"
POOL_DATA_DIR.mkdir(parents=True, exist_ok=True)
POOL_CACHE_FILE = POOL_DATA_DIR / "cached_pools.json"
POOL_PIC_CACHE_DIR = POOL_DATA_DIR / "pool_pics"
POOL_PIC_CACHE_DIR.mkdir(parents=True, exist_ok=True)

STANDARD_5STAR_CHARACTERS = ["鉴心", "卡卡罗", "维里奈", "凌阳", "安可"]

_BEIJING_TZ = timezone(timedelta(hours=8))


def _beijing_now() -> datetime:
    """API 卡池上下架时间按北京时间（UTC+8）解释，不受服务器本地时区影响"""
    return datetime.now(_BEIJING_TZ).replace(tzinfo=None)


def get_active_limited_pools(pools: List[GachaPool]) -> List[GachaPool]:
    """从卡池列表中筛出当前未过期的限定角色/武器池（当期卡池）"""
    now = _beijing_now()
    result: List[GachaPool] = []
    for p in pools:
        if p["type"] not in ("limited_char", "limited_weapon"):
            continue
        end_str = p.get("endTime", "")
        if end_str:
            try:
                if now > datetime.strptime(end_str, "%Y-%m-%d %H:%M:%S"):
                    continue
            except ValueError:
                pass
        result.append(p)
    return result


def _as_str_dict(obj: object) -> Optional[Dict[str, object]]:
    if not isinstance(obj, dict):
        return None
    out: Dict[str, object] = {}
    for k, v in obj.items():
        if isinstance(k, str):
            out[k] = v
    return out


def _str_field(d: Dict[str, object], key: str) -> str:
    v = d.get(key)
    return v if isinstance(v, str) else ""


def _str_list_field(d: Dict[str, object], key: str) -> List[str]:
    v = d.get(key)
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, str)]


def _parse_pool_items(obj: object) -> List[PoolItem]:
    if not isinstance(obj, list):
        return []
    out: List[PoolItem] = []
    for item in obj:
        d = _as_str_dict(item)
        if d is None:
            continue
        name = _str_field(d, "name")
        if not name:
            continue
        out.append(
            {
                "name": name,
                "type": _str_field(d, "type") or "character",
                "resource_id": _str_field(d, "resource_id"),
            }
        )
    return out


def _parse_cached_pool(obj: object) -> Optional[GachaPool]:
    d = _as_str_dict(obj)
    if d is None:
        return None
    pool_id = _str_field(d, "id")
    name = _str_field(d, "name")
    ptype = _str_field(d, "type")
    up_d = _as_str_dict(d.get("up"))
    if not pool_id or not name or not ptype or up_d is None:
        return None
    pool: GachaPool = {
        "id": pool_id,
        "name": name,
        "type": ptype,
        "up": {
            "5star": _parse_pool_items(up_d.get("5star")),
            "4star": _parse_pool_items(up_d.get("4star")),
        },
        "standard5star": _parse_pool_items(d.get("standard5star")),
        "standard4star": _parse_pool_items(d.get("standard4star")),
        "3star_weapons": _str_list_field(d, "3star_weapons"),
    }
    start_time = _str_field(d, "startTime")
    end_time = _str_field(d, "endTime")
    pic = _str_field(d, "pic")
    if start_time:
        pool["startTime"] = start_time
    if end_time:
        pool["endTime"] = end_time
    if pic:
        pool["pic"] = pic
    return pool


def _normalize_standard_pools(obj: object) -> Dict[str, Dict[str, List[str]]]:
    root = _as_str_dict(obj)
    if root is None:
        return {}
    result: Dict[str, Dict[str, List[str]]] = {}
    for group_key, group_val in root.items():
        sub = _as_str_dict(group_val)
        if sub is None:
            continue
        fields: Dict[str, List[str]] = {}
        for fkey in ("5star", "4star_characters", "4star_weapons"):
            fields[fkey] = _str_list_field(sub, fkey)
        result[group_key] = fields
    return result


def _parse_api_pool_fields(raw: Dict[str, object]) -> Optional[RawPoolFields]:
    wp_fields = parse_waves_pool(raw)
    if wp_fields is not None:
        return wp_fields

    pool_type_raw = _str_field(raw, "pool_type")
    if pool_type_raw not in ("角色活动唤取", "角色联动唤取", "武器活动唤取", "武器联动唤取"):
        return None
    return RawPoolFields(
        pool_type=pool_type_raw,
        five_ids=_str_list_field(raw, "five_star_ids"),
        five_names=_str_list_field(raw, "five_star_names"),
        four_ids=_str_list_field(raw, "four_star_ids"),
        four_names=_str_list_field(raw, "four_star_names"),
        name=_str_field(raw, "name"),
        title=_str_field(raw, "title"),
        start_time=_str_field(raw, "start_time"),
        end_time=_str_field(raw, "end_time"),
        pic=_str_field(raw, "pic"),
    )


class PoolManager:
    """卡池管理器"""

    def __init__(self) -> None:
        self._standard_pools: Optional[Dict[str, Dict[str, List[str]]]] = None
        self._weapons_3star: Optional[List[str]] = None
        self._cached_limited_pools: Optional[List[GachaPool]] = None
        self._cache_date: str = ""
        self._fetch_lock: Optional[asyncio.Lock] = None
        self._load_pool_cache()

    def _get_fetch_lock(self) -> asyncio.Lock:
        if self._fetch_lock is None:
            self._fetch_lock = asyncio.Lock()
        return self._fetch_lock

    def _load_pool_cache(self) -> None:
        """从本地 JSON 文件加载卡池缓存（逐条校验结构）"""
        if POOL_CACHE_FILE.exists():
            try:
                with open(POOL_CACHE_FILE, "r", encoding="utf-8") as f:
                    raw: object = json.load(f)
                d = _as_str_dict(raw)
                raw_pools = d.get("pools") if d is not None else None
                items = raw_pools if isinstance(raw_pools, list) else []
                pools: List[GachaPool] = []
                for item in items:
                    p = _parse_cached_pool(item)
                    if p is not None:
                        pools.append(p)
                self._cached_limited_pools = pools
                date_val = d.get("date", "") if d is not None else ""
                self._cache_date = date_val if isinstance(date_val, str) else ""
                logger.info(f"[模拟抽卡] 从本地缓存加载 {len(pools)} 个卡池 (缓存日期: {self._cache_date})")
            except (OSError, ValueError) as e:
                logger.warning(f"[模拟抽卡] 加载本地卡池缓存失败: {e}")

    @to_thread
    def _save_pool_cache(self) -> None:
        """将卡池数据原子写入缓存文件（在线程池执行序列化与磁盘 I/O）"""
        if self._cached_limited_pools is not None:
            tmp_file = POOL_CACHE_FILE.with_name(f"{POOL_CACHE_FILE.name}.{uuid.uuid4().hex[:8]}.tmp")
            try:
                data = {
                    "date": self._cache_date,
                    "pools": self._cached_limited_pools,
                }
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp_file, POOL_CACHE_FILE)
                logger.info(f"[模拟抽卡] 卡池数据已保存到 {POOL_CACHE_FILE}")
            except OSError as e:
                logger.warning(f"[模拟抽卡] 保存卡池缓存失败: {e}")
            finally:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass

    def _load_standard_pools(self) -> Dict[str, Dict[str, List[str]]]:
        if self._standard_pools is None:
            fp = CONFIG_DIR / "standard_pools.json"
            if fp.exists():
                with open(fp, "r", encoding="utf-8") as f:
                    self._standard_pools = _normalize_standard_pools(json.load(f))
            else:
                self._standard_pools = {}
        return self._standard_pools

    def _load_3star_weapons(self) -> List[str]:
        if self._weapons_3star is None:
            fp = CONFIG_DIR / "weapons_3star.json"
            if fp.exists():
                with open(fp, "r", encoding="utf-8") as f:
                    data: object = json.load(f)
                self._weapons_3star = [x for x in data if isinstance(x, str)] if isinstance(data, list) else []
            else:
                self._weapons_3star = []
        return self._weapons_3star

    def get_3star_weapons(self) -> List[str]:
        return self._load_3star_weapons()

    async def fetch_current_pools(self, force: bool = False) -> List[GachaPool]:
        """从 API 获取当期卡池并缓存一天；空结果或接口失败保留旧缓存"""
        today = _beijing_now().strftime("%Y-%m-%d")

        if not force and self._cached_limited_pools is not None and self._cache_date == today:
            return self._cached_limited_pools

        async with self._get_fetch_lock():
            if not force and self._cached_limited_pools is not None and self._cache_date == today:
                return self._cached_limited_pools

            api_pools = await fetch_pool_list()
            if api_pools is None:
                return self._cached_limited_pools or []

            pools: List[GachaPool] = []
            weapons_3star = self._load_3star_weapons()

            def _find_fallback_pic(name: str, ptype: str) -> str:
                if not self._cached_limited_pools:
                    return ""
                for old_pool in self._cached_limited_pools:
                    if old_pool["type"] != ptype:
                        continue
                    for item in old_pool["up"]["5star"]:
                        if item["name"] == name:
                            return old_pool.get("pic", "")
                return ""

            for raw in api_pools:
                fields = _parse_api_pool_fields(raw)
                if fields is None:
                    continue

                if fields.pool_type in ("角色活动唤取", "角色联动唤取"):
                    ptype = "limited_char"
                elif fields.pool_type in ("武器活动唤取", "武器联动唤取"):
                    ptype = "limited_weapon"
                else:
                    continue

                up5: List[PoolItem] = []
                for fid, fname in zip(fields.five_ids, fields.five_names):
                    item_type = "weapon" if ptype == "limited_weapon" else "character"
                    up5.append({"name": fname, "type": item_type, "resource_id": fid})

                up4: List[PoolItem] = []
                for fid, fname in zip(fields.four_ids, fields.four_names):
                    item_type = "weapon" if fid.startswith("2") else "character"
                    up4.append({"name": fname, "type": item_type, "resource_id": fid})

                std5: List[PoolItem] = []
                if ptype == "limited_char":
                    for name in STANDARD_5STAR_CHARACTERS:
                        std5.append({"name": name, "type": "character", "resource_id": char_name_to_id(name)})

                sp = self._load_standard_pools().get("character" if ptype == "limited_char" else "weapon", {})
                std4: List[PoolItem] = []
                for n in sp.get("4star_characters", []):
                    std4.append({"name": n, "type": "character", "resource_id": char_name_to_id(n)})
                for n in sp.get("4star_weapons", []):
                    std4.append({"name": n, "type": "weapon", "resource_id": weapon_name_to_id(n)})

                display_name = fields.name
                if not display_name and fields.five_names:
                    display_name = "、".join(fields.five_names)

                pool_id = f"{ptype}_{display_name or fields.title}"

                pic = fields.pic
                if not pic:
                    for item in up5:
                        pic = _find_fallback_pic(item["name"], ptype)
                        if pic:
                            break

                pool_dict: GachaPool = {
                    "id": pool_id,
                    "name": f"{display_name} · {fields.title}" if display_name else fields.title,
                    "type": ptype,
                    "startTime": fields.start_time,
                    "endTime": fields.end_time,
                    "up": {"5star": up5, "4star": up4},
                    "standard5star": std5,
                    "standard4star": std4,
                    "3star_weapons": weapons_3star,
                    "pic": pic,
                }
                pools.append(pool_dict)

            if not pools and self._cached_limited_pools:
                logger.warning("[模拟抽卡] API 返回空卡池列表，保留本地已有缓存，不覆盖缓存日期")
                return self._cached_limited_pools

            self._cached_limited_pools = pools
            self._cache_date = today
            await self._save_pool_cache()
            logger.info(f"[模拟抽卡] 获取到 {len(pools)} 个限定卡池")
            await self._prefetch_current_covers(pools)
            return pools

    async def _prefetch_current_covers(self, pools: List[GachaPool]) -> None:
        """卡池更新后预拉当期封面转 webp（已缓存的跳过，异常不影响卡池更新）"""
        try:
            from .draw_gacha_result import prefetch_pool_covers

            active = get_active_limited_pools(pools)
            urls = [p.get("pic", "") for p in active]
            urls = [u for u in urls if u]
            if urls:
                await prefetch_pool_covers(urls)
        except Exception as e:
            logger.warning(f"[模拟抽卡] 当期封面预缓存异常（不影响卡池更新）: {e}")

    async def get_current_limited_char_pools(self) -> List[GachaPool]:
        pools = await self.fetch_current_pools()
        now = _beijing_now()
        result: List[GachaPool] = []
        for p in pools:
            if p["type"] != "limited_char":
                continue
            end_str = p.get("endTime", "")
            if end_str:
                try:
                    end = datetime.strptime(end_str, "%Y-%m-%d %H:%M:%S")
                    if now > end:
                        continue
                except ValueError:
                    pass
            result.append(p)
        return result

    async def get_current_limited_weapon_pools(self) -> List[GachaPool]:
        pools = await self.fetch_current_pools()
        now = _beijing_now()
        result: List[GachaPool] = []
        for p in pools:
            if p["type"] != "limited_weapon":
                continue
            end_str = p.get("endTime", "")
            if end_str:
                try:
                    end = datetime.strptime(end_str, "%Y-%m-%d %H:%M:%S")
                    if now > end:
                        continue
                except ValueError:
                    pass
            result.append(p)
        return result

    def get_standard_char_pool(self) -> GachaPool:
        sp = self._load_standard_pools().get("character", {})
        std5: List[PoolItem] = [
            {"name": n, "type": "character", "resource_id": char_name_to_id(n)} for n in sp.get("5star", [])
        ]
        std4_c: List[PoolItem] = [
            {"name": n, "type": "character", "resource_id": char_name_to_id(n)} for n in sp.get("4star_characters", [])
        ]
        std4_w: List[PoolItem] = [
            {"name": n, "type": "weapon", "resource_id": weapon_name_to_id(n)} for n in sp.get("4star_weapons", [])
        ]

        return {
            "id": "standard_char",
            "name": "常规唤取（角色）",
            "type": "standard_char",
            "up": {"5star": [], "4star": []},
            "standard5star": std5,
            "standard4star": std4_c + std4_w,
            "3star_weapons": self._load_3star_weapons(),
        }

    def get_standard_weapon_pool(self) -> GachaPool:
        sp = self._load_standard_pools().get("weapon", {})
        std5: List[PoolItem] = [
            {"name": n, "type": "weapon", "resource_id": weapon_name_to_id(n)} for n in sp.get("5star", [])
        ]
        std4_w: List[PoolItem] = [
            {"name": n, "type": "weapon", "resource_id": weapon_name_to_id(n)} for n in sp.get("4star_weapons", [])
        ]
        std4_c: List[PoolItem] = [
            {"name": n, "type": "character", "resource_id": char_name_to_id(n)} for n in sp.get("4star_characters", [])
        ]

        return {
            "id": "standard_weapon",
            "name": "常规唤取（武器）",
            "type": "standard_weapon",
            "up": {"5star": [], "4star": []},
            "standard5star": std5,
            "standard4star": std4_w + std4_c,
            "3star_weapons": self._load_3star_weapons(),
        }

    async def get_limited_char_pools(self) -> List[GachaPool]:
        return await self.get_current_limited_char_pools()

    async def get_limited_weapon_pools(self) -> List[GachaPool]:
        return await self.get_current_limited_weapon_pools()


pool_manager = PoolManager()
