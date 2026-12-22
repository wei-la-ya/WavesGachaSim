"""鸣潮抽卡模拟器 - PIL 图片渲染（统一在 Core 线程池内执行）"""
import asyncio
import hashlib
import json
import random
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger
from gsuid_core.pool import to_thread
from gsuid_core.utils.fonts.fonts import core_font
from gsuid_core.utils.image.convert import convert_img

try:
    from XutheringWavesUID.XutheringWavesUID.utils.resource.RESOURCE_PATH import (
        ROLE_PILE_PATH,
        WEAPON_PATH,
        AVATAR_PATH,
    )
    from XutheringWavesUID.XutheringWavesUID.utils.name_convert import (
        char_name_to_char_id,
        weapon_name_to_weapon_id,
    )
except ImportError as e:
    logger.warning(f"[模拟抽卡] XutheringWavesUID 资源路径导入失败，立绘查找范围将受限: {e}")
    ROLE_PILE_PATH = None
    WEAPON_PATH = None
    AVATAR_PATH = None
    char_name_to_char_id = None
    weapon_name_to_weapon_id = None

try:
    from XutheringWavesUID.XutheringWavesUID.utils.fonts.waves_fonts import (
        waves_font_20,
        waves_font_23,
        waves_font_24,
        waves_font_25,
        waves_font_30,
        waves_font_32,
        waves_font_40,
    )
    from XutheringWavesUID.XutheringWavesUID.utils.image import (
        add_footer,
        get_square_avatar_path,
        get_square_weapon_path,
        get_waves_bg,
    )
    _XW_UID_LOG_AVAILABLE = True
except ImportError as e:
    logger.warning(f"[模拟抽卡] XutheringWavesUID 记录图素材不可用: {e}")
    _XW_UID_LOG_AVAILABLE = False

# 资源目录
PLUGIN_DIR = Path(__file__).parent
TEMPLATE_DIR = PLUGIN_DIR / "templates"
TEXTURE_DIR = PLUGIN_DIR / "texture2d"
WEAPON_TYPE_ICON_DIR = TEMPLATE_DIR / "assets" / "weapon_type"
ELEMENT_TYPE_ICON_DIR = TEMPLATE_DIR / "assets" / "element_type"
CARD_FRAMES_DIR = TEMPLATE_DIR / "assets" / "card_frames"


# 武器子类型缓存
_weapon_type_cache: Dict[str, int] = {}

# 武器类型图标文件名映射
_WEAPON_TYPE_ICON_FILES = {
    1: "1_broadblade",  # 长刃
    2: "2_sword",       # 迅刀
    3: "3_pistols",     # 佩枪
    4: "4_gauntlets",   # 臂铠
    5: "5_rectifier",   # 音感仪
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


def _load_weapon_types() -> Dict[str, int]:
    """
    加载武器子类型信息。
    从 XutheringWavesUID 的 weapon detail JSON 文件中读取。
    返回: {weapon_name: type} (type: 1=长刃, 2=迅刀, 3=佩枪, 4=臂铠, 5=音感仪)
    """
    global _weapon_type_cache
    if _weapon_type_cache:
        return _weapon_type_cache

    try:
        # 获取武器数据路径
        xwuid_path = get_res_path() / "XutheringWavesUID" / "resource" / "map" / "detail_json" / "weapon"
        if not xwuid_path.exists():
            logger.warning("[模拟抽卡] 武器详情数据目录不存在")
            return {}

        # 遍历所有 JSON 文件
        for json_file in xwuid_path.glob("*.json"):
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
                name = data.get("name", "")
                wtype = data.get("type", 0)
                if name and wtype:
                    _weapon_type_cache[name] = wtype
            except Exception:
                continue

        logger.debug(f"[模拟抽卡] 已加载 {len(_weapon_type_cache)} 个武器子类型信息")
    except Exception as e:
        logger.warning(f"[模拟抽卡] 加载武器子类型失败: {e}")

    return _weapon_type_cache


def _get_weapon_subtype(weapon_name: str) -> int:
    """
    根据武器名称获取子类型。
    Args:
        weapon_name: 武器名称
    Returns:
        0=未找到, 1=长刃, 2=迅刀, 3=佩枪, 4=臂铠, 5=音感仪
    """
    if not weapon_name:
        return 0

    weapon_types = _load_weapon_types()
    return weapon_types.get(weapon_name, 0)


# 角色属性缓存 (char_name -> attributeId)
_char_attr_cache: Dict[str, int] = {}


def _load_char_attributes() -> Dict[str, int]:
    """从 XWUID 的角色 detail JSON 加载 attributeId"""
    global _char_attr_cache
    if _char_attr_cache:
        return _char_attr_cache

    try:
        xwuid_path = get_res_path() / "XutheringWavesUID" / "resource" / "map" / "detail_json" / "char"
        if not xwuid_path.exists():
            logger.warning("[模拟抽卡] 角色详情数据目录不存在")
            return {}

        for json_file in xwuid_path.glob("*.json"):
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
                name = data.get("name", "")
                attr_id = data.get("attributeId", 0)
                if name and attr_id:
                    _char_attr_cache[name] = attr_id
            except Exception:
                continue

        logger.debug(f"[模拟抽卡] 已加载 {len(_char_attr_cache)} 个角色属性信息")
    except Exception as e:
        logger.warning(f"[模拟抽卡] 加载角色属性失败: {e}")

    return _char_attr_cache


def _get_char_element(char_name: str) -> int:
    """获取角色的元素属性 attributeId (0=未找到, 1=冷凝...6=湮灭)"""
    if not char_name:
        return 0
    char_attrs = _load_char_attributes()
    return char_attrs.get(char_name, 0)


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
    alpha = out.getchannel("A").point(lambda v: round(v * factor))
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
    """按原优先级查找立绘文件路径：texture2d → XWUID 立绘/武器图/头像"""
    rid = resource_id

    if item_type == "character":
        if not rid and char_name_to_char_id:
            rid = char_name_to_char_id(name) or ""
        if rid:
            fp = _find_asset_file(TEXTURE_DIR, rid)
            if fp is not None:
                return fp
            if ROLE_PILE_PATH is not None:
                fp = _find_asset_file(Path(str(ROLE_PILE_PATH)), f"role_pile_{rid}")
                if fp is not None:
                    return fp
            if AVATAR_PATH is not None:
                fp = _find_asset_file(Path(str(AVATAR_PATH)), f"role_head_{rid}")
                if fp is not None:
                    return fp

    elif item_type == "weapon":
        if not rid and weapon_name_to_weapon_id:
            rid = weapon_name_to_weapon_id(name) or ""
        if rid:
            fp = _find_asset_file(TEXTURE_DIR, rid)
            if fp is not None:
                return fp
            if WEAPON_PATH is not None:
                fp = _find_asset_file(Path(str(WEAPON_PATH)), f"weapon_{rid}")
                if fp is not None:
                    return fp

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
    sh.putalpha(sh_mask.point(lambda v: round(v * 0.8)))
    shifted = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    shifted.alpha_composite(sh, (2, 2))
    tile.alpha_composite(shifted)

    fill = Image.new("RGBA", tile.size, (211, 188, 142, 0))
    fill.putalpha(mask)
    tile.alpha_composite(fill)
    canvas.alpha_composite(tile, (round(cx - tw / 2), top_y - pad))


async def get_xwuid_current_uid(user_id: str, bot_id: str) -> str:
    """静默读取 XWUID 当前绑定 UID，未绑定或查询不可用时返回空串"""
    if not user_id or not bot_id:
        return ""
    try:
        from XutheringWavesUID.XutheringWavesUID.utils.database.models import WavesBind

        uid = await WavesBind.get_uid_by_game(user_id, bot_id)
    except Exception as e:
        logger.debug(f"[模拟抽卡] 未读取到 XWUID 当前 UID: {e}")
        return ""
    if not uid or not uid.isdigit():
        return ""
    return uid


@to_thread
def _render_gacha_result_pil(
    results: List[Dict[str, Any]],
    pool_name: str,
    signature_code: str,
    draw_type: int,
    display_uid: str,
) -> Image.Image:
    """同步绘制抽卡结果图（在 Core 线程池执行），1920x1080 原生分辨率"""
    items = []
    for r in results:
        star = int(r.get("star", 3))
        name = str(r.get("name", ""))
        item_type = str(r.get("type", "character"))
        icon_id = _get_weapon_subtype(name) if item_type == "weapon" else _get_char_element(name)
        icon_layer = _result_icon_layer("weapon" if item_type == "weapon" else "character", icon_id) if icon_id else None
        items.append({
            "star": star,
            "name": name,
            "is_up": bool(r.get("is_up", False)),
            "image_file": _find_image_file(name, item_type, str(r.get("resource_id", "") or "")),
            "icon": icon_layer,
        })

    # 排序: 当期UP五星 > 非UP五星 > 当期UP四星 > 非UP四星 > 三星
    def _sort_key(item: dict) -> int:
        s, up = item["star"], item["is_up"]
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
        star = item["star"] if item["star"] in (3, 4, 5) else 3

        canvas.alpha_composite(bg_layers[star], (round(fx - 26.5), round(fy - 38)))

        fp = item["image_file"]
        if fp is not None:
            portrait = _portrait_layer(str(fp))
            px = fx + (265 - portrait.width) / 2
            py = fy + 349.6 - portrait.height
            canvas.alpha_composite(portrait, (round(px), round(py)))
        else:
            # 无立绘时显示名称占位
            pf = core_font(20, 600)
            ImageDraw.Draw(canvas).text(
                (fx + 132.5, fy + 180), item["name"], font=pf, fill=(235, 225, 205),
                stroke_width=1, stroke_fill=(30, 26, 40), anchor="mm",
            )

        canvas.alpha_composite(bandiao, (round(fx), round(fy + 19)))
        canvas.alpha_composite(show_layers[star], (round(fx), round(fy + 19)))

        icon = item["icon"]
        if icon is not None:
            canvas.alpha_composite(icon, (round(fx + 26.5), round(fy + 311.4)))

    _draw_title_with_shadow(canvas, pool_name, 960, 20)

    code_value = display_uid or signature_code
    code_text = f"特征码: {code_value}" if code_value else ""
    if code_text:
        draw = ImageDraw.Draw(canvas)
        draw.text(
            (1905, 1073), code_text, font=core_font(20, 700), fill=(255, 255, 255),
            stroke_width=1, stroke_fill=(0, 0, 0), anchor="rs",
        )

    return canvas.convert("RGB")


async def render_gacha_result(
    results: List[Dict[str, Any]],
    pool_name: str,
    signature_code: str = "",
    draw_type: int = 10,
    display_uid: str = "",
) -> Optional[bytes]:
    """
    使用 PIL 渲染抽卡结果（在 Core 渲染线程池执行）

    Args:
        results: 抽卡结果列表
        pool_name: 卡池名称
        signature_code: 用户特征码（右下角默认显示）
        draw_type: 抽卡类型 (1=单抽, 10=十连)
        display_uid: 右下角优先显示的 XWUID 当前特征码（内部字段为 uid），为空则用插件特征码

    Returns:
        图片 bytes, 或 None (渲染失败)
    """
    try:
        img = await _render_gacha_result_pil(results, pool_name, signature_code, draw_type, display_uid)
        return await convert_img(img)
    except Exception as e:
        logger.error(f"[模拟抽卡] 抽卡结果 PIL 渲染失败: {e}")
        return None


def format_text_result(
    results: List[Dict[str, Any]],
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
    pools: List[Dict[str, Any]],
    start_idx: int,
) -> List[_PoolSelectCard]:
    cards: List[_PoolSelectCard] = []
    for idx, p in enumerate(pools, start_idx):
        up5_names = "、".join(item["name"] for item in p.get("up", {}).get("5star", []) if item.get("name"))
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


async def _prepare_pool_cover_files(pic_urls: List[str]) -> Dict[str, Path]:
    from .pool_manager import POOL_PIC_CACHE_DIR

    found: Dict[str, Path] = {}
    missing: List[tuple[str, Path]] = []
    for url in dict.fromkeys(pic_urls):
        if not url.startswith(("http://", "https://")):
            continue
        url_hash = hashlib.md5(url.encode()).hexdigest()
        ext = Path(url.split("?", 1)[0]).suffix or ".jpg"
        cache_path = POOL_PIC_CACHE_DIR / f"{url_hash}{ext}"
        if cache_path.exists():
            found[url] = cache_path
            continue
        cached = next(POOL_PIC_CACHE_DIR.glob(f"{url_hash}.*"), None)
        if cached is not None:
            found[url] = cached
        else:
            missing.append((url, cache_path))

    if missing:
        sem = asyncio.Semaphore(6)

        async def _download(client: httpx.AsyncClient, url: str, path: Path) -> None:
            async with sem:
                try:
                    resp = await client.get(url)
                    if resp.status_code == 200 and resp.content:
                        path.write_bytes(resp.content)
                        found[url] = path
                    else:
                        logger.warning(f"[模拟抽卡] 下载封面失败 {url}: HTTP {resp.status_code}")
                except (httpx.HTTPError, OSError) as e:
                    logger.warning(f"[模拟抽卡] 下载封面异常 {url}: {e}")

        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            await asyncio.gather(*(_download(client, u, p) for u, p in missing))

    return found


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


def _load_pool_cover(pic: str, cover_files: Dict[str, Path], label: str) -> Image.Image:
    fp = cover_files.get(pic)
    if fp is not None and fp.exists():
        try:
            with Image.open(fp) as im:
                rgb = im.convert("RGB")
            return ImageOps.fit(
                rgb,
                (_PS_COVER_W, _PS_COVER_H),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.35),
            )
        except (OSError, ValueError) as e:
            logger.warning(f"[模拟抽卡] 封面读取失败 {fp}: {e}")
    return _make_cover_placeholder(_PS_COVER_W, _PS_COVER_H, label)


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
    shadow_tile = Image.new("RGBA", (cw + shadow_pad * 2, ch + shadow_pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_tile)
    sd.rounded_rectangle(
        (shadow_pad, shadow_pad + 4, shadow_pad + cw, shadow_pad + ch + 4),
        radius=radius,
        fill=(128, 96, 48, 46 if selected else 28),
    )
    shadow_tile = shadow_tile.filter(ImageFilter.GaussianBlur(9))
    canvas.alpha_composite(shadow_tile, (x - shadow_pad, y - shadow_pad))

    card_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card_img)
    cd.rounded_rectangle((0, 0, cw - 1, ch - 1), radius=radius, fill=_PS_CARD_BG)
    card_img.paste(cover.convert("RGBA"), (2, 2), _top_rounded_mask(_PS_COVER_W, _PS_COVER_H, radius - 2))

    # 编号角标
    badge_text = str(card.index)
    badge_font = core_font(20, 700)
    badge_w = max(42, round(badge_font.getlength(badge_text)) + 22)
    overlay = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle((14, 14, 14 + badge_w, 48), radius=8, fill=(32, 27, 21, 205))
    od.text((14 + badge_w / 2, 31), badge_text, font=badge_font, fill=(248, 240, 222), anchor="mm")

    if selected:
        sel_font = core_font(18, 700)
        sel_text = "当前"
        sel_w = round(sel_font.getlength(sel_text)) + 28
        od.rounded_rectangle((cw - 14 - sel_w, 14, cw - 14, 48), radius=17, fill=(*_PS_GOLD, 255))
        od.text((cw - 14 - sel_w / 2, 31), sel_text, font=sel_font, fill=(255, 253, 248), anchor="mm")

    card_img.alpha_composite(overlay)

    cd = ImageDraw.Draw(card_img)
    border_w = 3 if selected else 2
    cd.rounded_rectangle(
        (0, 0, cw - 1, ch - 1),
        radius=radius,
        outline=_PS_GOLD if selected else _PS_BORDER,
        width=border_w,
    )

    pad_x = 20
    name_y = _PS_COVER_H + 38
    up_y = _PS_COVER_H + 84
    time_y = _PS_COVER_H + 126
    max_text_w = cw - pad_x * 2

    name_font = core_font(25, 630)
    cd.text(
        (pad_x, name_y),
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
            (pad_x, up_y - pill_h / 2, pad_x + pill_w, up_y + pill_h / 2),
            radius=6,
            fill=(243, 231, 205),
        )
        cd.text((pad_x + pill_w / 2, up_y), "UP", font=pill_font, fill=_PS_GOLD_DEEP, anchor="mm")
        up_font = core_font(20, 500)
        up_x = pad_x + pill_w + 10
        cd.text(
            (up_x, up_y),
            _ellipsis_text(card.up5_names, up_font, max_text_w - pill_w - 10),
            font=up_font,
            fill=(88, 76, 60),
            anchor="lm",
        )

    clock_x = pad_x + 9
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

    canvas.alpha_composite(card_img, (x, y))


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
    draw.text((_PS_MARGIN_X + 16 + title_w + 14, cy + 1), f"共 {count} 个", font=core_font(20, 400), fill=_PS_MUTED, anchor="lm")

    cmd_font = core_font(20, 630)
    pill_w = round(cmd_font.getlength(cmd)) + 32
    right = _PS_W - _PS_MARGIN_X
    pill_right = right
    pill_left = pill_right - pill_w
    draw.rounded_rectangle((pill_left, cy - 19, pill_right, cy + 19), radius=19, fill=(241, 232, 213), outline=(221, 205, 172), width=1)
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
) -> Image.Image:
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
        draw.text((_PS_W / 2, header_h + 100), "当前没有可用的限定卡池", font=core_font(26, 630), fill=_PS_SUB, anchor="mm")

    draw.line((_PS_MARGIN_X, footer_line_y, _PS_W - _PS_MARGIN_X, footer_line_y), fill=(222, 208, 181), width=1)

    sample_card = next((c for c in char_cards if c.up5_names), None)
    sample_cmd = f"{prefix}切换卡池 {sample_card.up5_names.split('、')[0]}" if sample_card else ""
    if not sample_cmd:
        weapon_sample = next((c for c in weapon_cards if c.up5_names), None)
        if weapon_sample:
            sample_cmd = f"{prefix}切换武器卡池 {weapon_sample.up5_names.split('、')[0]}"
    footer_text = f"也可按名称切换，例如发送「{sample_cmd}」" if sample_cmd else f"发送「{prefix}切换卡池」查看可选卡池"
    draw.text((_PS_W / 2, footer_line_y + 38), footer_text, font=core_font(20, 400), fill=_PS_SUB, anchor="mm")

    return canvas.convert("RGB")


async def render_pool_select(
    char_pools: List[Dict[str, Any]],
    weapon_pools: List[Dict[str, Any]],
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
    char_cards = _build_pool_select_cards(char_pools, start_index)
    # 武器池选择逻辑从 1 开始索引，编号必须独立从 1 起
    weapon_cards = _build_pool_select_cards(weapon_pools, 1)
    cover_files = await _prepare_pool_cover_files([c.pic for c in char_cards + weapon_cards if c.pic])

    try:
        img = await _render_pool_select_pil(
            char_cards,
            weapon_cards,
            selected_char_id,
            selected_weapon_id,
            prefix.strip() or "ww",
            cover_files,
        )
        return await convert_img(img)
    except (OSError, ValueError) as e:
        logger.error(f"[模拟抽卡] 卡池选择 PIL 渲染失败: {e}")
        return None



# 模拟抽卡记录图片渲染（xwuid同款样式）


# XutheringWavesUID 资源路径
_XW_UID_TEXTURE_PATH = Path(__file__).parent.parent.parent / "XutheringWavesUID" / "XutheringWavesUID" / "wutheringwaves_gachalog" / "texture2d"

HOMO_TAG = ["非到极致", "运气不好", "平稳保底", "小欧一把", "欧狗在此"]

gacha_type_meta_rename = {
    "limited_char": "限定角色调谐",
    "limited_weapon": "限定武器调谐",
    "standard_char": "角色常驻调谐",
    "standard_weapon": "武器常驻调谐",
}


def _get_level_from_list(ast: int, lst: List) -> int:
    if ast == 0:
        return 2
    for num_index, num in enumerate(lst):
        if ast <= num:
            level = 4 - num_index
            break
    else:
        level = 0
    return level


def _format_timestamp(ts: int) -> str:
    """将时间戳转换为 YYYY-MM-DD HH:MM:SS 格式"""
    from datetime import datetime
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


@to_thread
def _render_gacha_log_pil(records: List[Dict[str, Any]], signature_code: str) -> Image.Image:
    """同步绘制模拟抽卡记录（在 Core 线程池执行）"""
    records = [dict(r) for r in records]
    GOLD = (255, 215, 0)
    WHITE = (255, 255, 255)
    GRAY = (157, 157, 157)

    def _font(size: int) -> ImageFont.FreeTypeFont:
        if _XW_UID_LOG_AVAILABLE:
            return {
                20: waves_font_20,
                23: waves_font_23,
                24: waves_font_24,
                25: waves_font_25,
                30: waves_font_30,
                32: waves_font_32,
                40: waves_font_40,
            }[size]
        return core_font(size, 500)

    if not records:
        img = Image.new("RGB", (1000, 400), (25, 25, 35))
        draw = ImageDraw.Draw(img)
        draw.text((500, 160), "模拟抽卡", GOLD, _font(40), "mm")
        draw.text((500, 220), "暂无抽卡记录", GRAY, _font(20), "mm")
        draw.text((500, 270), "进行模拟抽卡后将显示记录", GRAY, _font(20), "mm")
        if signature_code:
            draw.text((500, 340), f"特征码: {signature_code}", GOLD, _font(25), "mm")
        return img

    pools_data: Dict[str, Dict] = {}
    for r in records:
        pt = r.get("pool_type", "unknown")
        if pt not in pools_data:
            pools_data[pt] = {
                "total": 0,
                "avg": 0,
                "avg_up": 0,
                "remain": 0,
                "r_num": [],
                "up_list": [],
                "rank_s_list": [],
                "level": 0,
            }

    for pt, pool_d in pools_data.items():
        num = 1
        pool_records = [r for r in records if r.get("pool_type") == pt]
        for record in pool_records:
            record["time"] = _format_timestamp(record.get("created_at", 0))
            record["qualityLevel"] = record.get("star", 5)
            record["resourceType"] = "武器" if record.get("type") == "weapon" else "角色"
            rid = record.get("resource_id", "")
            if not rid:
                if record.get("type") == "weapon" and weapon_name_to_weapon_id:
                    rid = weapon_name_to_weapon_id(record["name"]) or ""
                elif record.get("type") == "character" and char_name_to_char_id:
                    rid = char_name_to_char_id(record["name"]) or ""
            record["resourceId"] = rid

            if record["qualityLevel"] == 5:
                record["gacha_num"] = num
                pool_d["r_num"].append(num)
                pool_d["rank_s_list"].append(record)
                if record.get("is_up"):
                    pool_d["up_list"].append(record)
                num = 1
            else:
                num += 1
            pool_d["total"] += 1
        pool_d["remain"] = num - 1

    POOL_LEVEL_LST = {
        "limited_char": [74, 87, 99, 105, 120],
        "standard_char": [45, 52, 59, 65, 70],
        "standard_weapon": [45, 52, 59, 65, 70],
        "limited_weapon": [45, 52, 59, 65, 70],
    }
    for pt, pool_d in pools_data.items():
        if pool_d["rank_s_list"]:
            pool_d["avg"] = float(f"{sum(pool_d['r_num']) / len(pool_d['r_num']):.2f}")
        if pool_d["up_list"]:
            pool_d["avg_up"] = float(f"{sum(pool_d['r_num']) / len(pool_d['up_list']):.2f}")
        pool_d["level"] = 2
        lvl_lst = POOL_LEVEL_LST.get(pt, [45, 52, 59, 65, 70])
        if pool_d["avg_up"] != 0:
            pool_d["level"] = _get_level_from_list(int(pool_d["avg_up"]), lvl_lst)
        elif pool_d["avg"] != 0:
            pool_d["level"] = _get_level_from_list(int(pool_d["avg"]), lvl_lst)

    oset = 280
    bset = 170
    _numlen = 0
    for pool_d in pools_data.values():
        _num = len(pool_d["rank_s_list"])
        _numlen += 50 if _num == 0 else bset * ((_num - 1) // 5 + 1)

    _header = 380
    footer = 50
    w, h = 1000, _header + len(pools_data) * oset + _numlen + footer
    card_img = get_waves_bg(w, h) if _XW_UID_LOG_AVAILABLE else Image.new("RGBA", (w, h), (25, 25, 35))
    card_draw = ImageDraw.Draw(card_img)

    item_fg = None
    up_icon = None
    level_path = None
    if _XW_UID_LOG_AVAILABLE:
        char_bg_fp = _XW_UID_TEXTURE_PATH / "char_bg.png"
        if char_bg_fp.exists():
            item_fg = Image.open(char_bg_fp).convert("RGBA")
        up_fp = _XW_UID_TEXTURE_PATH / "up_tag.png"
        if up_fp.exists():
            up_icon = Image.open(up_fp).convert("RGBA").resize((68, 52))
        level_path = _XW_UID_TEXTURE_PATH

    def _draw_pic(item: Dict) -> Image.Image:
        item_bg = Image.new("RGBA", (167, 170), (0, 0, 0, 0))
        if item_fg is not None:
            item_bg.paste(item_fg, (0, 0), item_fg)

        item_temp = Image.new("RGBA", (167, 170), (0, 0, 0, 0))
        resource_id = item.get("resourceId", "")
        try:
            if item.get("resourceType") == "武器" and _XW_UID_LOG_AVAILABLE:
                icon = Image.open(get_square_weapon_path(resource_id)).convert("RGBA").resize((130, 130), Image.Resampling.LANCZOS)
                item_temp.paste(icon, (22, 0), icon)
            elif _XW_UID_LOG_AVAILABLE:
                icon = Image.open(get_square_avatar_path(resource_id)).convert("RGBA")
                icon = ImageOps.fit(icon, (130, 130), method=Image.Resampling.LANCZOS)
                item_temp.paste(icon, (22, 0), icon)
        except (OSError, ValueError):
            pass

        item_bg.paste(item_temp, (-2, -2), item_temp)
        gnum = item.get("gacha_num", 0)
        gcolor = (230, 58, 58) if gnum >= 70 else ((43, 210, 43) if gnum <= 40 else (255, 255, 255))

        info_block = Image.new("RGBA", (137, 28), (0, 0, 0, 0))
        ib_draw = ImageDraw.Draw(info_block)
        ib_draw.rectangle((0, 0, 137, 28), fill=(0, 0, 0, int(0.6 * 255)))
        ib_draw.text((65, 12), f"{gnum}抽", gcolor, _font(20), "mm")
        item_bg.paste(info_block, (15, 130), info_block)

        if item.get("is_up") and up_icon is not None:
            item_bg.paste(up_icon, (88, 3), up_icon)
        return item_bg

    y = 0
    gindex = 0
    POOL_DISPLAY_NAMES = {
        "limited_char": "限定角色调谐",
        "limited_weapon": "限定武器调谐",
        "standard_char": "角色常驻调谐",
        "standard_weapon": "武器常驻调谐",
    }

    for pool_type, gacha_data in pools_data.items():
        if not gacha_data["rank_s_list"]:
            continue

        title = Image.new("RGBA", (980, 250), (0, 0, 0, 0))
        bar_fp = level_path / "bar.png" if level_path is not None else None
        if bar_fp is not None and bar_fp.exists():
            title = Image.open(bar_fp).convert("RGBA")
        title_draw = ImageDraw.Draw(title)
        pool_display_name = POOL_DISPLAY_NAMES.get(pool_type, pool_type)

        if _XW_UID_LOG_AVAILABLE:
            title_draw.text((110, 80), pool_display_name, WHITE, _font(40), "lm")
            title_draw.text((160, 178), f"{gacha_data['avg']}", WHITE, _font(32), "mm")
            title_draw.text((300, 178), f"{gacha_data['avg_up']}", WHITE, _font(32), "mm")
            title_draw.text((457, 178), f"{gacha_data['total']}", WHITE, _font(32), "mm")
            title_draw.text((380, 87), "已", WHITE, _font(23), "rm")
            title_draw.text((410, 84), str(gacha_data["remain"]), (255, 80, 80), _font(40), "mm")
            title_draw.text((530, 87), "抽未出金", WHITE, _font(23), "rm")

            level = max(0, min(4, int(gacha_data["level"])))
            lvl_dir = level_path / str(level) if level_path is not None else None
            if lvl_dir is not None and lvl_dir.exists():
                level_files = list(lvl_dir.iterdir())
                if level_files:
                    level_icon = Image.open(random.choice(level_files)).convert("RGBA").resize((140, 140), Image.Resampling.LANCZOS)
                    title.paste(level_icon, (710, 51), level_icon)
            title_draw.text((783, 225), HOMO_TAG[level], WHITE, _font(24), "mm")
        else:
            title_draw.text((50, 50), pool_display_name, WHITE, _font(40), "lm")

        card_img.paste(title, (10, _header + y + gindex * oset), title)
        gindex += 1

        s_list = list(reversed(gacha_data["rank_s_list"]))
        for idx, item in enumerate(s_list):
            item_bg = _draw_pic(item)
            _x = 95 + 162 * (idx % 5)
            _y = _header + bset * (idx // 5) + y + gindex * oset
            card_img.paste(item_bg, (_x, _y), item_bg)

        y += bset * ((len(s_list) - 1) // 5 + 1) if s_list else 50

    if _XW_UID_LOG_AVAILABLE:
        title_layer = Image.new("RGBA", (1000, _header), (0, 0, 0, 0))
        title_draw = ImageDraw.Draw(title_layer)
        if signature_code:
            title_draw.text((500, 30), f"模拟抽卡记录  特征码: {signature_code}", GOLD, _font(30), "mm")
        else:
            title_draw.text((500, 30), "模拟抽卡记录", GOLD, _font(30), "mm")
        card_img.paste(title_layer, (0, 0), title_layer)

        total_5star = len(records)
        total_pulls = sum(r.get("pity_count", 0) for r in records) or 0
        avg_pity = round(total_pulls / total_5star, 1) if total_5star > 0 else 0
        up_count = len([r for r in records if r.get("is_up", False)])
        ImageDraw.Draw(card_img).text(
            (970, _header - 60),
            f"五星:{total_5star}  均{avg_pity}抽  UP:{up_count}",
            GRAY, _font(20), "rm",
        )
        card_img = add_footer(card_img, 600, 20)
    else:
        card_draw.text((500, 50), "模拟抽卡记录", GOLD, _font(30), "mm")

    return card_img.convert("RGB")


async def render_gacha_log_image(
    records: List[Dict[str, Any]],
    signature_code: str = "",
) -> Optional[bytes]:
    """
    使用 PIL 渲染模拟抽卡记录（在 Core 渲染线程池执行）

    Args:
        records: 5星历史记录列表
        signature_code: 用户特征码

    Returns:
        图片 bytes, 或 None (渲染失败)
    """
    try:
        img = await _render_gacha_log_pil(records, signature_code)
        return await convert_img(img)
    except Exception as e:
        logger.error(f"[模拟抽卡] 抽卡记录 PIL 渲染失败: {e}")
        return None
