"""동행복권 서버 부하 검사(v2.18.4): 매시간 동기화가 '평범한 사용자' 수준의 요청만 보내는지.

- 추첨이 끝난 영수증은 한 번만 가져오고 다시 묻지 않음
- 당첨번호·통계 같은 공개 정보는 계정끼리 10분 동안 함께 씀(계정 수만큼 요청이 늘지 않음)
- 두 번째 동기화부터는 요청 수가 줄어듦, 시간당 요청 수 상한

실행: python -X utf8 test_load.py   (가짜 서버, 실제 접속·구매 없음)
"""

import asyncio
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
os.environ.setdefault("DHL_DATA_DIR", tempfile.mkdtemp(prefix="dhl_load_"))

import dh_lotto_645 as L  # noqa: E402
import dh_mobile_api as MA  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


class FakeSite:
    """동행복권 사이트 흉내: 이번 주(미추첨) 1건 + 지난 회차(추첨 끝남) 1건."""

    def __init__(self):
        self.calls = []

    async def async_get_buy_list(self, lotto_id, days=7):
        self.calls.append("buy_list")
        return [{"ntslOrdrNo": "A1", "gmInfo": "BC-NOW", "ltEpsd": 1253, "ltWnResult": "미추첨"},
                {"ntslOrdrNo": "A0", "gmInfo": "BC-PREV", "ltEpsd": 1252, "ltWnResult": "낙첨"}]

    async def async_get_with_login(self, path, params=None, **kw):
        self.calls.append("receipt:" + params["barcd"])
        drawn = params["barcd"] == "BC-PREV"
        return {"ticket": {"drawed": drawn, "game_dtl": [
            {"idx": "A", "type": 3, "num": [1, 2, 3, 4, 5, 6], "rank": 5 if drawn else 0}]}}

    async def async_get(self, path, params):
        self.calls.append("round_info")
        r = params.get("srchLtEpsd", 1252)
        return {"list": [{"ltEpsd": r, "tm1WnNo": 1, "tm2WnNo": 2, "tm3WnNo": 3, "tm4WnNo": 4, "tm5WnNo": 5,
                          "tm6WnNo": 6, "bnsWnNo": 7, "ltRflYmd": "20261128"}]}


async def one_sync(lt):
    """main.update_sensors_for_account 가 로또 쪽에서 부르는 조회와 같은 순서."""
    await lt.async_get_buy_history_this_week()
    await lt.async_get_round_info(None)
    await lt.async_get_prev_drawn_round_and_history()
    await lt.async_get_round_info(1252)


# ------------------------------------------------ 1. 영수증
print("[영수증·회차 정보]")
L.DhLotto645._latest_shared = None
site = FakeSite()
lt = L.DhLotto645(site)
asyncio.run(one_sync(lt))
first = list(site.calls)
site.calls.clear()
asyncio.run(one_sync(lt))
second = list(site.calls)
check(first.count("receipt:BC-PREV") == 1, f"추첨 끝난 영수증은 첫 동기화에서도 한 번만 ({first})")
check(second.count("receipt:BC-PREV") == 0, f"추첨 끝난 영수증은 다음 동기화에서 다시 묻지 않음 ({second})")
check(second.count("receipt:BC-NOW") == 1, "아직 추첨 전인 영수증은 결과가 바뀌므로 다시 확인")
check(second.count("round_info") == 0, "최신 회차(10분 공유)·지난 회차(기억)는 다시 묻지 않음")
check(len(second) < len(first), f"두 번째 동기화는 요청이 줄어듦 ({len(first)} → {len(second)})")
# 결과 값은 그대로
hist = asyncio.run(lt.async_get_prev_drawn_round_and_history())
check(hist[0] == 1252 and hist[1][0].game_details[0]["rank"] == 5 and hist[1][0].game_details[0]["game"].numbers == [1, 2, 3, 4, 5, 6],
      "기억한 영수증으로도 번호·등수가 그대로")
hist[1][0].game_details[0]["rank"] = 99
again = asyncio.run(lt.async_get_prev_drawn_round_and_history())
check(again[1][0].game_details[0]["rank"] == 5, "돌려준 값을 바꿔도 기억한 영수증은 그대로")

# 다른 계정
site2 = FakeSite()
asyncio.run(one_sync(L.DhLotto645(site2)))
check(site2.calls.count("round_info") == 1, f"두 번째 계정은 최신 회차를 다시 묻지 않음(지난 회차만) ({site2.calls})")

# ------------------------------------------------ 2. 모바일 공개 조회
print("[모바일 공개 조회 공유]")
MA.clear_public_cache()
fetched = []


async def fake_fetch(self, path):
    fetched.append(path)
    return {"resultCode": "100", "data": {"path": path}}


MA.DhMobileApiClient._fetch_json = fake_fetch


async def two_accounts():
    for _ in range(2):  # 계정 2개가 같은 시간에 동기화
        async with MA.DhMobileApiClient() as m:
            await m._get_json("/maShare/json/lotto645/draw/lotto645_draw_last.dat")
            await m._get_json("/maShare/json/pd720/draw/lp720_draw_last.dat")
            await m._get_json("/api/stats/lt645/no")


asyncio.run(two_accounts())
check(len(fetched) == 3, f"계정 2개여도 공개 조회는 경로마다 1번 ({len(fetched)}번)")
for k in list(MA._public_cache):
    t, v = MA._public_cache[k]
    MA._public_cache[k] = (t - MA.PUBLIC_CACHE_TTL - 1, v)
asyncio.run(two_accounts())
check(len(fetched) == 6, "10분이 지나면 다시 가져옴(새 당첨번호 반영)")


async def mutate():
    async with MA.DhMobileApiClient() as m:
        d = await m._get_json("/api/stats/lt645/no")
        d["data"]["path"] = "변조"
        d2 = await m._get_json("/api/stats/lt645/no")
        return d2["data"]["path"]


check(asyncio.run(mutate()) == "/api/stats/lt645/no", "돌려준 값을 바꿔도 기억한 값은 그대로")

# ------------------------------------------------ 3. 시간당 요청 수(계정 1개, 일반적인 주)
print("[시간당 요청 상한]")
# 매시간: 예치금 2 + 이번 주 구매 1 + 미추첨 영수증(최대 5) + 지난 회차 구매 1 + 연간 통계 1 + 연금 내역 1 = 최대 11
WWW_PER_HOUR_MAX = 11
check(len(second) + 2 + 1 + 1 <= WWW_PER_HOUR_MAX, f"동행복권 사이트 요청은 계정당 시간당 {WWW_PER_HOUR_MAX}건 이하 ({len(second) + 4}건)")
src = open(os.path.join(HERE, "..", "app", "main.py"), encoding="utf-8").read()
check("MIN_UPDATE_INTERVAL" in src and "compute_poll_delay(config[\"update_interval\"])" in src, "동기화는 1시간 주기 + 무작위 지연")
check("random.uniform(5.0, 30.0)" in src, "시작할 때 계정마다 5~30초 무작위로 늦춰 한꺼번에 몰리지 않음")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
