"""鸣潮抽卡模拟器 - 共享数据结构类型"""

from typing import List, TypedDict, NotRequired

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
