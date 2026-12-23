"""鸣潮抽卡模拟器 - API 配置与请求"""

from typing import Dict, List, Optional

import httpx

from gsuid_core.logger import logger
from gsuid_core.server import on_core_shutdown

POOL_API_BASE = "https://wh.loping151.site"
POOL_API_URL = f"{POOL_API_BASE}/api/waves/pool/list"
REQUEST_TIMEOUT = 15

_http_client: Optional[httpx.AsyncClient] = None


def _get_client() -> httpx.AsyncClient:
    """获取或创建全局单例 HTTP 客户端"""
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT)
    return _http_client


@on_core_shutdown
async def close_client() -> None:
    """关闭全局 HTTP 客户端（Core 停机或插件热重载卸载时由生命周期钩子调用）"""
    global _http_client
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None


def _coerce_pool_dicts(items: List[object]) -> List[Dict[str, object]]:
    result: List[Dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row: Dict[str, object] = {}
        for k, v in item.items():
            if isinstance(k, str):
                row[k] = v
        result.append(row)
    return result


async def fetch_pool_list() -> Optional[List[Dict[str, object]]]:
    """从 API 获取卡池原始列表；失败或结构不符返回 None"""
    try:
        client = _get_client()
        resp = await client.get(POOL_API_URL)
    except httpx.TimeoutException:
        logger.error("[模拟抽卡] API 请求超时")
        return None
    except httpx.HTTPError as e:
        logger.error(f"[模拟抽卡] API 请求异常: {e}")
        return None

    if resp.status_code != 200:
        logger.warning(f"[模拟抽卡] API 返回 {resp.status_code}")
        return None

    try:
        raw_data: object = resp.json()
    except ValueError as e:
        logger.warning(f"[模拟抽卡] API 响应不是有效 JSON: {e}")
        return None

    if isinstance(raw_data, list):
        pools = _coerce_pool_dicts(raw_data)
    elif isinstance(raw_data, dict):
        inner: object = raw_data.get("data", [])
        if not isinstance(inner, list):
            logger.warning(f"[模拟抽卡] API 返回的 data 不是列表: {type(inner)}")
            return None
        pools = _coerce_pool_dicts(inner)
    else:
        logger.warning(f"[模拟抽卡] API 返回类型不是 list 或 dict: {type(raw_data)}")
        return None

    logger.info(f"[模拟抽卡] API 获取到 {len(pools)} 个卡池")
    return pools
