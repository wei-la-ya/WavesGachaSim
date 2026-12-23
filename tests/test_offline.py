"""离线单元测试：抽卡保底契约与封面 URL 安全白名单（无网络、无数据库写入）"""

from typing import TypeVar
from unittest.mock import patch

import pytest

from WavesGachaSim.pool_types import GachaPool
from WavesGachaSim.gacha_service import PityData, GachaService
from WavesGachaSim.draw_gacha_result import _is_allowed_cover_url

_T = TypeVar("_T")


def _pick_first(seq: list[_T]) -> _T:
    return seq[0]


def _char_pool() -> GachaPool:
    return {
        "id": "limited_char_test",
        "name": "测试角色池",
        "type": "limited_char",
        "up": {
            "5star": [{"name": "测试UP角色", "type": "character", "resource_id": "1001"}],
            "4star": [{"name": "测试UP四星角色", "type": "character", "resource_id": "1002"}],
        },
        "standard5star": [
            {"name": "常驻五星甲", "type": "character", "resource_id": "2001"},
            {"name": "常驻五星乙", "type": "character", "resource_id": "2002"},
        ],
        "standard4star": [{"name": "常驻四星甲", "type": "character", "resource_id": "2003"}],
        "3star_weapons": ["测试三星武器"],
    }


def _weapon_pool() -> GachaPool:
    pool = _char_pool()
    pool["id"] = "limited_weapon_test"
    pool["name"] = "测试武器池"
    pool["type"] = "limited_weapon"
    pool["up"]["5star"] = [{"name": "测试UP武器", "type": "weapon", "resource_id": "21019999"}]
    pool["standard5star"] = []
    return pool


def _pity(current_count: int = 0, pity4: int = 0, guaranteed5: bool = False, guaranteed4: bool = False) -> PityData:
    return {
        "current_count": current_count,
        "pity4": pity4,
        "guaranteed5": guaranteed5,
        "guaranteed4": guaranteed4,
        "total_count": 0,
    }


@pytest.mark.parametrize(
    "url",
    [
        "https://kurobbs.com/forum/a.jpg",
        "https://prod-alicdn-community.kurobbs.com/forum/a.jpg",
        "https://hw-media-cdn-mingchao.kurogame.com/object/1797523200000/a.jpg",
        "HTTPS://HW-MEDIA-CDN-MINGCHAO.KUROGAME.COM/object/a.jpg",
    ],
)
def test_cover_url_allows_official_cdn_over_https(url: str) -> None:
    assert _is_allowed_cover_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "http://prod-alicdn-community.kurobbs.com/forum/a.jpg",
        "http://hw-media-cdn-mingchao.kurogame.com/object/a.jpg",
        "ftp://prod-alicdn-community.kurobbs.com/a.jpg",
        "file:///etc/passwd",
        "https://kurobbs.com.evil.example/a.jpg",
        "https://kurogame.com.evil.example/a.jpg",
        "https://evilkurobbs.com/a.jpg",
        "https://evilkurogame.com/a.jpg",
        "https://kurobbs.com@127.0.0.1/a.jpg",
        "https://kurogame.com@10.0.0.1/a.jpg",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/a.jpg",
        "https:///missing-host.jpg",
        "https://[invalid/a.jpg",
    ],
)
def test_cover_url_rejects_non_https_and_lookalike_hosts(url: str) -> None:
    assert _is_allowed_cover_url(url) is False


def test_five_star_hard_pity_at_80_and_counter_reset() -> None:
    svc = GachaService()
    pity = _pity()
    with patch("random.random", return_value=0.999), patch("random.choice", side_effect=_pick_first):
        first_79 = [svc.perform_draw(_char_pool(), pity, ["测试三星武器"], count=1)[0] for _ in range(79)]
        assert all(r["star"] != 5 for r in first_79)
        assert pity["current_count"] == 79

        hit = svc.perform_draw(_char_pool(), pity, ["测试三星武器"], count=1)[0]
        assert hit["star"] == 5
        assert hit.get("pity_count") == 80
        assert pity["current_count"] == 0
        assert pity["total_count"] == 80


def test_limited_char_5050_loss_then_guaranteed_up() -> None:
    svc = GachaService()
    pool = _char_pool()
    pity = _pity(current_count=79)
    with patch("random.random", return_value=0.99), patch("random.choice", side_effect=_pick_first):
        lost = svc.perform_draw(pool, pity, ["测试三星武器"], count=1)[0]
        assert lost["star"] == 5 and lost["is_up"] is False and lost["name"] == "常驻五星甲"
        assert pity["guaranteed5"] is True and pity["current_count"] == 0

        pity["current_count"] = 79
        guaranteed = svc.perform_draw(pool, pity, ["测试三星武器"], count=1)[0]
        assert guaranteed["star"] == 5 and guaranteed["is_up"] is True and guaranteed["name"] == "测试UP角色"
        assert pity["guaranteed5"] is False and pity["current_count"] == 0


def test_four_star_ten_pity_keeps_five_pity_and_up_guarantee() -> None:
    svc = GachaService()
    pool = _char_pool()
    pity = _pity(pity4=9)
    with patch("random.random", return_value=0.99), patch("random.choice", side_effect=_pick_first):
        off_up = svc.perform_draw(pool, pity, ["测试三星武器"], count=1)[0]
        assert off_up["star"] == 4 and off_up["is_up"] is False and off_up["name"] == "常驻四星甲"
        assert pity["pity4"] == 0 and pity["guaranteed4"] is True and pity["current_count"] == 1

        pity["pity4"] = 9
        up = svc.perform_draw(pool, pity, ["测试三星武器"], count=1)[0]
        assert up["star"] == 4 and up["is_up"] is True and up["name"] == "测试UP四星角色"
        assert pity["pity4"] == 0 and pity["guaranteed4"] is False and pity["current_count"] == 2
        assert pity["total_count"] == 2


def test_limited_weapon_five_star_always_up() -> None:
    svc = GachaService()
    pity = _pity(current_count=79)
    with patch("random.random", return_value=0.99), patch("random.choice", side_effect=_pick_first):
        result = svc.perform_draw(_weapon_pool(), pity, ["测试三星武器"], count=1)[0]
    assert result["star"] == 5 and result["is_up"] is True
    assert result["type"] == "weapon" and result["name"] == "测试UP武器"


def test_five_star_rate_curve_monotonic_and_hard_cap() -> None:
    svc = GachaService()
    rates = [svc.calculate_5star_rate(p) for p in range(80)]
    assert all(a <= b for a, b in zip(rates, rates[1:]))
    assert all(r == pytest.approx(0.008) for r in rates[:65])
    assert rates[78] == pytest.approx(0.95)
    assert rates[79] == 1.0 and svc.calculate_5star_rate(120) == 1.0
