"""鸣潮抽卡模拟器 - 共享数据结构类型"""

from typing import List, TypedDict, NotRequired
from dataclasses import dataclass


@dataclass(frozen=True)
class RawPoolFields:
    pool_type: str
    five_ids: List[str]
    five_names: List[str]
    four_ids: List[str]
    four_names: List[str]
    name: str
    title: str
    start_time: str
    end_time: str
    pic: str


PoolItem = TypedDict("PoolItem", {"name": str, "type": str, "resource_id": str})

PoolUp = TypedDict("PoolUp", {"5star": List[PoolItem], "4star": List[PoolItem]})

GachaPool = TypedDict(
    "GachaPool",
    {
        "id": str,
        "name": str,
        "type": str,
        "up": PoolUp,
        "standard5star": List[PoolItem],
        "standard4star": List[PoolItem],
        "3star_weapons": List[str],
        "startTime": NotRequired[str],
        "endTime": NotRequired[str],
        "pic": NotRequired[str],
    },
)

DrawItem = TypedDict(
    "DrawItem",
    {
        "star": int,
        "name": str,
        "is_up": bool,
        "type": str,
        "resource_id": str,
        "pity_count": NotRequired[int],
    },
)
