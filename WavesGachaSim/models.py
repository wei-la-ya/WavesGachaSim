"""鸣潮抽卡模拟器 - 数据库模型"""

import uuid
from typing import Optional
from datetime import date

from sqlmodel import Field, SQLModel, col, select
from sqlalchemy import Index, UniqueConstraint, and_, delete, update, inspect as sa_inspect
from sqlalchemy.engine import Connection, CursorResult
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from gsuid_core.logger import logger
from gsuid_core.server import on_core_start_before
from gsuid_core.webconsole.mount_app import PageSchema, GsAdminModel, site
from gsuid_core.utils.database.base_models import BaseIDModel, with_session, with_read_session


@on_core_start_before(priority=-96)
async def _migrate_legacy_tablenames() -> None:
    """在 create_all(-90) 前把旧驼峰表改为小写自动表名（幂等，不删任何数据）"""
    from gsuid_core.utils.database import base_models as db_base

    engine = db_base.engine
    if not isinstance(engine, AsyncEngine):
        return

    # 只迁移仍在使用的 4 张表；已下线的 GachaSimRecord 历史表保留原样
    pairs = [
        (GachaSimPity.__name__, GachaSimPity.__name__.lower()),
        (GachaSimPool.__name__, GachaSimPool.__name__.lower()),
        (GachaSimDaily.__name__, GachaSimDaily.__name__.lower()),
        (GachaSimSignature.__name__, GachaSimSignature.__name__.lower()),
    ]

    def _rename_sync(conn: Connection) -> None:
        tables = set(sa_inspect(conn).get_table_names())
        preparer = conn.dialect.identifier_preparer
        for old_name, new_name in pairs:
            if old_name == new_name or new_name in tables or old_name not in tables:
                continue
            # SQLite/MySQL 表名不区分大小写，直接大小写改名会报同名已存在；经唯一临时名两步改
            tmp_name = f"_wgs_tmp_{new_name}_{uuid.uuid4().hex[:8]}"
            conn.exec_driver_sql(f"ALTER TABLE {preparer.quote(old_name)} RENAME TO {preparer.quote(tmp_name)}")
            conn.exec_driver_sql(f"ALTER TABLE {preparer.quote(tmp_name)} RENAME TO {preparer.quote(new_name)}")
            tables.discard(old_name)
            tables.add(new_name)
            logger.info(f"[模拟抽卡] 表名迁移完成: {old_name} -> {new_name}")

    async with engine.begin() as conn:
        await conn.run_sync(_rename_sync)


class GachaSimPity(BaseIDModel, table=True):
    """保底数据表"""

    __table_args__ = {"extend_existing": True}

    user_id: str = Field(title="用户ID")
    bot_id: str = Field(default="", title="平台")
    pool_type: str = Field(title="卡池类型")
    current_count: int = Field(default=0, title="当前5星计数")
    pity4: int = Field(default=0, title="当前4星计数")
    guaranteed5: bool = Field(default=False, title="5星大保底")
    guaranteed4: bool = Field(default=False, title="4星大保底")
    total_count: int = Field(default=0, title="总抽数")

    @classmethod
    @with_read_session
    async def get_pity(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
    ) -> Optional["GachaSimPity"]:
        """获取保底数据，不存在则返回 None"""
        stmt = select(cls).where(
            and_(
                col(cls.user_id) == user_id,
                col(cls.pool_type) == pool_type,
            )
        )
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    @with_session
    async def save_pity(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
        current_count: int,
        pity4: int,
        guaranteed5: bool,
        guaranteed4: bool,
        total_count: int,
    ) -> None:
        """保存保底数据"""
        stmt = (
            update(cls)
            .where(and_(col(cls.user_id) == user_id, col(cls.pool_type) == pool_type))
            .values(
                current_count=current_count,
                pity4=pity4,
                guaranteed5=guaranteed5,
                guaranteed4=guaranteed4,
                total_count=total_count,
            )
        )
        result = await session.execute(stmt)
        updated = result.rowcount if isinstance(result, CursorResult) else 0

        if updated == 0:
            session.add(
                cls(
                    user_id=user_id,
                    pool_type=pool_type,
                    current_count=current_count,
                    pity4=pity4,
                    guaranteed5=guaranteed5,
                    guaranteed4=guaranteed4,
                    total_count=total_count,
                )
            )


class GachaSimPool(BaseIDModel, table=True):
    """卡池选择表"""

    __table_args__ = (UniqueConstraint("user_id", "pool_type"), {"extend_existing": True})

    user_id: str = Field(title="用户ID")
    bot_id: str = Field(default="", title="平台")
    pool_type: str = Field(title="卡池类型")
    selected_pool_id: str = Field(default="", title="选中的卡池ID")

    @classmethod
    @with_read_session
    async def get_selected(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
    ) -> Optional[str]:
        """获取用户选择的卡池ID"""
        stmt = select(cls).where(and_(col(cls.user_id) == user_id, col(cls.pool_type) == pool_type))
        result = await session.execute(stmt)
        record = result.scalars().first()
        return record.selected_pool_id if record else None

    @classmethod
    @with_session
    async def set_selected(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
        pool_id: str,
    ) -> None:
        """设置用户选择的卡池"""
        stmt = (
            update(cls)
            .where(and_(col(cls.user_id) == user_id, col(cls.pool_type) == pool_type))
            .values(selected_pool_id=pool_id)
        )
        result = await session.execute(stmt)
        updated = result.rowcount if isinstance(result, CursorResult) else 0

        if updated == 0:
            session.add(
                cls(
                    user_id=user_id,
                    pool_type=pool_type,
                    selected_pool_id=pool_id,
                )
            )


class GachaSimDaily(BaseIDModel, table=True):
    """每日计数表"""

    __table_args__ = {"extend_existing": True}

    user_id: str = Field(title="用户ID")
    pool_type: str = Field(title="卡池类型")
    date: str = Field(title="日期")
    count: int = Field(default=0, title="抽卡次数")

    @classmethod
    def _today(cls) -> str:
        """获取今天的日期字符串"""
        return date.today().strftime("%Y-%m-%d")

    @classmethod
    @with_read_session
    async def get_daily_count(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
    ) -> int:
        """获取今日已抽次数"""
        stmt = select(cls).where(
            and_(
                col(cls.user_id) == user_id,
                col(cls.pool_type) == pool_type,
                col(cls.date) == cls._today(),
            )
        )
        result = await session.execute(stmt)
        record = result.scalars().first()
        return record.count if record else 0

    @classmethod
    @with_session
    async def add_daily_count(
        cls,
        session: AsyncSession,
        user_id: str,
        pool_type: str,
        count: int,
    ) -> None:
        """增加每日次数"""
        stmt = (
            update(cls)
            .where(
                and_(
                    col(cls.user_id) == user_id,
                    col(cls.pool_type) == pool_type,
                    col(cls.date) == cls._today(),
                )
            )
            .values(count=col(cls.count) + count)
        )
        result = await session.execute(stmt)
        updated = result.rowcount if isinstance(result, CursorResult) else 0

        if updated == 0:
            session.add(
                cls(
                    user_id=user_id,
                    pool_type=pool_type,
                    date=cls._today(),
                    count=count,
                )
            )

    @classmethod
    @with_session
    async def delete_before(cls, session: AsyncSession, cutoff: str) -> int:
        """删除早于 cutoff（YYYY-MM-DD）的历史每日计数行"""
        result = await session.execute(delete(cls).where(col(cls.date) < cutoff))
        return result.rowcount if isinstance(result, CursorResult) else 0


class GachaSimSignature(BaseIDModel, table=True):
    """用户特征码表"""

    __table_args__ = (UniqueConstraint("signature_code"), {"extend_existing": True})

    user_id: str = Field(title="用户ID")
    bot_id: str = Field(default="", title="平台")
    signature_code: str = Field(title="9位数字特征码")

    @classmethod
    @with_read_session
    async def get_signature(
        cls,
        session: AsyncSession,
        user_id: str,
    ) -> Optional[str]:
        """获取用户特征码"""
        stmt = select(cls).where(col(cls.user_id) == user_id)
        result = await session.execute(stmt)
        record = result.scalars().first()
        return record.signature_code if record else None

    @classmethod
    @with_session
    async def set_signature(
        cls,
        session: AsyncSession,
        user_id: str,
        code: str,
    ) -> None:
        """设置/更新用户特征码"""
        stmt = update(cls).where(col(cls.user_id) == user_id).values(signature_code=code)
        result = await session.execute(stmt)
        updated = result.rowcount if isinstance(result, CursorResult) else 0

        if updated == 0:
            session.add(cls(user_id=user_id, signature_code=code))

    @classmethod
    @with_read_session
    async def check_code_exists(
        cls,
        session: AsyncSession,
        code: str,
    ) -> bool:
        """检查特征码是否已被使用"""
        stmt = select(cls).where(col(cls.signature_code) == code)
        result = await session.execute(stmt)
        return result.scalars().first() is not None


_QUERY_INDEX_SPECS = (
    ("gachasimpity", "ix_gachasimpity_user_pool", ("user_id", "pool_type")),
    ("gachasimpool", "ix_gachasimpool_user_pool", ("user_id", "pool_type")),
    ("gachasimdaily", "ix_gachasimdaily_user_pool_date", ("user_id", "pool_type", "date")),
    ("gachasimsignature", "ix_gachasimsignature_user_id", ("user_id",)),
)


def _string_tuple(raw: object) -> Optional[tuple[str, ...]]:
    if not isinstance(raw, list) or not raw:
        return None
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            return None
        out.append(item)
    return tuple(out)


@on_core_start_before(priority=-85)
async def _ensure_query_indexes() -> None:
    """在 create_all(-90) 后补齐查询索引；按列组判重，存量表与热重载均幂等"""
    from gsuid_core.utils.database import base_models as db_base

    engine = db_base.engine
    if not isinstance(engine, AsyncEngine):
        return

    def _create_indexes_sync(conn: Connection) -> None:
        insp = sa_inspect(conn)
        table_names = set(insp.get_table_names())
        for table_name, index_name, columns in _QUERY_INDEX_SPECS:
            if table_name not in table_names:
                continue
            covered: set[tuple[str, ...]] = set()
            for row in insp.get_indexes(table_name):
                cols = _string_tuple(row.get("column_names"))
                if cols:
                    covered.add(cols)
            for uc in insp.get_unique_constraints(table_name):
                cols = _string_tuple(uc.get("column_names"))
                if cols:
                    covered.add(cols)
            if columns in covered:
                continue
            table = SQLModel.metadata.tables.get(table_name)
            if table is None:
                continue
            idx = Index(index_name, *(table.c[c] for c in columns))
            idx.create(bind=conn, checkfirst=True)
            logger.info(f"[模拟抽卡] 已补建索引 {index_name} ON {table_name}")

    async with engine.begin() as conn:
        await conn.run_sync(_create_indexes_sync)


@site.register_admin
class GachaSimPityAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="模拟抽卡-保底数据", icon="fa fa-diamond")
    model = GachaSimPity


@site.register_admin
class GachaSimPoolAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="模拟抽卡-卡池选择", icon="fa fa-exchange")
    model = GachaSimPool


@site.register_admin
class GachaSimDailyAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="模拟抽卡-每日统计", icon="fa fa-calendar")
    model = GachaSimDaily


@site.register_admin
class GachaSimSignatureAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="模拟抽卡-特征码", icon="fa fa-qrcode")
    model = GachaSimSignature
