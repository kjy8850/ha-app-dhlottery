"""이전 회차 선택 규칙 테스트(가짜 클라이언트, 네트워크 없음). 포크 수정 54e9b2a.

실행: python -X utf8 test_prev_round.py
- 이전 회차는 '최근 구매 중 추첨된 최대 회차'가 아니라 공식 최신(추첨 완료) 회차로 고정한다.
- 월요일에 산 표가 다음 주 월요일에 7일 밖으로 빠져도 14일 조회로 잡혀야 한다.
- 지난 회차를 안 샀으면 지지난 회차를 '이전'으로 보여 주면 안 된다(회차 0).
"""

import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import dh_lotto_645 as L  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


class FakeClient:
    """async_get_buy_list(days) 를 흉내 낸다. 각 구매에 '며칠 전에 샀는지'를 붙여 days 로 거른다."""

    def __init__(self, purchases):
        self.purchases = purchases
        self.days_asked = []

    async def async_get_buy_list(self, lotto_id, days=7):
        self.days_asked.append(days)
        return [p for p in self.purchases if p["_age_days"] <= days]


def make(latest_round, purchases):
    client = FakeClient(purchases)
    lotto = L.DhLotto645(client)

    async def latest():
        return latest_round

    async def receipt(order_no, barcode):
        return [{"game": f"g-{order_no}", "rank": 0, "drawed": True}]

    lotto.async_get_latest_round_no = latest
    lotto._async_get_receipt = receipt
    return lotto, client


def buy(round_no, age_days, order, result="낙첨"):
    return {"ltEpsd": round_no, "_age_days": age_days, "ntslOrdrNo": order, "gmInfo": f"bc{order}",
            "ltWnResult": result}


print("[월요일 구매분이 8일 지나도 이전 회차로 잡힘]")
lotto, client = make(1300, [buy(1300, 8, "a")])
rnd, items = asyncio.run(lotto.async_get_prev_drawn_round_and_history())
check(rnd == 1300 and len(items) == 1, f"회차 1300·1건이어야 함 (got {rnd}, {len(items)})")
check(client.days_asked and all(d >= 14 for d in client.days_asked), "조회 기간 14일 이상")

print("[지난 회차 미구매 → 지지난 회차를 이전으로 보이지 않음]")
lotto, _ = make(1300, [buy(1299, 10, "b"), buy(1301, 1, "c", "미추첨")])
rnd, items = asyncio.run(lotto.async_get_prev_drawn_round_and_history())
check(rnd == 0 and items == [], f"회차 0·빈 목록이어야 함 (got {rnd}, {len(items)})")

print("[이번 주 미추첨 구매는 이전 회차에 섞이지 않음]")
lotto, _ = make(1300, [buy(1301, 0, "d", "미추첨"), buy(1300, 5, "e"), buy(1300, 4, "f")])
rnd, items = asyncio.run(lotto.async_get_prev_drawn_round_and_history())
check(rnd == 1300 and [i.barcode for i in items] == ["bce", "bcf"], f"1300 회차 2건만 (got {rnd}, {[i.barcode for i in items]})")

print("[특정 회차 조회도 14일]")
lotto, client = make(1300, [buy(1300, 9, "g")])
items = asyncio.run(lotto.async_get_buy_history_for_round(1300))
check(len(items) == 1, "9일 전 구매도 회차 조회에 잡힘")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
