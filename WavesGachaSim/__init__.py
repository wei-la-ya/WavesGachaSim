"""鸣潮抽卡模拟器 - 命令注册"""

import asyncio
import weakref
from types import TracebackType
from typing import Optional
from contextlib import suppress

from sqlalchemy.exc import IntegrityError

from gsuid_core.sv import Plugins
from gsuid_core.server import on_core_start, on_core_shutdown

Plugins(name="WavesGachaSim", force_prefix=["ww"], allow_empty_prefix=False)

from gsuid_core.sv import SV, get_plugin_available_prefix  # noqa: E402
from gsuid_core.bot import Bot  # noqa: E402
from gsuid_core.logger import logger  # noqa: E402
from gsuid_core.models import Event  # noqa: E402
from gsuid_core.segment import MessageSegment  # noqa: E402
from gsuid_core.message_models import Button  # noqa: E402
from gsuid_core.utils.plugins_config.models import GsStrConfig  # noqa: E402

from .gacha_help import sync_sub_help, clear_sub_help  # noqa: E402
from .pool_types import DrawItem, GachaPool  # noqa: E402
from .data_manager import data_manager  # noqa: E402
from .pool_manager import pool_manager, get_active_limited_pools  # noqa: E402
from .xwuid_bridge import get_bound_game_uid  # noqa: E402
from .gacha_service import gacha_service  # noqa: E402
from .gacha_sim_config import GachaSimConfig  # noqa: E402
from .draw_gacha_result import (  # noqa: E402
    format_text_result,
    render_pool_select,
    render_gacha_result,
)
from .gacha_help.get_help import get_help  # noqa: E402


class GachaSimButton(Button):
    prefix = get_plugin_available_prefix("WavesGachaSim")


def _pool_short_name(pool: GachaPool) -> str:
    up5 = pool["up"]["5star"]
    if up5 and up5[0]["name"]:
        return up5[0]["name"]
    return pool.get("name", "未知").split(" · ")[0].strip() or "未知"


def _build_switch_pool_buttons(char_pools: list[GachaPool], weapon_pools: list[GachaPool]) -> list[GachaSimButton]:
    # 按钮文字只显示卡池名，命令里的编号仍与选池图一致（角色池从 1 起，武器池独立从 1 起）
    buttons: list[GachaSimButton] = []
    for idx, pool in enumerate(char_pools, 1):
        buttons.append(GachaSimButton(_pool_short_name(pool), f"切换卡池 {idx}"))
    for idx, pool in enumerate(weapon_pools, 1):
        buttons.append(GachaSimButton(_pool_short_name(pool), f"切换武器卡池 {idx}"))
    return buttons


sv_gacha = SV("模拟抽卡V2", priority=1)
sv_gacha_admin = SV("模拟抽卡V2管理", priority=1, pm=0)


@sv_gacha.on_fullmatch(("模拟抽卡帮助",), block=True)
async def send_gacha_help(bot: Bot, ev: Event) -> None:
    """发送图片版帮助"""
    await bot.send_option(await get_help(ev.user_pm), [], at_sender=bool(ev.group_id))


# 弱值字典：无等待中的锁在上下文退出后可被回收，避免按用户数只增不减
_user_locks: weakref.WeakValueDictionary[str, asyncio.BoundedSemaphore] = weakref.WeakValueDictionary()


def _get_user_lock(uid: str) -> asyncio.BoundedSemaphore:
    """获取用户的信号量；返回前由局部强引用持有，避免 WeakValueDictionary 对象即插即回收"""
    sem = _user_locks.get(uid)
    if sem is None:
        sem = asyncio.BoundedSemaphore(1)
        _user_locks[uid] = sem
    return sem


class _UserLockContext:
    """用户锁上下文管理器"""

    def __init__(self, uid: str):
        self.uid = uid
        self.sem = _get_user_lock(uid)

    async def __aenter__(self) -> asyncio.BoundedSemaphore:
        await self.sem.acquire()
        return self.sem

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.sem.release()


async def _check_daily_limit(
    bot: Bot,
    ev: Event,
    pool_type: str,
    count: int,
) -> bool:
    """
    检查每日抽卡限制。

    Returns:
        True: 通过检查，可以继续抽卡
        False: 已达上限或功能关闭，消息已发送，不可以继续
    """
    # 检查功能总开关
    if not GachaSimConfig.get_config("GachaSimEnabled").data:
        at_sender = bool(ev.group_id)
        await bot.send("模拟抽卡功能已关闭", at_sender)
        return False

    uid = ev.user_id
    daily_limit = GachaSimConfig.get_config("GachaSimDailyLimit").data
    daily_count = await data_manager.get_daily_count(uid, pool_type)

    # 主人（pm=0）无限抽取
    master_unlimited = GachaSimConfig.get_config("GachaSimMasterUnlimited").data
    if master_unlimited and ev.user_pm is not None and ev.user_pm == 0:
        return True

    if daily_limit > 0 and daily_count + count > daily_limit:
        at_sender = bool(ev.group_id)
        remaining = max(0, daily_limit - daily_count)
        if pool_type == "limited_char" and count == 100:
            msg = f"百连需要{count}次抽取机会，你今日已抽{daily_count}次，上限{daily_limit}次"
        elif remaining <= 0:
            msg = f"今日该池已抽{daily_count}次，已达上限{daily_limit}次"
        else:
            msg = f"今日该池已抽{daily_count}次，再抽{count}次将超过上限{daily_limit}次"
        await bot.send(msg, at_sender)
        return False

    return True


async def _get_available_pools(pool_type: str) -> list[GachaPool]:
    """
    根据配置获取可用卡池列表。

    - 跟随接口 模式: 返回当期所有API卡池
    - 手动指定 模式: 返回管理员指定的卡池 + 当期UP卡池（去重）
    """
    await pool_manager.fetch_current_pools()

    pool_mode = GachaSimConfig.get_config("GachaSimPoolMode").data

    # 获取当期卡池
    if pool_type == "limited_char":
        current_pools = await pool_manager.get_limited_char_pools()
    elif pool_type == "limited_weapon":
        current_pools = await pool_manager.get_limited_weapon_pools()
    else:
        return []

    if pool_mode == "跟随接口":
        return current_pools

    # 手动指定 模式
    manual_names: list[str] = []
    for key in ("GachaSimManualPool1", "GachaSimManualPool2", "GachaSimManualPool3"):
        name = GachaSimConfig.get_config(key).data
        if isinstance(name, str) and name.strip():
            manual_names.append(name.strip())

    if not manual_names:
        # 没配置手动卡池，自动使用当期UP角色
        char_pools = current_pools if pool_type == "limited_char" else await pool_manager.get_limited_char_pools()
        for pool in char_pools:
            for item in pool["up"]["5star"]:
                if item["name"] not in manual_names:
                    manual_names.append(item["name"])
        if not manual_names:
            return current_pools

    # 根据角色名匹配卡池
    matched_pools: list[GachaPool] = []
    matched_ids: set[str] = set()

    if pool_type == "limited_char":
        # 角色池直接按配置的角色名匹配
        for pool in current_pools:
            up5_names = [item["name"] for item in pool["up"]["5star"]]
            for manual_name in manual_names:
                if manual_name in up5_names and pool["id"] not in matched_ids:
                    matched_pools.append(pool)
                    matched_ids.add(pool["id"])
    elif pool_type == "limited_weapon":
        # 武器池：通过角色卡池的时间范围匹配同期武器池
        # 先找到匹配的角色卡池时间
        char_pools = await pool_manager.get_limited_char_pools()
        matched_time_ranges: list[tuple[str, str]] = []
        for pool in char_pools:
            up5_names = [item["name"] for item in pool["up"]["5star"]]
            for manual_name in manual_names:
                if manual_name in up5_names:
                    matched_time_ranges.append((pool.get("startTime", ""), pool.get("endTime", "")))

        # 找同期的武器池
        for pool in current_pools:
            pool_start = pool.get("startTime", "")
            pool_end = pool.get("endTime", "")
            for start, end in matched_time_ranges:
                # 时间有重叠就认为是同期
                if pool_start == start or pool_end == end:
                    if pool["id"] not in matched_ids:
                        matched_pools.append(pool)
                        matched_ids.add(pool["id"])

    return matched_pools if matched_pools else current_pools


_pool_options_tasks: set[asyncio.Task[None]] = set()


async def _update_pool_options() -> None:
    """后台更新手动卡池下拉选项并补查当期封面 webp 缓存（不阻塞启动）"""
    from .draw_gacha_result import prefetch_pool_covers

    try:
        all_pools = await pool_manager.fetch_current_pools()
        active_pics = [p.get("pic", "") for p in get_active_limited_pools(all_pools)]
        await prefetch_pool_covers([u for u in active_pics if u])
        up_names = [""]
        for pool in all_pools:
            if pool.get("type") != "limited_char":
                continue
            for item in pool.get("up", {}).get("5star", []):
                name = item.get("name", "")
                if name and name not in up_names:
                    up_names.append(name)

        for key in ("GachaSimManualPool1", "GachaSimManualPool2", "GachaSimManualPool3"):
            targets = (GachaSimConfig.get_config(key), GachaSimConfig.config_list.get(key))
            for cfg in targets:
                if isinstance(cfg, GsStrConfig) and cfg.options != up_names:
                    cfg.options = up_names
    except Exception as e:
        logger.warning(f"[模拟抽卡] 更新手动卡池下拉选项失败: {e}")


@on_core_start
async def _on_start_update_pool_options() -> None:
    """Core 启动或插件热重载时后台更新下拉选项，避免外网请求阻塞启动"""
    task = asyncio.create_task(_update_pool_options())
    _pool_options_tasks.add(task)
    task.add_done_callback(_pool_options_tasks.discard)


@on_core_start
async def _on_start_cleanup_daily_counts() -> None:
    """启动或热重载后清理历史每日计数行，避免计数表无限增长"""
    try:
        deleted = await data_manager.cleanup_old_daily_counts()
        if deleted:
            logger.info(f"[模拟抽卡] 已清理 {deleted} 行历史每日计数")
    except Exception as e:
        logger.warning(f"[模拟抽卡] 清理历史每日计数失败: {e}")


async def _do_draw(
    bot: Bot,
    ev: Event,
    pool_type: str,
    count: int,
) -> None:
    """通用的抽卡处理函数"""
    uid = ev.user_id
    at_sender = bool(ev.group_id)

    # 同一用户加锁，限额检查放锁内避免连发并发绕过每日上限
    async with _UserLockContext(uid):
        if not await _check_daily_limit(bot, ev, pool_type, count):
            return

        # 获取卡池
        await pool_manager.fetch_current_pools()

        selected_pool_id = await data_manager.get_selected_pool(uid, pool_type)

        # 根据 pool_type 获取可用池子列表
        user_switch_all = GachaSimConfig.get_config("GachaSimUserSwitchAll").data
        available_pools: list[GachaPool] = []
        if pool_type == "limited_char":
            if user_switch_all:
                available_pools = await pool_manager.get_limited_char_pools()
            else:
                available_pools = await _get_available_pools("limited_char")
        elif pool_type == "limited_weapon":
            if user_switch_all:
                available_pools = await pool_manager.get_limited_weapon_pools()
            else:
                available_pools = await _get_available_pools("limited_weapon")
        elif pool_type == "standard_char":
            available_pools = [pool_manager.get_standard_char_pool()]
        elif pool_type == "standard_weapon":
            available_pools = [pool_manager.get_standard_weapon_pool()]

        if not available_pools:
            at_sender = True if ev.group_id else False
            await bot.send("当前没有可用的卡池，请稍后再试~", at_sender)
            return

        # 检查用户选择是否有效
        pool: Optional[GachaPool] = None
        if selected_pool_id:
            for p in available_pools:
                if p["id"] == selected_pool_id:
                    pool = p
                    break
            # 如果选择的卡池已过期或不在可用列表中，清除选择
            if not pool:
                await data_manager.set_selected_pool(uid, pool_type, "")
                selected_pool_id = ""

        # 多卡池时未选择 → 提示用户选择（图片渲染）
        if not pool and len(available_pools) > 1 and pool_type in ("limited_char", "limited_weapon"):
            # 按类型分开
            char_pools_show = [p for p in available_pools if p["type"] == "limited_char"]
            weapon_pools_show = [p for p in available_pools if p["type"] == "limited_weapon"]

            # 如果当前抽的是角色池，也顺便展示武器池
            if pool_type == "limited_char" and not weapon_pools_show:
                weapon_pools_show = await _get_available_pools("limited_weapon")
            elif pool_type == "limited_weapon" and not char_pools_show:
                char_pools_show = await _get_available_pools("limited_char")

            img = await render_pool_select(
                char_pools=char_pools_show,
                weapon_pools=weapon_pools_show,
                start_index=1,
                prefix=get_plugin_available_prefix("WavesGachaSim"),
            )
            pool_buttons = _build_switch_pool_buttons(char_pools_show, weapon_pools_show)

            if img:
                await bot.send_option(img, pool_buttons, at_sender=at_sender)
            else:
                # 回退文本（编号与对应切换命令的列表一致）
                prefix = get_plugin_available_prefix("WavesGachaSim")
                switch_cmd = f"{prefix}切换武器卡池" if pool_type == "limited_weapon" else f"{prefix}切换卡池"
                pool_list = "当前有多个卡池可选：\n\n"
                for i, p in enumerate(available_pools, 1):
                    up5_names = [item["name"] for item in p["up"]["5star"]]
                    pool_list += f"{i}. {p['name']} (UP: {'、'.join(up5_names)})\n"
                pool_list += f"\n请使用 `{switch_cmd} + 编号` 选择卡池后再抽卡~"
                await bot.send_option(pool_list, pool_buttons, at_sender=at_sender)
            return

        # 只有一个卡池时自动使用
        if not pool:
            pool = available_pools[0]

        if not pool:
            at_sender = True if ev.group_id else False
            msg = "未能获取到有效卡池，请稍后再试~"
            await bot.send(msg, at_sender)
            return

        # 获取保底数据
        pity_data = await data_manager.get_pity_data(uid, pool_type)

        # 执行抽卡
        results = gacha_service.perform_draw(
            pool,
            pity_data,
            pool_manager.get_3star_weapons(),
            count=count,
        )

        # 获取用户特征码（首次抽卡自动生成）
        signature_code = await data_manager.get_signature(uid)
        if not signature_code:
            signature_code = await data_manager.generate_signature(uid)

        # 渲染图片结果（右下角优先显示 XWUID 当前特征码，右上角显示累计抽数与出金抽数）
        display_uid = await get_bound_game_uid(uid, ev.bot_id)
        img = await render_gacha_result(
            results,
            pool["name"],
            signature_code=signature_code,
            draw_type=count,
            display_uid=display_uid,
            pity_after=int(pity_data["current_count"]),
        )

        # 保存保底与计数放在确定能出结果之后：渲染失败且关闭文本回退时不扣次、不存保底
        text_fallback = GachaSimConfig.get_config("GachaSimTextFallback").data
        if img:
            await data_manager.save_pity_data(uid, pool_type, pity_data)
            await data_manager.add_daily_count(uid, pool_type, count)
            await bot.send(MessageSegment.image(img), at_sender=at_sender)
        elif text_fallback:
            text_result = format_text_result(results, pool["name"], signature_code)
            await data_manager.save_pity_data(uid, pool_type, pity_data)
            await data_manager.add_daily_count(uid, pool_type, count)
            await bot.send(text_result, at_sender)
        else:
            await bot.send("图片渲染失败，本次未扣除抽卡次数", at_sender)


@sv_gacha.on_fullmatch(("抽卡",), block=True)
async def draw_limited_char_10(bot: Bot, ev: Event) -> None:
    """限定角色十连抽"""
    await _do_draw(bot, ev, "limited_char", 10)


@sv_gacha.on_fullmatch(("抽卡武器",), block=True)
async def draw_limited_weapon_10(bot: Bot, ev: Event) -> None:
    """限定武器十连抽"""
    await _do_draw(bot, ev, "limited_weapon", 10)


@sv_gacha.on_fullmatch(("抽卡常驻",), block=True)
async def draw_standard_char_10(bot: Bot, ev: Event) -> None:
    """常驻角色十连抽"""
    await _do_draw(bot, ev, "standard_char", 10)


@sv_gacha.on_fullmatch(("抽卡常驻武器",), block=True)
async def draw_standard_weapon_10(bot: Bot, ev: Event) -> None:
    """常驻武器十连抽"""
    await _do_draw(bot, ev, "standard_weapon", 10)


@sv_gacha.on_command(("切换卡池",), block=True)
async def switch_pool(bot: Bot, ev: Event) -> None:
    """切换角色卡池 - 无参数展示列表（角色+武器合并），有参数执行选择"""
    uid = ev.user_id
    user_input = ev.text.strip() if ev.text else ""
    prefix = get_plugin_available_prefix("WavesGachaSim")

    await pool_manager.fetch_current_pools()

    user_switch_all = GachaSimConfig.get_config("GachaSimUserSwitchAll").data
    if user_switch_all:
        limited_char_pools = await pool_manager.get_limited_char_pools()
        limited_weapon_pools = await pool_manager.get_limited_weapon_pools()
    else:
        limited_char_pools = await _get_available_pools("limited_char")
        limited_weapon_pools = await _get_available_pools("limited_weapon")

    at_sender = True if ev.group_id else False

    if not user_input:
        # 无参数 → 展示合并列表（角色+武器）
        if not limited_char_pools and not limited_weapon_pools:
            await bot.send("当前没有可用的卡池~", at_sender)
            return
        current_char = await data_manager.get_selected_pool(uid, "limited_char")
        current_weapon = await data_manager.get_selected_pool(uid, "limited_weapon")
        img = await render_pool_select(
            char_pools=limited_char_pools,
            weapon_pools=limited_weapon_pools,
            selected_char_id=current_char or "",
            selected_weapon_id=current_weapon or "",
            start_index=1,
            prefix=prefix,
        )
        pool_buttons = _build_switch_pool_buttons(limited_char_pools, limited_weapon_pools)
        if img:
            await bot.send_option(img, pool_buttons, at_sender=at_sender)
        else:
            pool_list_text = "**可选角色卡池列表：**\n\n"
            for i, p in enumerate(limited_char_pools, 1):
                pool_list_text += f"{i}. {p.get('name', '未知')}\n"
            pool_list_text += f"\n请回复 `{prefix}切换卡池 + 编号` 或 `{prefix}切换卡池 + 名称` 来选择角色卡池~"
            if current_char:
                for p in limited_char_pools:
                    if p.get("id") == current_char:
                        pool_list_text += f"\n\n**当前选择：** {p.get('name')}"
                        break
            if limited_weapon_pools:
                pool_list_text += "\n\n**可选武器卡池：**\n"
                for i, p in enumerate(limited_weapon_pools, 1):
                    pool_list_text += f"{i}. {p.get('name', '未知')}\n"
                pool_list_text += f"\n回复 `{prefix}切换武器卡池 + 编号` 选择武器池"
            await bot.send_option(pool_list_text, pool_buttons, at_sender=at_sender)
        return

    # 有参数 → 执行选择（角色池）
    selected_pool = None
    if user_input.isdigit():
        idx = int(user_input)
        if 1 <= idx <= len(limited_char_pools):
            selected_pool = limited_char_pools[idx - 1].get("id")
    else:
        for p in limited_char_pools:
            if user_input in p.get("name", ""):
                selected_pool = p.get("id")
                break
    if selected_pool:
        pool_name = ""
        for p in limited_char_pools:
            if p.get("id") == selected_pool:
                pool_name = p.get("name")
                break
        async with _UserLockContext(uid):
            await data_manager.set_selected_pool(uid, "limited_char", selected_pool)
        await bot.send_option(
            f"已切换到 [限定角色] {pool_name}~",
            [GachaSimButton("抽卡", "抽卡")],
            at_sender=at_sender,
        )
    else:
        await bot.send(f"未找到匹配 '{user_input}' 的角色卡池，请检查后重试~", at_sender)


@sv_gacha.on_command(("切换武器卡池",), block=True)
async def switch_weapon_pool(bot: Bot, ev: Event) -> None:
    """切换武器卡池 - 无参数展示合并列表（角色+武器），有参数执行选择"""
    uid = ev.user_id
    user_input = ev.text.strip() if ev.text else ""
    prefix = get_plugin_available_prefix("WavesGachaSim")

    await pool_manager.fetch_current_pools()

    user_switch_all = GachaSimConfig.get_config("GachaSimUserSwitchAll").data
    if user_switch_all:
        limited_char_pools = await pool_manager.get_limited_char_pools()
        limited_weapon_pools = await pool_manager.get_limited_weapon_pools()
    else:
        limited_char_pools = await _get_available_pools("limited_char")
        limited_weapon_pools = await _get_available_pools("limited_weapon")

    at_sender = True if ev.group_id else False

    if not user_input:
        # 无参数 → 展示合并列表（角色+武器）
        if not limited_char_pools and not limited_weapon_pools:
            await bot.send("当前没有可用的卡池~", at_sender)
            return
        current_char = await data_manager.get_selected_pool(uid, "limited_char")
        current_weapon = await data_manager.get_selected_pool(uid, "limited_weapon")
        img = await render_pool_select(
            char_pools=limited_char_pools,
            weapon_pools=limited_weapon_pools,
            selected_char_id=current_char or "",
            selected_weapon_id=current_weapon or "",
            start_index=1,
            prefix=prefix,
        )
        pool_buttons = _build_switch_pool_buttons(limited_char_pools, limited_weapon_pools)
        if img:
            await bot.send_option(img, pool_buttons, at_sender=at_sender)
        else:
            pool_list_text = "**可选武器卡池列表：**\n\n"
            for i, p in enumerate(limited_weapon_pools, 1):
                pool_list_text += f"{i}. {p.get('name', '未知')}\n"
            pool_list_text += f"\n请回复 `{prefix}切换武器卡池 + 编号` 或 `{prefix}切换武器卡池 + 名称` 来选择武器卡池~"
            if current_weapon:
                current_weapon_name = next(
                    (p.get("name", "") for p in limited_weapon_pools if p.get("id") == current_weapon),
                    "",
                )
                pool_list_text += f"\n\n**当前选择：** {current_weapon_name or current_weapon}"
            if limited_char_pools:
                pool_list_text += "\n\n**可选角色池：**\n"
                for i, p in enumerate(limited_char_pools, 1):
                    pool_list_text += f"{i}. {p.get('name', '未知')}\n"
                pool_list_text += f"\n回复 `{prefix}切换卡池 + 编号` 选择角色池"
            await bot.send_option(pool_list_text, pool_buttons, at_sender=at_sender)
        return

    # 有参数 → 执行选择（武器池）
    # 武器池使用独立编号，从1开始
    selected_pool = None
    if user_input.isdigit():
        idx = int(user_input)
        if 1 <= idx <= len(limited_weapon_pools):
            selected_pool = limited_weapon_pools[idx - 1].get("id")
    else:
        for p in limited_weapon_pools:
            if user_input in p.get("name", ""):
                selected_pool = p.get("id")
                break
    if selected_pool:
        pool_name = ""
        for p in limited_weapon_pools:
            if p.get("id") == selected_pool:
                pool_name = p.get("name")
                break
        async with _UserLockContext(uid):
            await data_manager.set_selected_pool(uid, "limited_weapon", selected_pool)
        await bot.send_option(
            f"已切换到 [限定武器] {pool_name}~",
            [GachaSimButton("抽卡武器", "抽卡武器")],
            at_sender=at_sender,
        )
    else:
        await bot.send(f"未找到匹配 '{user_input}' 的武器卡池，请检查后重试~", at_sender)


@sv_gacha_admin.on_command(("更新卡池",), block=True)
async def update_pools(bot: Bot, ev: Event) -> None:
    if ev.user_pm > 0:
        return

    at_sender = True if ev.group_id else False
    msg = "正在从API获取最新卡池数据..."
    await bot.send(msg, at_sender)

    try:
        pools = await pool_manager.fetch_current_pools(force=True)
        if pools:
            await _update_pool_options()
            msg = f"✅ 卡池更新成功！当前共有 {len(pools)} 个限定卡池"
        else:
            msg = "⚠️ 未能获取到新卡池（可能API暂时不可用），已使用缓存数据"
    except Exception as e:
        msg = f"❌ 更新卡池失败: {e}"

    await bot.send(msg, at_sender)


# ==================== 绑定特征码 ====================
@sv_gacha.on_command(("模拟绑定",), block=True)
async def bind_signature(bot: Bot, ev: Event) -> None:
    """绑定用户特征码"""
    uid = ev.user_id
    user_input = (ev.text or "").strip()
    at_sender = True if ev.group_id else False

    if not user_input:
        # 显示当前特征码
        current_code = await data_manager.get_signature(uid)
        if current_code:
            msg = f"你的当前特征码: **{current_code}**\n\n如需更换，请回复 `ww模拟绑定123456789`"
        else:
            msg = "你还没有特征码，首次抽卡时会自动生成~\n\n如需手动生成，请回复 `ww模拟绑定123456789`"
        await bot.send(msg, at_sender)
        return

    # 验证特征码格式（9位数字）
    if not user_input.isdigit() or len(user_input) != 9:
        msg = "❌ 特征码必须是9位数字！"
        await bot.send(msg, at_sender)
        return

    async with data_manager.signature_lock:
        # 检查特征码是否已被使用
        if await data_manager.check_code_exists(user_input):
            # 检查是否是自己正在绑定自己的码
            current = await data_manager.get_signature(uid)
            if current == user_input:
                msg = f"这个特征码已经是你的了，当前特征码: **{user_input}**"
            else:
                msg = "❌ 该特征码已被其他用户绑定，请更换一个~"
            await bot.send(msg, at_sender)
            return

        # 绑定特征码
        try:
            await data_manager.set_signature(uid, user_input)
        except IntegrityError:
            await bot.send("❌ 该特征码已被其他用户绑定，请更换一个~", at_sender)
            return

    msg = f"✅ 特征码绑定成功！\n你的特征码: **{user_input}**"
    await bot.send(msg, at_sender)


# ==================== 百连抽卡 ====================
async def _do_bailian(bot: Bot, ev: Event, pool_type: str, pool_type_name: str) -> None:
    """执行百连抽卡"""
    uid = ev.user_id

    BAILIAN_TEN_TIMES = 10
    SINGLE_COUNT = 10
    BAILIAN_DRAWS = BAILIAN_TEN_TIMES * SINGLE_COUNT

    # 同一用户加锁，限额检查放锁内
    async with _UserLockContext(uid):
        if not await _check_daily_limit(bot, ev, pool_type, BAILIAN_DRAWS):
            return

        # 获取卡池
        await pool_manager.fetch_current_pools()
        selected_pool_id = await data_manager.get_selected_pool(uid, pool_type)

        user_switch_all = GachaSimConfig.get_config("GachaSimUserSwitchAll").data
        available_pools: list[GachaPool] = []
        if pool_type == "limited_char":
            if user_switch_all:
                available_pools = await pool_manager.get_limited_char_pools()
            else:
                available_pools = await _get_available_pools("limited_char")
        elif pool_type == "limited_weapon":
            if user_switch_all:
                available_pools = await pool_manager.get_limited_weapon_pools()
            else:
                available_pools = await _get_available_pools("limited_weapon")
        elif pool_type == "standard_char":
            available_pools = [pool_manager.get_standard_char_pool()]
        elif pool_type == "standard_weapon":
            available_pools = [pool_manager.get_standard_weapon_pool()]

        pool: Optional[GachaPool] = None
        if selected_pool_id:
            for p in available_pools:
                if p["id"] == selected_pool_id:
                    pool = p
                    break
            if not pool:
                await data_manager.set_selected_pool(uid, pool_type, "")
                selected_pool_id = ""

        if not pool and len(available_pools) > 1:
            # 多卡池时未选择 → 发卡池选择图片
            char_pools_show = [p for p in available_pools if p["type"] == "limited_char"]
            weapon_pools_show = [p for p in available_pools if p["type"] == "limited_weapon"]
            img = await render_pool_select(
                char_pools=char_pools_show,
                weapon_pools=weapon_pools_show,
                start_index=1,
                prefix=get_plugin_available_prefix("WavesGachaSim"),
            )
            pool_buttons = _build_switch_pool_buttons(char_pools_show, weapon_pools_show)
            if img:
                await bot.send_option(img, pool_buttons, at_sender=bool(ev.group_id))
            else:
                prefix = get_plugin_available_prefix("WavesGachaSim")
                pool_list_text = "**可选卡池列表（点击按钮或回复命令切换）：**\n\n"
                for i, p in enumerate(char_pools_show, 1):
                    pool_list_text += f"- `{prefix}切换卡池 {i}` {p.get('name', '未知')}\n"
                for i, p in enumerate(weapon_pools_show, 1):
                    pool_list_text += f"- `{prefix}切换武器卡池 {i}` {p.get('name', '未知')}\n"
                await bot.send_option(pool_list_text, pool_buttons, at_sender=bool(ev.group_id))
            return

        if not pool:
            pool = available_pools[0] if available_pools else None

        if not pool:
            at_sender = True if ev.group_id else False
            await bot.send("当前没有可用的卡池，请稍后再试~", at_sender)
            return

        # 获取保底数据
        pity_data = await data_manager.get_pity_data(uid, pool_type)

        at_sender = bool(ev.group_id)
        await bot.send(f"🎰 开始{pool_type_name}百连抽卡（共{BAILIAN_TEN_TIMES}次十连），请稍候...", at_sender)

        # 执行10次十连抽卡（每次独立调用，保持语义）
        all_results: list[tuple[int, list[DrawItem], int]] = []
        for i in range(BAILIAN_TEN_TIMES):
            try:
                results = gacha_service.perform_draw(
                    pool,
                    pity_data,
                    pool_manager.get_3star_weapons(),
                    count=SINGLE_COUNT,
                )
                all_results.append((i, results, int(pity_data["current_count"])))
            except Exception as e:
                logger.error(f"[模拟抽卡] 百连第{i + 1}次抽卡失败: {e}")

        # 获取特征码（百连共享同一个特征码）
        signature_code = await data_manager.get_signature(uid)
        if not signature_code:
            signature_code = await data_manager.generate_signature(uid)

        display_uid = await get_bound_game_uid(uid, ev.bot_id)

        # 并发渲染所有图片
        async def render_one(idx: int, results: list[DrawItem], pity_after: int) -> tuple[int, Optional[bytes]]:
            try:
                img_bytes = await render_gacha_result(
                    results,
                    pool.get("name", "未知卡池"),
                    signature_code=signature_code,
                    draw_type=SINGLE_COUNT,
                    display_uid=display_uid,
                    pity_after=pity_after,
                )
                return (idx, img_bytes)
            except Exception as e:
                logger.error(f"[模拟抽卡] 百连第{idx + 1}次渲染失败: {e}")
                return (idx, None)

        render_tasks = [render_one(i, r, p) for i, r, p in all_results]
        render_results = await asyncio.gather(*render_tasks, return_exceptions=True)

        # 收集成功的图片
        images: list[tuple[int, bytes]] = []
        for result in render_results:
            if isinstance(result, BaseException):
                continue
            idx, img_bytes = result
            if img_bytes:
                images.append((idx, img_bytes))

        # 按原始顺序排序
        images.sort(key=lambda x: x[0])

        actual_draws = len(all_results) * SINGLE_COUNT

        if not images:
            if all_results and GachaSimConfig.get_config("GachaSimTextFallback").data:
                pool_name = pool.get("name", "未知卡池")
                texts = [format_text_result(r, f"{pool_name} · 第{idx + 1}次十连") for idx, r, _ in all_results]
                for start in range(0, len(texts), 5):
                    await bot.send("\n\n".join(texts[start : start + 5]), at_sender)
                await data_manager.save_pity_data(uid, pool_type, pity_data)
                await data_manager.add_daily_count(uid, pool_type, actual_draws)
                logger.warning(f"[模拟抽卡] 百连图片全部渲染失败，已回退文本结果并按实际 {actual_draws} 抽计次")
                return
            await bot.send("百连抽卡失败，未生成任何结果，本次未扣除抽卡次数", at_sender)
            return

        # 保存保底数据和每日计数（按实际抽成功的组数计次）
        await data_manager.save_pity_data(uid, pool_type, pity_data)
        await data_manager.add_daily_count(uid, pool_type, actual_draws)

        # 根据配置决定发送方式
        use_merge = GachaSimConfig.get_config("GachaSimBailianMerge").data
        if len(images) == 1:
            await bot.send(MessageSegment.image(images[0][1]), at_sender=at_sender)
        elif use_merge:
            # 合并转发不直接带 at_sender，群聊先单独艾特再发转发（与 XWUID 一致）
            node_list = [MessageSegment.image(img) for _, img in images]
            forward_msg = MessageSegment.node(node_list)
            if at_sender:
                await bot.send("百连抽卡结果", at_sender=True)
            await bot.send(forward_msg)
        else:
            # 一条消息内发多张图片
            await bot.send([MessageSegment.image(img) for _, img in images], at_sender=at_sender)


def _parse_bailian_arg(text: str) -> tuple[str, str]:
    """解析百连参数，返回 (pool_type, pool_type_name)"""
    user_input = text.strip() if text else ""
    if user_input == "武器":
        return "limited_weapon", "限定武器"
    elif user_input == "常驻":
        return "standard_char", "常驻角色"
    elif user_input == "常驻武器":
        return "standard_weapon", "常驻武器"
    return "limited_char", "限定角色"


@sv_gacha.on_command(("抽卡百连",), block=True)
async def draw_bailian(bot: Bot, ev: Event) -> None:
    """百连抽卡 - 连续10次十连，支持武器/常驻池"""
    if not GachaSimConfig.get_config("GachaSimEnableBailian").data:
        await bot.send("百连功能未开启，可在 Web 配置中开启「百连功能开关」", at_sender=bool(ev.group_id))
        return
    pool_type, pool_type_name = _parse_bailian_arg(ev.text)
    await _do_bailian(bot, ev, pool_type, pool_type_name)


@sv_gacha.on_fullmatch(("抽卡百连武器", "抽卡百连常驻", "抽卡百连常驻武器"), block=True)
async def draw_bailian_fullmatch(bot: Bot, ev: Event) -> None:
    """百连抽卡 - 不带空格的写法"""
    if not GachaSimConfig.get_config("GachaSimEnableBailian").data:
        await bot.send("百连功能未开启，可在 Web 配置中开启「百连功能开关」", at_sender=bool(ev.group_id))
        return
    # ev.command 是不带前缀的命令词；raw_text 回退时可能带前缀，统一截取“抽卡百连”之后的部分
    cmd = ev.command or (ev.raw_text.split()[0] if ev.raw_text else "")
    arg = cmd.split("抽卡百连", 1)[1] if "抽卡百连" in cmd else ""
    pool_type, pool_type_name = _parse_bailian_arg(arg)
    await _do_bailian(bot, ev, pool_type, pool_type_name)


@on_core_shutdown
async def _on_shutdown_pool_options_tasks() -> None:
    """停机或热重载时取消未完成的下拉选项后台任务并限时等待收尾"""
    tasks = list(_pool_options_tasks)
    if not tasks:
        return
    for task in tasks:
        task.cancel()
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=5)


# ==================== 挂载模拟抽卡帮助到 XWUID 帮助 ====================
@on_core_start
async def _on_start_sync_sub_help() -> None:
    """Core 启动或插件热重载时按 GachaSimInjectHelp 同步子帮助挂载"""
    sync_sub_help()


@on_core_shutdown
async def _on_shutdown_clear_sub_help() -> None:
    """插件停机或热重载卸载时摘除子帮助挂载"""
    clear_sub_help()
