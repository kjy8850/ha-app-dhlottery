"""무작위·잘못된 입력 검사(v2.18.4): 사용자가 무엇을 넣거나 저장 파일이 깨져도 애드온이 멈추지 않는지.

사람이 입력하는 값(번호·이름·문구·설정)과 /data 에 저장되는 값(원장·상태)을 정리하는 모든 함수에
수천 개의 엉뚱한 값(빈 값, 숫자·문자 섞임, 아주 긴 글, 이모지, 제어 문자, HTML, NaN, 무한대, 중첩 구조)을 넣는다.
- 예외로 멈추지 않음(정해진 입력 오류는 예외)
- 결과 형식이 항상 올바름, 두 번 정리해도 같음(멱등)
- 금액·개수 범위가 지켜짐

실행: python -X utf8 test_fuzz.py   (난수 시드 고정, 실제 접속 없음)
"""

import json
import math
import os
import random
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
os.environ.setdefault("DHL_DATA_DIR", tempfile.mkdtemp(prefix="dhl_fuzz_"))

import dashboard_api as D  # noqa: E402
import dh_http as H  # noqa: E402
import features as F  # noqa: E402
import insights as I  # noqa: E402

PASS = 0
FAIL = 0
rng = random.Random(20261129)
N = 1500


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


ATOMS = [None, True, False, 0, -1, 1, 45, 46, 999999999999, -0.0, 3.7, float("nan"), float("inf"), float("-inf"),
         "", " ", "auto", "AUTO", "1,2,3", "1,2,3,auto,auto,auto", "가나다", "🍀🎱", "<script>alert(1)</script>",
         "a" * 5000, "\x00\x07\n\t\r", "account_1", "account_9", "Account_2", "all", "12:30", "25:99", "notify.x",
         "notify.mobile_app_test", "lotto_auto_1", "pension_auto_5", "ko", "en", "dark", "system", "sampleid01",
         "-5", "1e9", "１２３", "0x10", [], {}, [1, 2, 3], {"a": 1}]


def rand_value(depth=0):
    r = rng.random()
    if depth > 2 or r < 0.55:
        return rng.choice(ATOMS)
    if r < 0.75:
        return [rand_value(depth + 1) for _ in range(rng.randint(0, 6))]
    keys = ["notify", "favorites", "auto_buy", "budget", "account_names", "schedules", "enabled", "time", "days",
            "action", "account", "name", "type", "numbers", "group", "digits", "monthly", "service", "theme",
            "lang", "hero_title", "lucky_message", "card_order", "hidden_cards", "collapsed_cards", "density",
            "account_1", "account_2", "persistent", "win", "low_deposit_threshold", "x", "__proto__"]
    return {rng.choice(keys): rand_value(depth + 1) for _ in range(rng.randint(0, 6))}


def rand_settings():
    v = rand_value()
    if rng.random() < 0.5:
        v = {"notify": rand_value(1), "favorites": rand_value(1), "auto_buy": {"enabled": rng.choice(ATOMS),
             "schedules": [rand_value(2) for _ in range(rng.randint(0, 12))]},
             "budget": {"monthly": rng.choice(ATOMS)}, "account_names": rand_value(1)}
    return v


def json_safe(x):
    try:
        json.dumps(x, allow_nan=False)
        return True
    except (TypeError, ValueError):
        return False


# ------------------------------------------------ 1. 설정(⏰ 카드)
print("[설정 정리]")
crash, bad_shape, not_idem, not_json = 0, 0, 0, 0
for _ in range(N):
    raw = rand_settings()
    try:
        s = F.normalize_settings(raw)
        m = F.merge_settings(rand_settings(), raw)
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr(raw)[:200])
        continue
    for out in (s, m):
        ok = (set(out) == {"notify", "favorites", "auto_buy", "budget", "account_names"}
              and isinstance(out["auto_buy"]["enabled"], bool) and len(out["auto_buy"]["schedules"]) <= F.SCHED_MAX
              and len(out["favorites"]) <= F.FAV_MAX and isinstance(out["budget"]["monthly"], int)
              and 0 <= out["budget"]["monthly"] and all(isinstance(v, str) and 0 < len(v) <= 12 for v in out["account_names"].values()))
        bad_shape += not ok
        not_idem += F.normalize_settings(out) != out
        not_json += not json_safe(out)
check(crash == 0, f"엉뚱한 설정 {N}개: 멈추지 않음 ({crash}번 멈춤)")
check(bad_shape == 0, f"결과 형식·범위가 항상 올바름 ({bad_shape}건 틀림)")
check(not_idem == 0, f"두 번 정리해도 같음 ({not_idem}건 다름)")
check(not_json == 0, f"저장 가능한 JSON(NaN·무한대 없음) ({not_json}건)")

# ------------------------------------------------ 2. 화면 설정(⚙️)
print("[화면 설정 정리]")
crash = bad = 0
for _ in range(N):
    raw = rand_value()
    try:
        p = D.normalize_prefs(raw)
        mp = D.merge_prefs(D.normalize_prefs(rand_value()), raw) if hasattr(D, "merge_prefs") else p
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr(raw)[:200])
        continue
    for out in (p, mp):
        bad += not (set(out) == set(D.DEFAULT_PREFS) and len(out["hero_title"]) <= D.HERO_TITLE_MAX
                    and len(out["lucky_message"]) <= D.LUCKY_MESSAGE_MAX and json_safe(out)
                    and D.normalize_prefs(out) == out and "\n" not in out["hero_title"])
check(crash == 0, f"엉뚱한 화면 설정 {N}개: 멈추지 않음 ({crash})")
check(bad == 0, f"키·길이·멱등 항상 올바름 ({bad})")

# ------------------------------------------------ 3. 번호 입력
print("[번호 입력]")
crash = wrong = 0
for _ in range(N * 2):
    parts = []
    for _ in range(rng.choice([0, 3, 5, 6, 6, 6, 7, 12])):
        parts.append(rng.choice([str(rng.randint(-3, 50)), "auto", "AUTO", " auto ", "", "x", "1.5", "０"]))
    text = rng.choice([",".join(parts), " , ".join(parts), rng.choice(ATOMS)])
    try:
        out = D.normalize_lotto_manual(text)
    except D.DashboardInputError:
        continue
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr(text)[:120])
        continue
    cells = out.split(",")
    nums = [int(c) for c in cells if c != "auto"]
    wrong += not (len(cells) == 6 and all(c == "auto" or (c.isdigit() and 1 <= int(c) <= 45) for c in cells)
                  and len(nums) == len(set(nums)))
check(crash == 0, f"로또 번호 {N * 2}개: 입력 오류 외에는 멈추지 않음 ({crash})")
check(wrong == 0, f"통과한 값은 항상 6칸·1~45·중복 없음 ({wrong})")
crash = wrong = 0
for _ in range(N):
    g, d = rng.choice(ATOMS + [1, 2, 3, 4, 5, 6, "3"]), rng.choice(ATOMS + ["123456", "000000", "12345", "1234567", "12a456"])
    try:
        out = D.normalize_pension_manual(g, d)
    except D.DashboardInputError:
        continue
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr((g, d)))
        continue
    gg, dd = out.split(",")
    wrong += not (gg in "12345" and len(gg) == 1 and len(dd) == 6 and dd.isdigit())
check(crash == 0, f"연금 조·번호 {N}개: 입력 오류 외에는 멈추지 않음 ({crash})")
check(wrong == 0, f"통과한 값은 항상 1~5조·6자리 ({wrong})")

# ------------------------------------------------ 4. 원장(구매·당첨 기록) 가져오기·계산
print("[원장·계산]")
today = date(2026, 11, 29)
now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=9)))
crash = 0
for _ in range(N // 3):
    raw = [rand_value(1) if rng.random() < 0.4 else {
        "key": rng.choice(ATOMS), "acct": rng.choice(["account_1", "account_2", None, 5]),
        "kind": rng.choice(["buy", "win", "x", None]), "game": rng.choice(["lotto", "pension", "x", None]),
        "amount": rng.choice(ATOMS), "round": rng.choice(ATOMS + [1252, 343]), "info": rng.choice(ATOMS),
        "month": rng.choice(["2026-11", "", None, "x"]), "ts": rng.choice(ATOMS)} for _ in range(rng.randint(0, 30))]
    try:
        entries, _skipped = F.validate_ledger_entries(raw)
        I.luck_index(entries, today, "account_1")
        I.luck_index(entries, today)
        I.budget_status(entries, rand_value(1) if rng.random() < 0.3 else [], "account_1", now, rng.choice([0, 1000, 30000]), 1000)
        cl = I.claims(entries, today)
        I.claim_reminders_due(cl, rand_value(1) if rng.random() < 0.3 else {})
        I.weekly_report(entries, {"account_1": "아빠"}, today, {"account_1": 30000}, [], now)
        I.build_ics(today, now, schedules=[s for s in F.normalize_settings(rand_settings())["auto_buy"]["schedules"]],
                    labels={"account_1": "아빠"}, claim_list=cl)
        F.ledger_to_csv(entries, {"account_1": "아빠"})
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e)
check(crash == 0, f"깨진 원장 {N // 3}개로 운 지수·예산·수령·리포트·캘린더·CSV 계산: 멈추지 않음 ({crash})")

# ------------------------------------------------ 5. 문구·오류·시간
print("[문구·오류·시간]")
crash = bad = 0
for _ in range(N):
    v = rng.choice(ATOMS)
    try:
        t = F.safe_notify_text(v if isinstance(v, str) else str(v), 300)
        sc = F.scrub_text(v if isinstance(v, str) else str(v))
        fe = H.friendly_error(v)
        bo = H.error_backoff(rng.choice([-5, 0, 1, 2, 50, 10 ** 6]))
        bad += not (len(t) <= 300 and isinstance(sc, str) and isinstance(fe, str) and len(fe) <= 300
                    and 0 < bo <= 3600 and not math.isnan(bo))
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr(v)[:80])
check(crash == 0, f"알림 문구·오류 문구·대기 시간 {N}개: 멈추지 않음 ({crash})")
check(bad == 0, f"길이·범위가 항상 올바름 ({bad})")
crash = 0
for _ in range(500):
    sch = F.normalize_schedule(rand_value(2)) or {"time": rng.choice(["00:00", "23:59", "09:05"]), "days": [0]}
    when = now + timedelta(minutes=rng.randint(-20000, 20000))
    try:
        F.schedule_minutes_left(sch, when)
        F.due_schedules({"auto_buy": {"enabled": True, "schedules": [sch]}}, when, rand_value(1) if rng.random() < 0.3 else {})
        I.in_window(when, rng.choice([None, 0, 5, 6]), rng.randint(0, 23), rng.randint(0, 59), rng.choice([1, 60, 180]))
    except Exception as e:  # noqa: BLE001
        crash += 1
        if crash < 3:
            print("   crash:", type(e).__name__, e, repr(sch)[:120])
check(crash == 0, f"정기 구매 일정·시간 창 500개: 멈추지 않음 ({crash})")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
