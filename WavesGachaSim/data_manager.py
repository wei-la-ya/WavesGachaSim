"""鸣潮抽卡模拟器 - 数据管理"""

import random
import asyncio
from typing import Optional
from datetime import date, timedelta

from sqlalchemy.exc import IntegrityError

from gsuid_core.logger import logger

from .models import GachaSimPity, GachaSimPool, GachaSimDaily, GachaSimSignature
from .gacha_service import PityData


class DataManager:
    """数据管理器 - 封装数据库操作"""

    def __init__(self) -> None:
        # 跨用户共享的特征码写入锁，串行化「查重 + 写入」临界区，防两人并发绑同码
        self.signature_lock: asyncio.Lock = asyncio.Lock()

    async def get_pity_data(self, user_id: str, pool_type: str) -> PityData:
        """获取保底数据"""
        pity = await GachaSimPity.get_pity(user_id, pool_type)
        if pity:
            return PityData(
                current_count=pity.current_count,
                pity4=pity.pity4,
                guaranteed5=pity.guaranteed5,
                guaranteed4=pity.guaranteed4,
                total_count=pity.total_count,
            )
        return PityData(
            current_count=0,
            pity4=0,
            guaranteed5=False,
            guaranteed4=False,
            total_count=0,
        )

    async def save_pity_data(self, user_id: str, pool_type: str, pity_data: PityData) -> None:
        """保存保底数据"""
        await GachaSimPity.save_pity(
            user_id,
            pool_type,
            pity_data["current_count"],
            pity_data["pity4"],
            pity_data["guaranteed5"],
            pity_data["guaranteed4"],
            pity_data["total_count"],
        )

    async def get_daily_count(self, user_id: str, pool_type: str) -> int:
        return await GachaSimDaily.get_daily_count(user_id, pool_type)

    async def add_daily_count(self, user_id: str, pool_type: str, count: int) -> None:
        await GachaSimDaily.add_daily_count(user_id, pool_type, count)

    async def cleanup_old_daily_counts(self, retention_days: int = 7) -> int:
        """清理保留天数之前的每日计数行，返回删除行数"""
        cutoff = (date.today() - timedelta(days=retention_days)).strftime("%Y-%m-%d")
        return await GachaSimDaily.delete_before(cutoff)

    async def get_selected_pool(self, user_id: str, pool_type: str) -> Optional[str]:
        return await GachaSimPool.get_selected(user_id, pool_type)

    async def set_selected_pool(self, user_id: str, pool_type: str, pool_id: str) -> None:
        await GachaSimPool.set_selected(user_id, pool_type, pool_id)

    async def get_signature(self, user_id: str) -> Optional[str]:
        """获取用户特征码"""
        return await GachaSimSignature.get_signature(user_id)

    async def set_signature(self, user_id: str, code: str) -> None:
        """设置用户特征码"""
        await GachaSimSignature.set_signature(user_id, code)

    async def check_code_exists(self, code: str) -> bool:
        """检查特征码是否已存在"""
        return await GachaSimSignature.check_code_exists(code)

    async def generate_signature(self, user_id: str) -> str:
        """生成随机9位特征码（100000000~999999999），查重后绑定返回"""
        max_attempts = 100
        async with self.signature_lock:
            for _ in range(max_attempts):
                code = str(random.randint(100000000, 999999999))
                if await self.check_code_exists(code):
                    continue
                try:
                    await self.set_signature(user_id, code)
                except IntegrityError:
                    continue
                logger.info(f"[模拟抽卡] 用户 {user_id} 生成特征码: {code}")
                return code
        raise ValueError("无法生成唯一的特征码")


data_manager = DataManager()
