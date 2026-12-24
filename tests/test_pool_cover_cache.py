"""封面 webp 缓存、卡池更新预拉与选池兜底下载规则的离线单测（无外部网络）"""

import asyncio
import hashlib
import importlib
from io import BytesIO
from typing import Any, Callable
from pathlib import Path
from functools import wraps

import pytest
from PIL import Image

from WavesGachaSim.pool_types import GachaPool

pm_mod = importlib.import_module("WavesGachaSim.pool_manager")
dr_mod = importlib.import_module("WavesGachaSim.draw_gacha_result")
api_mod = importlib.import_module("WavesGachaSim.api")


def _async_test(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


def _jpeg_bytes(color: tuple[int, int, int] = (180, 90, 40), size: tuple[int, int] = (320, 180)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _webp_file(path: Path, color: tuple[int, int, int] = (120, 80, 160), size: tuple[int, int] = (1920, 1080)) -> None:
    with Image.new("RGB", size, color) as im:
        im.save(path, format="WEBP", quality=85)


class FakeStreamResp:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self.headers = {"content-length": str(len(body))}
        self._body = body

    async def __aenter__(self) -> "FakeStreamResp":
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def aiter_bytes(self):
        for i in range(0, len(self._body), 4096):
            await asyncio.sleep(0)
            yield self._body[i : i + 4096]


class FakeHttpClient:
    def __init__(self, body: bytes | None = None, status: int = 200, fail: bool = False) -> None:
        self.body = body if body is not None else _jpeg_bytes()
        self.status = status
        self.fail = fail
        self.urls: list[str] = []

    def stream(self, method: str, url: str, follow_redirects: bool = False) -> FakeStreamResp:
        self.urls.append(url)
        assert follow_redirects is False
        if self.fail:
            raise dr_mod.httpx.ConnectError("模拟网络失败")
        return FakeStreamResp(self.status, self.body)


def _webp_path(cache_dir: Path, url: str) -> Path:
    return cache_dir / f"{hashlib.md5(url.encode()).hexdigest()}.webp"


@pytest.fixture
def isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cache_dir = tmp_path / "pool_pics"
    cache_dir.mkdir()
    monkeypatch.setattr(pm_mod, "POOL_PIC_CACHE_DIR", cache_dir)
    dr_mod._cover_thumb_mem.clear()
    dr_mod._set_current_cover_urls([])
    yield cache_dir
    dr_mod._cover_thumb_mem.clear()
    dr_mod._set_current_cover_urls([])
    assert not dr_mod._inflight_covers, "测试结束不应残留未完成的封面任务"


@_async_test
async def test_prefetch_saves_webp_only_and_skips_cached(isolated_cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://prod-alicdn-community.kurobbs.com/forum/a.jpg"
    client = FakeHttpClient()
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    await dr_mod.prefetch_pool_covers([url, url])
    webp = _webp_path(isolated_cache, url)
    assert webp.exists() and webp.suffix == ".webp"
    assert not list(isolated_cache.glob("*.jpg"))
    with Image.open(webp) as im:
        assert im.format == "WEBP"

    client.urls.clear()
    await dr_mod.prefetch_pool_covers([url])
    assert client.urls == []


@_async_test
async def test_local_legacy_jpg_converted_to_webp_without_http(
    isolated_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://prod-alicdn-community.kurobbs.com/forum/b.jpg"
    webp = _webp_path(isolated_cache, url)
    legacy_jpg = isolated_cache / f"{webp.stem}.jpg"
    legacy_jpg.write_bytes(_jpeg_bytes((30, 160, 90)))

    client = FakeHttpClient(fail=True)
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    found = await dr_mod._prepare_pool_cover_files([url])
    assert found[url] == webp and webp.exists()
    assert not legacy_jpg.exists(), "旧 jpg 转成 webp 后应清理"
    assert client.urls == [], "本地有旧封面时应本地转换，不发 HTTP"


@_async_test
async def test_render_cache_hit_and_miss_fallback(isolated_cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url_cached = "https://prod-alicdn-community.kurobbs.com/forum/cached.jpg"
    url_miss = "https://hw-media-cdn-mingchao.kurogame.com/object/miss.png"

    cached_webp = _webp_path(isolated_cache, url_cached)
    _webp_file(cached_webp)

    client = FakeHttpClient()
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    found = await dr_mod._prepare_pool_cover_files([url_cached])
    assert found == {url_cached: cached_webp}
    assert client.urls == []

    found2 = await dr_mod._prepare_pool_cover_files([url_cached, url_miss])
    miss_webp = _webp_path(isolated_cache, url_miss)
    assert found2[url_cached] == cached_webp and found2[url_miss] == miss_webp
    assert miss_webp.exists() and miss_webp.suffix == ".webp"
    assert client.urls == [url_miss]
    with Image.open(miss_webp) as im:
        assert im.format == "WEBP"

    client.urls.clear()
    found3 = await dr_mod._prepare_pool_cover_files([url_cached, url_miss])
    assert found3[url_miss] == miss_webp and client.urls == []


@_async_test
async def test_concurrent_prefetch_and_render_fallback_dedup_download(
    isolated_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://prod-alicdn-community.kurobbs.com/forum/dedup.jpg"
    client = FakeHttpClient()
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    results = await asyncio.gather(
        dr_mod.prefetch_pool_covers([url]),
        dr_mod._prepare_pool_cover_files([url]),
        dr_mod._prepare_pool_cover_files([url]),
    )
    assert len(client.urls) == 1, f"同一封面并发只应下载一次，实际 {client.urls}"
    assert results[1].get(url) and results[2].get(url)


@_async_test
async def test_download_failure_only_falls_back_and_cleans_inflight(
    isolated_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://prod-alicdn-community.kurobbs.com/forum/fail.jpg"
    client = FakeHttpClient(fail=True)
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    found = await dr_mod._prepare_pool_cover_files([url])
    assert found == {}, "下载失败不应伪造缓存路径"
    assert not dr_mod._inflight_covers
    cover = dr_mod._load_pool_cover(url, found, "测试封面")
    assert cover.size == (dr_mod._PS_COVER_W, dr_mod._PS_COVER_H)


def test_get_active_limited_pools_filters_expired_and_non_limited() -> None:
    def mk(pid: str, ptype: str, end: str) -> GachaPool:
        return {
            "id": pid,
            "name": pid,
            "type": ptype,
            "up": {"5star": [], "4star": []},
            "standard5star": [],
            "standard4star": [],
            "3star_weapons": [],
            "endTime": end,
            "pic": f"https://prod-alicdn-community.kurobbs.com/{pid}.jpg",
        }

    pools = [
        mk("c_active", "limited_char", "2099-01-01 00:00:00"),
        mk("w_active", "limited_weapon", "2099-01-01 00:00:00"),
        mk("c_expired", "limited_char", "2000-01-01 00:00:00"),
        mk("std", "standard_char", "2099-01-01 00:00:00"),
    ]
    active = pm_mod.get_active_limited_pools(pools)
    assert [p["id"] for p in active] == ["c_active", "w_active"]


@_async_test
async def test_fetch_current_pools_triggers_prefetch_of_active_covers(
    isolated_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pm = pm_mod.PoolManager()
    pm._cached_limited_pools = None
    pm._cache_date = ""
    monkeypatch.setattr(pm, "_save_pool_cache", lambda: _noop_async())

    async def fake_api() -> list[dict[str, Any]]:
        return [
            {
                "pool_type": "角色活动唤取",
                "five_star_ids": ["1102"],
                "five_star_names": ["今汐"],
                "four_star_ids": [],
                "four_star_names": [],
                "name": "今汐",
                "title": "测试",
                "start_time": "2026-01-01 00:00:00",
                "end_time": "2099-01-01 00:00:00",
                "pic": "https://prod-alicdn-community.kurobbs.com/active.jpg",
            },
            {
                "pool_type": "角色活动唤取",
                "five_star_ids": ["1103"],
                "five_star_names": ["旧角色"],
                "four_star_ids": [],
                "four_star_names": [],
                "name": "旧角色",
                "title": "过期",
                "start_time": "2020-01-01 00:00:00",
                "end_time": "2000-01-01 00:00:00",
                "pic": "https://prod-alicdn-community.kurobbs.com/expired.jpg",
            },
        ]

    monkeypatch.setattr(pm_mod, "fetch_pool_list", fake_api)
    client = FakeHttpClient()
    monkeypatch.setattr(api_mod, "_get_client", lambda: client)

    pools = await pm.fetch_current_pools(force=True)
    assert len(pools) == 2
    fetched_names = [Path(u).name for u in client.urls]
    assert fetched_names == ["active.jpg"], f"应只预拉当期未过期封面，实际 {client.urls}"


async def _noop_async() -> None:
    return None


@_async_test
async def test_render_pool_select_uses_webp_and_caches_scaled_thumbs(isolated_cache: Path) -> None:
    char_pools: list[GachaPool] = []
    urls = ["https://prod-alicdn-community.kurobbs.com/r1.jpg"] + [
        f"https://prod-alicdn-community.kurobbs.com/r_extra_{i}.jpg" for i in range(4)
    ]
    for i, u in enumerate(urls):
        char_pools.append(
            {
                "id": f"c{i}",
                "name": f"测试角色池{i}",
                "type": "limited_char",
                "up": {"5star": [{"name": "今汐", "type": "character", "resource_id": "1102"}], "4star": []},
                "standard5star": [],
                "standard4star": [],
                "3star_weapons": [],
                "pic": u,
            }
        )
        _webp_file(_webp_path(isolated_cache, u))

    dr_mod._cover_thumb_mem.clear()
    # 预拉当期封面应同时预热好当期内存缩略图
    await dr_mod.prefetch_pool_covers(urls)
    assert set(dr_mod._cover_thumb_mem.keys()) == set(urls), "内存缩略图缓存应只包含当期卡池封面"

    import gsuid_core.pool as pool_mod

    loop = asyncio.get_running_loop()
    orig_exec = loop.run_in_executor
    pool_calls: list[Any] = []

    def spy_exec(executor, func, *args):
        if executor is pool_mod._executor:
            pool_calls.append(func)
        return orig_exec(executor, func, *args)

    loop.run_in_executor = spy_exec  # type: ignore[method-assign]
    try:
        r1 = await dr_mod.render_pool_select(char_pools, [])
    finally:
        loop.run_in_executor = orig_exec  # type: ignore[method-assign]

    assert r1 and isinstance(r1, bytes)
    with Image.open(BytesIO(r1)) as im:
        assert im.format == "JPEG"
    assert len(pool_calls) == 1, f"缓存命中时选池应只进一次 Core 线程池，实际 {len(pool_calls)} 次"

    # 非当期封面读取不写入当期内存缓存
    other_url = "https://prod-alicdn-community.kurobbs.com/not_current.jpg"
    other_fp = _webp_path(isolated_cache, other_url)
    _webp_file(other_fp, (10, 20, 30))
    t1 = dr_mod._load_pool_cover(other_url, {other_url: other_fp}, "非当期")
    t2 = dr_mod._load_pool_cover(other_url, {other_url: other_fp}, "非当期")
    assert t1 is not t2, "非当期封面不应驻留内存缓存对象"
    assert other_url not in dr_mod._cover_thumb_mem

    # 卡池切换到新当期后，内存缓存清掉非当期旧条目
    new_url = urls[0]
    dr_mod._set_current_cover_urls([new_url])
    assert set(dr_mod._cover_thumb_mem.keys()) == {new_url}
