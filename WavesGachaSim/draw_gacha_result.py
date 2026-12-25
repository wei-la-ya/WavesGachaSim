"""鸣潮抽卡模拟器 - PIL 图片渲染（统一在 Core 线程池内执行）"""

import os
import uuid
import asyncio
import hashlib
from io import BytesIO
from typing import Dict, List, Optional
from pathlib import Path
from functools import lru_cache
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageOps, ImageDraw, ImageFont, ImageFilter

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.utils.fonts.fonts import core_font
from gsuid_core.utils.plugins_config.gs_config import pic_gen_config

from .pool_types import DrawItem, GachaPool
from .xwuid_bridge import (
    weapon_type_id,
    char_name_to_id,
    char_attribute_id,
    weapon_name_to_id,
    external_image_candidates,
)

# 资源目录
PLUGIN_DIR = Path(__file__).parent
TEMPLATE_DIR = PLUGIN_DIR / "templates"
TEXTURE_DIR = PLUGIN_DIR / "texture2d"
WEAPON_TYPE_ICON_DIR = TEMPLATE_DIR / "assets" / "weapon_type"
ELEMENT_TYPE_ICON_DIR = TEMPLATE_DIR / "assets" / "element_type"
CARD_FRAMES_DIR = TEMPLATE_DIR / "assets" / "card_frames"

# 武器类型图标文件名映射
_WEAPON_TYPE_ICON_FILES = {
    1: "1_broadblade",  # 长刃
    2: "2_sword",  # 迅刀
    3: "3_pistols",  # 佩枪
    4: "4_gauntlets",  # 臂铠
    5: "5_rectifier",  # 音感仪
}

# attributeId 到元素名称的映射
_ATTRIBUTE_ID_TO_ELEMENT = {
    1: "冷凝",
    2: "热熔",
    3: "导电",
    4: "气动",
    5: "衍射",
    6: "湮灭",
}


def _get_char_element(char_name: str, resource_id: str = "") -> int:
    """获取角色元素 attributeId (0=未找到, 1=冷凝...6=湮灭)"""
    if resource_id:
        attr_id = char_attribute_id(resource_id)
        if attr_id in _ATTRIBUTE_ID_TO_ELEMENT and attr_id:
            return attr_id
    cid = char_name_to_id(char_name) if char_name else ""
    if cid:
        attr_id = char_attribute_id(cid)
        return attr_id if attr_id in _ATTRIBUTE_ID_TO_ELEMENT else 0
    return 0


def _get_weapon_subtype(weapon_name: str, resource_id: str = "") -> int:
    """获取武器类型编号 (0=未找到, 1=长刃, 2=迅刀, 3=佩枪, 4=臂铠, 5=音感仪)"""
    if resource_id:
        wtype = weapon_type_id(resource_id)
        if wtype in _WEAPON_TYPE_ICON_FILES and wtype:
            return wtype
    wid = weapon_name_to_id(weapon_name) if weapon_name else ""
    if wid:
        wtype = weapon_type_id(wid)
        return wtype if wtype in _WEAPON_TYPE_ICON_FILES else 0
    return 0


def _find_asset_file(directory: Path, stem: str) -> Optional[Path]:
    for ext in (".webp", ".png"):
        fp = directory / f"{stem}{ext}"
        if fp.exists():
            return fp
    return None


@lru_cache(maxsize=256)
def _load_rgba_cached(fp_str: str) -> Image.Image:
    with Image.open(fp_str) as im:
        return im.convert("RGBA")


def _multiply_alpha(im: Image.Image, factor: float) -> Image.Image:
    out = im.copy()
    lut = [round(i * factor) for i in range(256)]
    alpha = out.getchannel("A").point(lut)
    out.putalpha(alpha)
    return out


@lru_cache(maxsize=4)
def _result_bg_layer() -> Image.Image:
    bg_fp = _find_asset_file(TEXTURE_DIR, "beijing")
    if bg_fp is None:
        return Image.new("RGBA", (1920, 1080), (26, 26, 46))
    bg = _load_rgba_cached(str(bg_fp))
    scale = max(1920 / bg.width, 1080 / bg.height)
    nw, nh = round(bg.width * scale), round(bg.height * scale)
    big = bg.resize((nw, nh), Image.Resampling.BILINEAR)
    left, top = (nw - 1920) // 2, (nh - 1080) // 2
    return big.crop((left, top, left + 1920, top + 1080))


@lru_cache(maxsize=8)
def _card_frame_layer(star: int, kind: str) -> Image.Image:
    stem = f"bg_star_{star}star" if kind == "bg" else f"show_star_{star}star"
    fp = _find_asset_file(CARD_FRAMES_DIR, stem)
    if fp is None:
        return Image.new("RGBA", (318, 456) if kind == "bg" else (265, 380), (0, 0, 0, 0))
    im = _load_rgba_cached(str(fp))
    target = (318, 456) if kind == "bg" else (265, 380)
    return im.resize(target, Image.Resampling.BILINEAR)


@lru_cache(maxsize=2)
def _bandiao_layer() -> Image.Image:
    fp = _find_asset_file(TEMPLATE_DIR / "assets", "bandiao")
    if fp is None:
        return Image.new("RGBA", (265, 380), (0, 0, 0, 0))
    im = _load_rgba_cached(str(fp))
    scale = max(265 / im.width, 380 / im.height)
    nw, nh = round(im.width * scale), round(im.height * scale)
    cov = im.resize((nw, nh), Image.Resampling.BILINEAR)
    cov = cov.crop(((nw - 265) // 2, (nh - 380) // 2, (nw - 265) // 2 + 265, (nh - 380) // 2 + 380))
    return _multiply_alpha(cov, 0.618)


@lru_cache(maxsize=32)
def _result_icon_layer(kind: str, icon_id: int) -> Optional[Image.Image]:
    if kind == "weapon":
        basename = _WEAPON_TYPE_ICON_FILES.get(icon_id)
        fp = _find_asset_file(WEAPON_TYPE_ICON_DIR, basename) if basename else None
    else:
        el_name = _ATTRIBUTE_ID_TO_ELEMENT.get(icon_id)
        fp = _find_asset_file(ELEMENT_TYPE_ICON_DIR, f"attr_simple_{el_name}") if el_name else None
    if fp is None:
        return None
    im = _load_rgba_cached(str(fp))
    scale = min(42 / im.width, 42 / im.height)
    nw, nh = max(1, round(im.width * scale)), max(1, round(im.height * scale))
    tile = Image.new("RGBA", (42, 42), (0, 0, 0, 0))
    tile.paste(im.resize((nw, nh), Image.Resampling.BILINEAR), ((42 - nw) // 2, (42 - nh) // 2))
    return _multiply_alpha(tile, 0.9)


@lru_cache(maxsize=128)
def _portrait_layer(fp_str: str) -> Image.Image:
    im = _load_rgba_cached(fp_str)
    pw = round(0.77 * 265)
    ph = max(1, round(pw * im.height / im.width))
    return im.resize((pw, ph), Image.Resampling.BILINEAR)


def _find_image_file(name: str, item_type: str, resource_id: str = "") -> Optional[Path]:
    """按原优先级查找立绘文件路径：内置 texture2d → XWUID 本地立绘/武器图/头像（只读回退）"""
    if item_type not in ("character", "weapon"):
        return None
    rid = resource_id
    if not rid and name:
        rid = char_name_to_id(name) if item_type == "character" else weapon_name_to_id(name)
    if not rid:
        return None
    fp = _find_asset_file(TEXTURE_DIR, rid)
    if fp is not None:
        return fp
    for directory, stem in external_image_candidates(item_type, rid):
        ext_fp = _find_asset_file(directory, stem)
        if ext_fp is not None:
            return ext_fp
    return None


def _draw_title_with_shadow(canvas: Image.Image, text: str, cx: int, top_y: int) -> None:
    font = core_font(32, 700)
    pad = 20
    tw = int(font.getlength(text)) + pad * 2
    th = 60
    tile = Image.new("RGBA", (tw, th + pad * 2), (0, 0, 0, 0))
    mask = Image.new("L", tile.size, 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=255)

    sh_mask = mask.filter(ImageFilter.GaussianBlur(2))
    sh = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    sh.putalpha(sh_mask.point([round(i * 0.8) for i in range(256)]))
    shifted = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    shifted.alpha_composite(sh, (2, 2))
    tile.alpha_composite(shifted)

    fill = Image.new("RGBA", tile.size, (211, 188, 142, 0))
    fill.putalpha(mask)
    tile.alpha_composite(fill)
    canvas.alpha_composite(tile, (round(cx - tw / 2), top_y - pad))


@dataclass(frozen=True)
class _RenderItem:
    star: int
    name: str
    is_up: bool
    image_file: Optional[Path]
    icon: Optional[Image.Image]


@to_thread
def _render_gacha_result_pil(
    results: List[DrawItem],
    pool_name: str,
    signature_code: str,
    draw_type: int,
    display_uid: str,
    pity_after: Optional[int] = None,
) -> bytes:
    """同步绘制并编码抽卡结果 JPEG（在 Core 线程池单次执行），1920x1080 原生分辨率"""
    five_pities = [p for r in results if r["star"] == 5 and (p := r.get("pity_count", 0)) > 0]

    items: List[_RenderItem] = []
    for r in results:
        item_type = r["type"]
        rid_str = r["resource_id"]
        icon_id = (
            _get_weapon_subtype(r["name"], rid_str) if item_type == "weapon" else _get_char_element(r["name"], rid_str)
        )
        icon_layer = (
            _result_icon_layer("weapon" if item_type == "weapon" else "character", icon_id) if icon_id else None
        )
        items.append(
            _RenderItem(
                star=r["star"],
                name=r["name"],
                is_up=r["is_up"],
                image_file=_find_image_file(r["name"], item_type, rid_str),
                icon=icon_layer,
            )
        )

    # 排序: 当期UP五星 > 非UP五星 > 当期UP四星 > 非UP四星 > 三星
    def _sort_key(item: _RenderItem) -> int:
        s, up = item.star, item.is_up
        if s == 5 and up:
            return 0
        if s == 5 and not up:
            return 1
        if s == 4 and up:
            return 2
        if s == 4 and not up:
            return 3
        return 4

    items.sort(key=_sort_key)

    canvas = _result_bg_layer().copy()
    cols = 1 if draw_type == 1 else 5
    rows = max(1, (len(items) + cols - 1) // cols)
    grid_w = cols * 265 + (cols - 1) * 15
    grid_h = rows * 380 + (rows - 1) * 15
    grid_x = (1920 - grid_w) / 2
    grid_y = (1080 - grid_h) / 2

    bg_layers = {s: _card_frame_layer(s, "bg") for s in (3, 4, 5)}
    show_layers = {s: _card_frame_layer(s, "show") for s in (3, 4, 5)}
    bandiao = _bandiao_layer()

    for idx, item in enumerate(items):
        col, row = idx % cols, idx // cols
        fx = grid_x + col * 280
        fy = grid_y + row * 395
        star = item.star if item.star in (3, 4, 5) else 3

        canvas.alpha_composite(bg_layers[star], (round(fx - 26.5), round(fy - 38)))

        fp = item.image_file
        if fp is not None:
            portrait = _portrait_layer(str(fp))
            px = fx + (265 - portrait.width) / 2
            py = fy + 349.6 - portrait.height
            canvas.alpha_composite(portrait, (round(px), round(py)))
        else:
            # 无立绘时显示名称占位
            pf = core_font(20, 600)
            ImageDraw.Draw(canvas).text(
                (fx + 132.5, fy + 180),
                item.name,
                font=pf,
                fill=(235, 225, 205),
                stroke_width=1,
                stroke_fill=(30, 26, 40),
                anchor="mm",
            )

        canvas.alpha_composite(bandiao, (round(fx), round(fy + 19)))
        canvas.alpha_composite(show_layers[star], (round(fx), round(fy + 19)))

        icon = item.icon
        if icon is not None:
            canvas.alpha_composite(icon, (round(fx + 26.5), round(fy + 311.4)))

    _draw_title_with_shadow(canvas, pool_name, 960, 20)

    draw = ImageDraw.Draw(canvas)
    if five_pities:
        out_text = "出五星:第" + "抽、第".join(str(p) for p in five_pities) + "抽"
        draw.text(
            (1905, 24),
            out_text,
            font=core_font(22, 700),
            fill=(235, 198, 110),
            stroke_width=1,
            stroke_fill=(0, 0, 0),
            anchor="rt",
        )
        if pity_after is not None:
            draw.text(
                (1905, 56),
                f"已抽{pity_after}抽",
                font=core_font(22, 700),
                fill=(211, 188, 142),
                stroke_width=1,
                stroke_fill=(0, 0, 0),
                anchor="rt",
            )
    elif pity_after is not None:
        draw.text(
            (1905, 24),
            f"已抽{pity_after}抽",
            font=core_font(22, 700),
            fill=(211, 188, 142),
            stroke_width=1,
            stroke_fill=(0, 0, 0),
            anchor="rt",
        )

    code_value = display_uid or signature_code
    code_text = f"特征码: {code_value}" if code_value else ""
    if code_text:
        draw.text(
            (1905, 1073),
            code_text,
            font=core_font(20, 700),
            fill=(255, 255, 255),
            stroke_width=1,
            stroke_fill=(0, 0, 0),
            anchor="rs",
        )

    quality_raw = pic_gen_config.get_config("PicQuality").data
    quality = quality_raw if isinstance(quality_raw, int) else 85
    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


async def render_gacha_result(
    results: List[DrawItem],
    pool_name: str,
    signature_code: str = "",
    draw_type: int = 10,
    display_uid: str = "",
    pity_after: Optional[int] = None,
) -> Optional[bytes]:
    """
    使用 PIL 渲染抽卡结果（在 Core 渲染线程池执行）

    Args:
        results: 抽卡结果列表
        pool_name: 卡池名称
        signature_code: 用户特征码（右下角默认显示）
        draw_type: 抽卡类型 (1=单抽, 10=十连)
        display_uid: 右下角优先显示的 XWUID 当前特征码（内部字段为 uid），为空则用插件特征码
        pity_after: 本次抽取后距离上次出五星的累计抽数（含出金后溢出抽数）

    Returns:
        图片 bytes, 或 None (渲染失败)
    """
    try:
        return await _render_gacha_result_pil(results, pool_name, signature_code, draw_type, display_uid, pity_after)
    except Exception as e:
        logger.error(f"[模拟抽卡] 抽卡结果 PIL 渲染失败: {e}")
        return None


def format_text_result(
    results: List[DrawItem],
    pool_name: str,
    signature_code: str = "",
) -> str:
    """纯文本格式的抽卡结果（渲染失败时的 fallback）"""
    lines = [f"【{pool_name}】\n"]

    for r in results:
        star_emoji = "⭐" * r["star"]
        up_tag = " [UP]" if r.get("is_up") else ""
        type_tag = "🗡️" if r.get("type") == "weapon" else "👤"
        lines.append(f"{star_emoji} {type_tag}{r['name']}{up_tag}")

    star5 = [r for r in results if r["star"] == 5]
    if star5:
        lines.append("")
        for r in star5:
            lines.append(f"✨ {r['name']} - 第{r.get('pity_count', '?')}抽")

    if signature_code:
        lines.append(f"\n特征码: {signature_code}")

    return "\n".join(lines)


_PS_W = 1440
_PS_MARGIN_X = 56
_PS_COLS = 3
_PS_GAP_X = 28
_PS_GAP_Y = 26
_PS_CARD_W = (_PS_W - _PS_MARGIN_X * 2 - _PS_GAP_X * (_PS_COLS - 1)) // _PS_COLS
_PS_COVER_W = _PS_CARD_W - 4
_PS_COVER_H = _PS_COVER_W * 9 // 16
_PS_CARD_H = _PS_COVER_H + 154

_PS_BG_TOP = (248, 243, 233)
_PS_BG_BOTTOM = (238, 229, 212)
_PS_CARD_BG = (255, 253, 248)
_PS_BORDER = (224, 212, 190)
_PS_GOLD = (184, 147, 75)
_PS_GOLD_DEEP = (142, 105, 44)
_PS_INK = (46, 40, 32)
_PS_SUB = (110, 99, 84)
_PS_MUTED = (146, 133, 113)


@dataclass(frozen=True)
class _PoolSelectCard:
    index: int
    pool_id: str
    name: str
    up5_names: str
    time_range: str
    pic: str


def _clean_pool_title(raw_name: str) -> str:
    parts = [part.strip() for part in raw_name.split(" · ") if part.strip()]
    if len(parts) == 2 and parts[0] == parts[1]:
        return parts[0]
    return raw_name.strip() or "未知卡池"


def _build_pool_select_cards(
    pools: List[GachaPool],
    start_idx: int,
) -> List[_PoolSelectCard]:
    cards: List[_PoolSelectCard] = []
    for idx, p in enumerate(pools, start_idx):
        up5_names = "、".join(item["name"] for item in p["up"]["5star"] if item["name"])
        start_time = p.get("startTime", "")
        end_time = p.get("endTime", "")
        time_range = ""
        if start_time and end_time:
            start_date = start_time.split(" ")[0]
            end_date = end_time.split(" ")[0]
            time_range = f"{start_date} ~ {end_date}"
        cards.append(
            _PoolSelectCard(
                index=idx,
                pool_id=str(p.get("id", "")),
                name=_clean_pool_title(str(p.get("name", ""))),
                up5_names=up5_names,
                time_range=time_range,
                pic=str(p.get("pic", "")),
            )
        )
    return cards


_COVER_LEGACY_EXTS = (".jpg", ".jpeg", ".png")
_COVER_WEBP_EXT = ".webp"
_COVER_MAX_BYTES = 10 * 1024 * 1024
_COVER_CACHE_MAX_FILES = 100
_COVER_ALLOWED_DOMAINS = ("kurobbs.com", "kurogame.com")
_COVER_WEBP_QUALITY = 85

# 同一 URL 正在下载/转换的任务，后台预拉与选池兜底共享避免重复下载
_inflight_covers: Dict[str, asyncio.Task[Optional[Path]]] = {}


def _is_allowed_cover_url(url: str) -> bool:
    """封面仅允许库洛官方 CDN 的 https 地址，阻断内网与非白名单域名"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in _COVER_ALLOWED_DOMAINS)


def _safe_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return -1.0


def _cover_webp_path(url: str, cache_dir: Path) -> Path:
    return cache_dir / f"{hashlib.md5(url.encode()).hexdigest()}{_COVER_WEBP_EXT}"


def _im_to_webp_atomic(im: Image.Image, dst: Path) -> bool:
    """把解码后的封面编码为 webp，校验后原子替换到缓存路径"""
    tmp = dst.with_name(f"{dst.name}.{uuid.uuid4().hex}.tmp")
    try:
        out = im.convert("RGBA") if "A" in im.getbands() else im.convert("RGB")
        out.save(tmp, format="WEBP", quality=_COVER_WEBP_QUALITY, method=4)
        with Image.open(tmp) as chk:
            chk.verify()
        os.replace(tmp, dst)
        return True
    except Exception as e:
        logger.warning(f"[模拟抽卡] 封面转 webp 失败 {dst.name}: {e}")
        return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


@to_thread
def _convert_bytes_to_webp(data: bytes, dst: Path) -> bool:
    try:
        with Image.open(BytesIO(data)) as im:
            return _im_to_webp_atomic(im, dst)
    except Exception as e:
        logger.warning(f"[模拟抽卡] 封面下载内容不是有效图片 {dst.name}: {e}")
        return False


@to_thread
def _convert_local_to_webp(src: Path, dst: Path) -> bool:
    try:
        with Image.open(src) as im:
            return _im_to_webp_atomic(im, dst)
    except Exception as e:
        logger.warning(f"[模拟抽卡] 本地旧封面转 webp 失败 {src.name}: {e}")
        return False


@to_thread
def _cleanup_pool_pic_cache(keep_paths: set[str], cache_dir: Path) -> None:
    """清理已转 webp 的旧格式文件，并将 webp 缓存数量控制在容量上限内"""
    try:
        all_files = [p for p in cache_dir.iterdir() if p.is_file()]
    except OSError:
        return
    for p in all_files:
        if p.suffix.lower() in _COVER_LEGACY_EXTS:
            if p.with_suffix(_COVER_WEBP_EXT).exists():
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    webps = [p for p in all_files if p.suffix.lower() == _COVER_WEBP_EXT and p.exists()]
    if len(webps) <= _COVER_CACHE_MAX_FILES:
        return
    webps.sort(key=_safe_mtime, reverse=True)
    for idx, fp in enumerate(webps):
        if idx < _COVER_CACHE_MAX_FILES or str(fp) in keep_paths:
            continue
        try:
            fp.unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"[模拟抽卡] 清理过期封面缓存失败 {fp.name}: {e}")


def _on_cover_task_done(url: str, task: asyncio.Task[Optional[Path]]) -> None:
    if _inflight_covers.get(url) is task:
        _inflight_covers.pop(url, None)
    if not task.cancelled():
        exc = task.exception()
        if exc is not None:
            logger.warning(f"[模拟抽卡] 封面后台任务异常 {url}: {exc}")


async def _fetch_cover_to_webp(url: str, dst: Path) -> Optional[Path]:
    from .api import _get_client

    if dst.exists():
        return dst

    # 同 URL 的旧格式缓存优先本地转 webp，避免重复向 CDN 下载
    for ext in _COVER_LEGACY_EXTS:
        legacy = dst.with_name(f"{dst.stem}{ext}")
        if legacy.exists() and await _convert_local_to_webp(legacy, dst):
            try:
                legacy.unlink(missing_ok=True)
            except OSError:
                pass
            return dst

    client = _get_client()
    try:
        async with client.stream("GET", url, follow_redirects=False) as resp:
            if resp.status_code != 200:
                logger.warning(f"[模拟抽卡] 下载封面失败 {url}: HTTP {resp.status_code}")
                return None
            cl = resp.headers.get("content-length", "")
            if cl.isdigit() and int(cl) > _COVER_MAX_BYTES:
                logger.warning(f"[模拟抽卡] 封面超过大小上限，跳过下载: {url}")
                return None
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > _COVER_MAX_BYTES:
                    logger.warning(f"[模拟抽卡] 封面下载超过大小上限，已中止: {url}")
                    return None
        if buf and await _convert_bytes_to_webp(bytes(buf), dst):
            return dst
        logger.warning(f"[模拟抽卡] 封面下载为空或转 webp 失败，未缓存: {url}")
        return None
    except (httpx.HTTPError, OSError) as e:
        logger.warning(f"[模拟抽卡] 下载封面异常 {url}: {e}")
        return None


async def _ensure_cover_cached(url: str) -> Optional[Path]:
    """确保封面已缓存为 webp：命中直接返回；未命中走统一下载/转换并按 URL 合并并发"""
    from .pool_manager import POOL_PIC_CACHE_DIR

    if not _is_allowed_cover_url(url):
        if url.startswith(("http://", "https://")):
            logger.warning(f"[模拟抽卡] 封面地址不在允许的 https 域名白名单内，已跳过: {url}")
        return None

    dst = _cover_webp_path(url, POOL_PIC_CACHE_DIR)
    if dst.exists():
        return dst

    task = _inflight_covers.get(url)
    if task is None:
        task = asyncio.create_task(_fetch_cover_to_webp(url, dst))
        _inflight_covers[url] = task
        task.add_done_callback(lambda t, u=url: _on_cover_task_done(u, t))
    try:
        return await task
    except Exception as e:
        logger.warning(f"[模拟抽卡] 封面缓存获取失败 {url}: {e}")
        return None


async def _prepare_pool_cover_files(pic_urls: List[str]) -> Dict[str, Path]:
    """选池取封面：优先命中本地 webp；未缓存时才兜底获取真实封面转 webp"""
    from .pool_manager import POOL_PIC_CACHE_DIR

    found: Dict[str, Path] = {}
    missing_urls: List[str] = []
    for url in dict.fromkeys(u for u in pic_urls if u):
        if not _is_allowed_cover_url(url):
            continue
        cached = _cover_webp_path(url, POOL_PIC_CACHE_DIR)
        if cached.exists():
            found[url] = cached
        else:
            missing_urls.append(url)

    if missing_urls:
        results = await asyncio.gather(*(_ensure_cover_cached(u) for u in missing_urls))
        for u, p in zip(missing_urls, results):
            if p is not None:
                found[u] = p
    return found


def _set_current_cover_urls(pic_urls: List[str]) -> None:
    """登记当期卡池封面 URL 集合并清掉内存中不属于当期的缩放缩略图"""
    global _current_cover_urls
    _current_cover_urls = frozenset(u for u in dict.fromkeys(pic_urls) if u)
    for u in list(_cover_thumb_mem.keys()):
        if u not in _current_cover_urls:
            _cover_thumb_mem.pop(u, None)


async def prefetch_pool_covers(pic_urls: List[str]) -> None:
    """预拉当期封面为 webp、预热当期内存缩略图，并清理旧格式与超量缓存"""
    from .pool_manager import POOL_PIC_CACHE_DIR

    current_urls: List[str] = []
    for u in dict.fromkeys(u for u in pic_urls if u):
        if _is_allowed_cover_url(u):
            current_urls.append(u)
    _set_current_cover_urls(current_urls)

    missing_urls: List[str] = []
    keep_paths: set[str] = set()
    for url in current_urls:
        cached = _cover_webp_path(url, POOL_PIC_CACHE_DIR)
        keep_paths.add(str(cached))
        if not cached.exists():
            missing_urls.append(url)

    if missing_urls:
        results = await asyncio.gather(*(_ensure_cover_cached(u) for u in missing_urls))
        done_count = sum(1 for p in results if p is not None)
        logger.info(f"[模拟抽卡] 封面预缓存完成: {done_count}/{len(missing_urls)} 张转为 webp 缓存")
        await _cleanup_pool_pic_cache(keep_paths, POOL_PIC_CACHE_DIR)

    # 预热带进当期内存缩略图，后续选池直接贴图；已就绪时零线程池往返
    pending: List[tuple[str, str]] = []
    for url in current_urls:
        fp = _cover_webp_path(url, POOL_PIC_CACHE_DIR)
        if not fp.exists():
            continue
        entry = _cover_thumb_mem.get(url)
        try:
            mt = fp.stat().st_mtime_ns
        except OSError:
            continue
        if entry is None or entry[0] != mt:
            pending.append((url, str(fp)))
    if pending:
        await _warm_current_cover_thumbs(pending)


def _ellipsis_text(text: str, font: ImageFont.FreeTypeFont, max_width: float) -> str:
    if font.getlength(text) <= max_width:
        return text
    result = text
    while result and font.getlength(result + "…") > max_width:
        result = result[:-1]
    return result + "…"


def _make_vertical_gradient(w: int, h: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    strip = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        strip.putpixel(
            (0, y),
            tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)),
        )
    return strip.resize((w, h), Image.Resampling.BILINEAR)


@lru_cache(maxsize=8)
def _top_rounded_mask(w: int, h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    d.rectangle((0, radius, w - 1, h - 1), fill=255)
    return mask


def _draw_diamond(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color: tuple[int, ...]) -> None:
    draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=color)


def _draw_sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color: tuple[int, ...]) -> None:
    inner = r * 0.32
    draw.polygon(
        [
            (cx, cy - r),
            (cx + inner, cy - inner),
            (cx + r, cy),
            (cx + inner, cy + inner),
            (cx, cy + r),
            (cx - inner, cy + inner),
            (cx - r, cy),
            (cx - inner, cy - inner),
        ],
        fill=color,
    )


def _make_cover_placeholder(w: int, h: int, label: str) -> Image.Image:
    cover = _make_vertical_gradient(w, h, (232, 222, 201), (218, 204, 176))
    d = ImageDraw.Draw(cover)
    _draw_sparkle(d, w / 2, h / 2 - 26, 28, (174, 144, 92))
    font = core_font(22, 630)
    d.text((w / 2, h / 2 + 34), _ellipsis_text(label, font, w - 40), font=font, fill=(138, 112, 68), anchor="mm")
    return cover


_COVER_THUMB_MEM_MAX = 32
_current_cover_urls: frozenset[str] = frozenset()
_cover_thumb_mem: OrderedDict[str, tuple[int, Image.Image]] = OrderedDict()


def _fit_cover_thumb(fp: Path) -> Optional[Image.Image]:
    try:
        with Image.open(fp) as im:
            return ImageOps.fit(
                im.convert("RGB"),
                (_PS_COVER_W, _PS_COVER_H),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.35),
            )
    except (OSError, ValueError):
        return None


def _store_current_thumb(url: str, mtime_ns: int, thumb: Image.Image) -> None:
    _cover_thumb_mem[url] = (mtime_ns, thumb)
    _cover_thumb_mem.move_to_end(url)
    while len(_cover_thumb_mem) > _COVER_THUMB_MEM_MAX:
        _cover_thumb_mem.popitem(last=False)


@to_thread
def _warm_current_cover_thumbs(items: List[tuple[str, str]]) -> None:
    """在 Core 线程池内预热当期封面缩放小图到内存（只写当期 URL）"""
    for url, fp_str in items:
        if url not in _current_cover_urls:
            continue
        fp = Path(fp_str)
        try:
            mtime_ns = fp.stat().st_mtime_ns
        except OSError:
            continue
        existing = _cover_thumb_mem.get(url)
        if existing is not None and existing[0] == mtime_ns:
            continue
        thumb = _fit_cover_thumb(fp)
        if thumb is not None:
            _store_current_thumb(url, mtime_ns, thumb)


def _load_pool_cover(pic: str, cover_files: Dict[str, Path], label: str) -> Image.Image:
    fp = cover_files.get(pic)
    if fp is not None and fp.exists():
        try:
            mtime_ns = fp.stat().st_mtime_ns
            # 只有当期卡池封面才读写内存缩略图缓存，非当期即画即用不驻留内存
            if pic in _current_cover_urls:
                entry = _cover_thumb_mem.get(pic)
                if entry is not None and entry[0] == mtime_ns:
                    _cover_thumb_mem.move_to_end(pic)
                    return entry[1]
                thumb = _fit_cover_thumb(fp)
                if thumb is not None:
                    _store_current_thumb(pic, mtime_ns, thumb)
                    return thumb
            else:
                thumb = _fit_cover_thumb(fp)
                if thumb is not None:
                    return thumb
        except OSError:
            pass
        logger.warning(f"[模拟抽卡] 封面读取失败，等待下次更新重拉 {fp}")
        try:
            fp.unlink(missing_ok=True)
        except OSError:
            pass
    return _make_cover_placeholder(_PS_COVER_W, _PS_COVER_H, label)


@lru_cache(maxsize=2)
def _card_frame_template(selected: bool) -> Image.Image:
    """卡片阴影+白底框完整模板（仅 selected 两种各缓存一份）"""
    cw, ch, radius = _PS_CARD_W, _PS_CARD_H, 16
    shadow_pad = 24
    tile = Image.new("RGBA", (cw + shadow_pad * 2, ch + shadow_pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(tile)
    sd.rounded_rectangle(
        (shadow_pad, shadow_pad + 4, shadow_pad + cw, shadow_pad + ch + 4),
        radius=radius,
        fill=(128, 96, 48, 46 if selected else 28),
    )
    blurred = tile.filter(ImageFilter.GaussianBlur(9))

    body = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(body).rounded_rectangle((0, 0, cw - 1, ch - 1), radius=radius, fill=_PS_CARD_BG)
    out = Image.new("RGBA", blurred.size, (0, 0, 0, 0))
    out.alpha_composite(blurred)
    out.alpha_composite(body, (shadow_pad, shadow_pad))
    return out


def _draw_pool_card(
    canvas: Image.Image,
    card: _PoolSelectCard,
    cover: Image.Image,
    pos: tuple[int, int],
    selected: bool,
) -> None:
    x, y = pos
    cw, ch = _PS_CARD_W, _PS_CARD_H
    radius = 16
    shadow_pad = 24

    canvas.alpha_composite(_card_frame_template(selected), (x - shadow_pad, y - shadow_pad))
    canvas.paste(cover.convert("RGBA"), (x + 2, y + 2), _top_rounded_mask(_PS_COVER_W, _PS_COVER_H, radius - 2))

    badge_text = str(card.index)
    badge_font = core_font(20, 700)
    badge_w = max(42, round(badge_font.getlength(badge_text)) + 22)
    overlay = Image.new("RGBA", (cw, 70), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle((14, 14, 14 + badge_w, 48), radius=8, fill=(32, 27, 21, 205))
    od.text((14 + badge_w / 2, 31), badge_text, font=badge_font, fill=(248, 240, 222), anchor="mm")

    if selected:
        sel_font = core_font(18, 700)
        sel_text = "当前"
        sel_w = round(sel_font.getlength(sel_text)) + 28
        od.rounded_rectangle((cw - 14 - sel_w, 14, cw - 14, 48), radius=17, fill=(*_PS_GOLD, 255))
        od.text((cw - 14 - sel_w / 2, 31), sel_text, font=sel_font, fill=(255, 253, 248), anchor="mm")

    canvas.alpha_composite(overlay, (x, y))

    cd = ImageDraw.Draw(canvas)
    border_w = 3 if selected else 2
    cd.rounded_rectangle(
        (x, y, x + cw - 1, y + ch - 1),
        radius=radius,
        outline=_PS_GOLD if selected else _PS_BORDER,
        width=border_w,
    )

    pad_x = 20
    name_y = y + _PS_COVER_H + 38
    up_y = y + _PS_COVER_H + 84
    time_y = y + _PS_COVER_H + 126
    max_text_w = cw - pad_x * 2

    name_font = core_font(25, 630)
    cd.text(
        (x + pad_x, name_y),
        _ellipsis_text(card.name, name_font, max_text_w),
        font=name_font,
        fill=_PS_INK,
        anchor="lm",
    )

    if card.up5_names:
        pill_font = core_font(15, 700)
        pill_w = 42
        pill_h = 26
        cd.rounded_rectangle(
            (x + pad_x, up_y - pill_h / 2, x + pad_x + pill_w, up_y + pill_h / 2),
            radius=6,
            fill=(243, 231, 205),
        )
        cd.text((x + pad_x + pill_w / 2, up_y), "UP", font=pill_font, fill=_PS_GOLD_DEEP, anchor="mm")
        up_font = core_font(20, 500)
        up_x = x + pad_x + pill_w + 10
        cd.text(
            (up_x, up_y),
            _ellipsis_text(card.up5_names, up_font, max_text_w - pill_w - 10),
            font=up_font,
            fill=(88, 76, 60),
            anchor="lm",
        )

    clock_x = x + pad_x + 9
    clock_color = (166, 150, 122)
    cd.ellipse((clock_x - 8, time_y - 8, clock_x + 8, time_y + 8), outline=clock_color, width=2)
    cd.line((clock_x, time_y, clock_x, time_y - 4), fill=clock_color, width=2)
    cd.line((clock_x, time_y, clock_x + 4, time_y + 2), fill=clock_color, width=2)
    if card.time_range:
        cd.text(
            (clock_x + 16, time_y),
            card.time_range,
            font=core_font(18, 400),
            fill=_PS_MUTED,
            anchor="lm",
        )


def _draw_section_header(
    draw: ImageDraw.ImageDraw,
    y: int,
    title: str,
    count: int,
    cmd: str,
) -> None:
    cy = y + 20
    draw.rounded_rectangle((_PS_MARGIN_X, cy - 15, _PS_MARGIN_X + 6, cy + 15), radius=3, fill=_PS_GOLD)
    title_font = core_font(30, 700)
    draw.text((_PS_MARGIN_X + 16, cy), title, font=title_font, fill=_PS_INK, anchor="lm")
    title_w = title_font.getlength(title)
    draw.text(
        (_PS_MARGIN_X + 16 + title_w + 14, cy + 1),
        f"共 {count} 个",
        font=core_font(20, 400),
        fill=_PS_MUTED,
        anchor="lm",
    )

    cmd_font = core_font(20, 630)
    pill_w = round(cmd_font.getlength(cmd)) + 32
    right = _PS_W - _PS_MARGIN_X
    pill_right = right
    pill_left = pill_right - pill_w
    draw.rounded_rectangle(
        (pill_left, cy - 19, pill_right, cy + 19), radius=19, fill=(241, 232, 213), outline=(221, 205, 172), width=1
    )
    draw.text((pill_left + pill_w / 2, cy), cmd, font=cmd_font, fill=_PS_GOLD_DEEP, anchor="mm")
    draw.text((pill_left - 10, cy + 1), "发送", font=core_font(19, 400), fill=_PS_MUTED, anchor="rm")


@to_thread
def _render_pool_select_pil(
    char_cards: List[_PoolSelectCard],
    weapon_cards: List[_PoolSelectCard],
    selected_char_id: str,
    selected_weapon_id: str,
    prefix: str,
    cover_files: Dict[str, Path],
) -> bytes:
    header_h = 178
    section_top_pad = 26
    section_head_to_grid = 58
    section_bottom_gap = 34
    footer_h = 88

    sections = [
        (char_cards, "限定角色池", selected_char_id, f"{prefix}切换卡池+编号"),
        (weapon_cards, "限定武器池", selected_weapon_id, f"{prefix}切换武器卡池+编号"),
    ]
    section_layout: List[tuple[List[_PoolSelectCard], str, str, str, int]] = []
    cur_y = header_h + section_top_pad
    for cards, label, selected_id, cmd in sections:
        if not cards:
            continue
        section_layout.append((cards, label, selected_id, cmd, cur_y))
        rows = (len(cards) + _PS_COLS - 1) // _PS_COLS
        cur_y += section_head_to_grid + rows * _PS_CARD_H + (rows - 1) * _PS_GAP_Y + section_bottom_gap

    if not section_layout:
        cur_y = header_h + 200

    footer_line_y = cur_y + 6
    total_h = footer_line_y + footer_h
    canvas = _make_vertical_gradient(_PS_W, total_h, _PS_BG_TOP, _PS_BG_BOTTOM).convert("RGBA")

    # 背景低对比同心圆装饰
    bg_overlay = Image.new("RGBA", (_PS_W, total_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg_overlay)
    for r in (140, 205, 275, 350):
        bd.ellipse((_PS_W - 40 - r, -60 - r, _PS_W - 40 + r, -60 + r), outline=(188, 158, 104, 26), width=2)
    for r in (120, 185, 255):
        bd.ellipse((-20 - r, total_h - 20 - r, -20 + r, total_h - 20 + r), outline=(188, 158, 104, 22), width=2)
    canvas.alpha_composite(bg_overlay)

    draw = ImageDraw.Draw(canvas)

    # 顶部标题与装饰线
    title = "卡池选择"
    title_font = core_font(46, 700)
    title_cy = 72
    draw.text((_PS_W / 2, title_cy), title, font=title_font, fill=_PS_INK, anchor="mm")
    tw = title_font.getlength(title)
    line_y = title_cy
    left_end = _PS_W / 2 - tw / 2 - 34
    right_end = _PS_W / 2 + tw / 2 + 34
    draw.line((left_end - 56, line_y, left_end, line_y), fill=(196, 162, 101), width=2)
    draw.line((right_end, line_y, right_end + 56, line_y), fill=(196, 162, 101), width=2)
    _draw_diamond(draw, left_end - 62, line_y, 4, (196, 162, 101))
    _draw_diamond(draw, right_end + 62, line_y, 4, (196, 162, 101))

    subtitle = "选择后直到卡池过期前一直有效" if section_layout else "当前暂无进行中的限定卡池"
    draw.text((_PS_W / 2, 126), subtitle, font=core_font(21, 400), fill=_PS_SUB, anchor="mm")
    draw.line((_PS_MARGIN_X, header_h - 12, _PS_W - _PS_MARGIN_X, header_h - 12), fill=(222, 208, 181), width=1)

    for cards, label, selected_id, cmd, section_y in section_layout:
        _draw_section_header(draw, section_y, label, len(cards), cmd)
        grid_y = section_y + section_head_to_grid
        for i, card in enumerate(cards):
            col = i % _PS_COLS
            row = i // _PS_COLS
            x = _PS_MARGIN_X + col * (_PS_CARD_W + _PS_GAP_X)
            y = grid_y + row * (_PS_CARD_H + _PS_GAP_Y)
            is_selected = bool(selected_id) and card.pool_id == selected_id
            cover = _load_pool_cover(card.pic, cover_files, card.name)
            _draw_pool_card(canvas, card, cover, (x, y), is_selected)

    if not section_layout:
        draw.text(
            (_PS_W / 2, header_h + 100), "当前没有可用的限定卡池", font=core_font(26, 630), fill=_PS_SUB, anchor="mm"
        )

    draw.line((_PS_MARGIN_X, footer_line_y, _PS_W - _PS_MARGIN_X, footer_line_y), fill=(222, 208, 181), width=1)

    sample_card = next((c for c in char_cards if c.up5_names), None)
    sample_cmd = f"{prefix}切换卡池 {sample_card.up5_names.split('、')[0]}" if sample_card else ""
    if not sample_cmd:
        weapon_sample = next((c for c in weapon_cards if c.up5_names), None)
        if weapon_sample:
            sample_cmd = f"{prefix}切换武器卡池 {weapon_sample.up5_names.split('、')[0]}"
    footer_text = f"也可按名称切换，例如发送「{sample_cmd}」" if sample_cmd else f"发送「{prefix}切换卡池」查看可选卡池"
    draw.text((_PS_W / 2, footer_line_y + 38), footer_text, font=core_font(20, 400), fill=_PS_SUB, anchor="mm")

    quality_raw = pic_gen_config.get_config("PicQuality").data
    quality = quality_raw if isinstance(quality_raw, int) else 85
    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


async def render_pool_select(
    char_pools: List[GachaPool],
    weapon_pools: List[GachaPool],
    selected_char_id: str = "",
    selected_weapon_id: str = "",
    start_index: int = 1,
    prefix: str = "ww",
) -> Optional[bytes]:
    """
    使用 PIL 绘制米色风格卡池选择图片

    Args:
        char_pools: 限定角色卡池列表
        weapon_pools: 限定武器卡池列表
        selected_char_id: 当前选中的角色卡池ID
        selected_weapon_id: 当前选中的武器卡池ID
        start_index: 角色卡池起始编号（武器池独立从 1 开始）
        prefix: 命令前缀

    Returns:
        图片 bytes, 或 None (渲染失败)
    """
    try:
        pic_urls = [u for u in (p.get("pic", "") for p in char_pools + weapon_pools) if u]
        if not _current_cover_urls:
            _set_current_cover_urls(pic_urls)
        char_cards = _build_pool_select_cards(char_pools, start_index)
        # 武器池选择逻辑从 1 开始索引，编号必须独立从 1 起
        weapon_cards = _build_pool_select_cards(weapon_pools, 1)
        cover_files = await _prepare_pool_cover_files(pic_urls)
        # 绘制与 JPEG 编码在同一个 @to_thread worker 内完成，只进一次 Core 线程池
        return await _render_pool_select_pil(
            char_cards,
            weapon_cards,
            selected_char_id,
            selected_weapon_id,
            prefix.strip() or "ww",
            cover_files,
        )
    except Exception as e:
        logger.error(f"[模拟抽卡] 卡池选择 PIL 渲染失败: {e}")
        return None
