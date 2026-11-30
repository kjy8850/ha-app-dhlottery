"""계정 표시 이름(v2.16.0) 테스트: Account_1 대신 원하는 이름으로 보이게, 실제 아이디는 계속 숨김.

- 이름 검증(길이·중복·다른 계정 기본 이름 흉내·잘못된 키), 비우면 기본 이름으로
- 실제 아이디가 든 이름은 저장 거부
- 화면·알림·캘린더는 바꾼 이름, HA 이벤트 account·/health·진단 정보는 Account_N 그대로(기존 자동화·공유 로그 호환)

실행: python -X utf8 test_names.py   (네트워크·구매 없음)
"""

import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
os.environ["DHL_DATA_DIR"] = tempfile.mkdtemp(prefix="dhl_names_")

import features as F  # noqa: E402
import main as M  # noqa: E402
from fastapi import HTTPException  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


# ------------------------------------------------ 1. 이름 검증
print("[이름 검증]")
n = F.normalize_account_names
check(n({"account_1": "  아빠  ", "account_2": "엄마"}) == {"account_1": "아빠", "account_2": "엄마"}, "앞뒤 공백 제거")
check(n({"account_1": "가" * 30})["account_1"] == "가" * F.ACCOUNT_NAME_MAX, "최대 12자")
check(n({"account_1": ""}) == {} and n({"account_1": None}) == {}, "빈 이름 → 기본 이름(저장 안 함)")
check(n({"account_1": "Account_2", "account_2": "account 1", "account_3": "ACCOUNT3"}) == {}, "다른 계정 기본 이름처럼 보이는 이름 거부")
check(n({"account_1": "아빠", "account_2": "아빠"}) == {"account_1": "아빠"}, "중복 이름은 하나만")
check(n({"account_0": "x", "account_x": "y", "username": "z", "account_10": "w"}) == {}, "잘못된 키 무시")
check(n("nope") == {} and n(None) == {}, "형식이 틀리면 빈 값")
s = F.merge_settings(None, {"account_names": {"account_1": "아빠"}})
check(s["account_names"] == {"account_1": "아빠"}, "설정에 저장")
s = F.merge_settings(s, {"account_names": {"account_2": "엄마"}})
check(s["account_names"] == {"account_1": "아빠", "account_2": "엄마"}, "다른 계정 이름 추가해도 기존 유지")
s = F.merge_settings(s, {"account_names": {"account_1": ""}})
check(s["account_names"] == {"account_2": "엄마"}, "비우면 그 계정만 기본 이름으로")
check(F.normalize_settings({})["account_names"] == {}, "기본값은 이름 없음")

# ------------------------------------------------ 2. 애드온 연동
print("[애드온 연동]")


class Client:
    logged_in = True


M.config["accounts"] = [{"username": "sampleid01", "password": "x"}, {"username": "sampleid02", "password": "y"}]
M.accounts.clear()
for u in ("sampleid01", "sampleid02"):
    a = M.AccountData(u, "pw")
    a.client = Client()
    M.accounts[u] = a
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"account_names": {"account_1": "아빠"}}))
check(M._aliases()["sampleid01"] == ("account_1", "아빠") and M._aliases()["sampleid02"] == ("account_2", "Account_2"),
      "바꾼 이름이 보이고, 안 바꾼 계정은 Account_N")
check(M._stable_aliases()["sampleid01"] == ("account_1", "Account_1"), "고정 이름은 그대로")
check(M._labels() == {"account_1": "아빠", "account_2": "Account_2"}, "알림·캘린더·리포트용 이름표")
check(M._alias_text("sampleid01 로그인 실패") == "아빠 로그인 실패", "화면 문구 속 실제 아이디 → 바꾼 이름")
check(M._alias_text("sampleid01 로그인 실패", stable=True) == "Account_1 로그인 실패", "진단용은 Account_N")

ev = M._event_account("아빠")
check(ev == {"account": "Account_1", "name": "아빠"}, f"HA 이벤트: account 는 Account_1 그대로(기존 자동화 호환), name 에 새 이름 ({ev})")
check(M._event_account("Account_2") == {"account": "Account_2", "name": "Account_2"}, "안 바꾼 계정 이벤트")

posts = []


async def fake_post(path, payload):
    posts.append((path, payload))
    return True


M._ha_post = fake_post
asyncio.run(M._notify_win("아빠", {"game": "lotto", "round": 1252, "info": "5등", "amount": 5000, "key": "k1"}))
evs = [p for p in posts if p[0] == "events/dhlotto45_win"]
check(evs and evs[0][1]["account"] == "Account_1" and evs[0][1]["name"] == "아빠", "당첨 이벤트에 두 이름 모두")
notes = [p for p in posts if p[0] == "services/persistent_notification/create"]
check(notes and "아빠" in notes[0][1]["title"] + notes[0][1]["message"], "당첨 알림은 바꾼 이름으로")
check(all("sampleid" not in json.dumps(p[1], ensure_ascii=False) for p in posts), "알림·이벤트에 실제 아이디 없음")


class Req:
    headers = {}
    client = type("C", (), {"host": "203.0.113.5"})()


h = asyncio.run(M.health(Req()))
check(set(h["accounts"]) == {"Account_1", "Account_2"}, "인증 없이 열리는 /health 는 Account_N(바꾼 이름 노출 안 함)")
acc = asyncio.run(M.list_accounts())
check([a["account"] for a in acc["accounts"]] == ["Account_1", "Account_2"], "/accounts 도 Account_N")
diag = asyncio.run(M._build_diagnostics())
check("Account_1" in diag and "아빠" not in diag and "sampleid" not in diag, "진단 정보(이슈에 공유)는 Account_N, 바꾼 이름·아이디 없음")

ics = M._calendar_body()
check("sampleid" not in ics, "캘린더에 실제 아이디 없음")


# ------------------------------------------------ 3. 저장 API: 실제 아이디 거부
print("[저장 API]")


class PutReq:
    def __init__(self, body):
        self._b = json.dumps(body).encode()
        self.headers = {"X-DHL-CSRF": M.DASHBOARD_CSRF_TOKEN, "X-Remote-User-Name": "tester"}
        self.client = type("C", (), {"host": "172.30.32.2"})()

    async def body(self):
        return self._b


def put(body):
    try:
        r = asyncio.run(M.api_put_settings(PutReq(body)))
        return 200, json.loads(r.body)
    except HTTPException as e:
        return e.status_code, e.detail


code, detail = put({"account_names": {"account_2": "sampleid02"}})
check(code == 400 and "아이디" in detail, f"실제 아이디 그대로는 거부 ({code})")
code, _ = put({"account_names": {"account_2": "my-SAMPLEID01-x"}})
check(code == 400, "다른 계정 아이디가 섞여도(대소문자 무관) 거부")
check(M._load_settings()["account_names"] == {"account_1": "아빠"}, "거부되면 저장 안 됨")
code, body = put({"account_names": {"account_2": "엄마"}})
check(code == 200 and body["account_names"] == {"account_1": "아빠", "account_2": "엄마"}, "정상 이름은 저장")
code, body = put({"account_names": {"account_1": ""}})
check(code == 200 and body["account_names"] == {"account_2": "엄마"} and M._aliases()["sampleid01"][1] == "Account_1",
      "비우면 Account_1 로 돌아감")

# ------------------------------------------------ 3-1. 설정은 바뀌었을 때만 다시 읽음
print("[설정 읽기 횟수]")
reads = {"n": 0}
_orig_read = M._read_json


def counting_read(name, default):
    if name == F.SETTINGS_FILE:
        reads["n"] += 1
    return _orig_read(name, default)


M._read_json = counting_read
for a in M.accounts.values():
    for i in range(80):
        a.sensor_cache[f"s{i}"] = {"state": f"v{i}", "attributes": {}, "ts": 1}


class DashReq:
    headers = {"X-Remote-User-Name": "x"}
    client = type("C", (), {"host": "172.30.32.2"})()


asyncio.run(M.api_dashboard(DashReq()))
check(reads["n"] <= 1, f"대시보드 한 번 열 때 설정 파일은 최대 1번만 읽음 ({reads['n']}번, 예전 161번)")
reads["n"] = 0
asyncio.run(M.api_dashboard(DashReq()))
check(reads["n"] == 0, "바뀌지 않았으면 다시 읽지 않음")
code, _ = put({"account_names": {"account_2": "할머니"}})
check(code == 200 and M._aliases()["sampleid02"][1] == "할머니", "저장하면 바로 새 이름(기억 비움)")
cfg = M._load_settings()
cfg["account_names"]["account_2"] = "변조"
check(M._aliases()["sampleid02"][1] == "할머니", "돌려받은 설정을 바꿔도 기억한 값은 그대로(복사본)")
M._read_json = _orig_read

# ------------------------------------------------ 3-2. 구매 완료 알림에 이번 주 누적
print("[구매 알림 누적]")
import time as _time  # noqa: E402
acc1 = M.accounts["sampleid01"]
_week = {"n": 0}


async def fake_buy(account, button_id):
    _week["n"] += 1
    now = _time.time() + 0.001
    account.sensor_cache["lotto45_purchase_error"] = {"state": "없음", "attributes": {}, "ts": now}
    account.sensor_cache["lotto45_latest_purchase"] = {"state": 1253, "attributes": {}, "ts": now}
    account.sensor_cache["lotto45_weekly_purchase_count"] = {"state": _week["n"], "attributes": {}, "ts": now}


_orig_buy = M.execute_button_purchase
M.execute_button_purchase = fake_buy
sent_msgs = []


async def fake_after(acc_label, action, label, status, message, source):
    sent_msgs.append(F.purchase_message(acc_label, label, status, message, source))


_orig_after, _orig_spawn = M._after_purchase, M._spawn
M._after_purchase = fake_after
M._spawn = lambda coro: asyncio.get_event_loop().create_task(coro)


async def five_presses():
    for _ in range(5):
        await M._run_dashboard_action(acc1, "lotto_auto_1", "로또 1매 자동", "button")
        await asyncio.sleep(0)


asyncio.run(five_presses())
bodies = [b for _t, b in sent_msgs]
check(len(bodies) == 5 and bodies[-1] == "로또 1매 자동 · 구매 완료: 1253회 · 이번 주 5/5매 [버튼]", f"마지막 알림 하나로 이번 주 5매를 알 수 있음 ({bodies[-1:]})")
check(bodies[0].endswith("이번 주 1/5매 [버튼]") and bodies[2].endswith("이번 주 3/5매 [버튼]"), "매번 누적이 늘어남")
check(acc1.last_action["message"].endswith("이번 주 5/5매"), "대시보드 구매 상태에도 누적 표시")
acc1.sensor_cache["lotto45_weekly_purchase_count"]["ts"] = 0  # 오래된 값
check(M._lotto_success_message(acc1, "구매 완료: 1253", _time.time()) == "구매 완료: 1253회", "구매 뒤 다시 읽지 못한 오래된 누적은 붙이지 않음")
check(M._lotto_success_message(acc1, "구매 완료", 0) == "구매 완료 · 이번 주 5/5매", "회차가 없어도 누적은 붙음")
M.execute_button_purchase, M._after_purchase, M._spawn = _orig_buy, _orig_after, _orig_spawn

# ------------------------------------------------ 4. 화면
print("[화면]")
page = open(os.path.join(HERE, "..", "app", "dashboard_page.py"), encoding="utf-8").read()
check("function renameAccount(acc)" in page and "onclick: function () { closeDrawer(); renameAccount(a); }" in page and 'cls: "tab rename"' not in page,
      "⚙️ 설정 안 '계정 이름'에서 계정마다 이름 바꾸기")
check('maxlength: "12"' in page[page.index("function renameAccount"):], "입력 12자 제한")
check('"default_label": _stable_aliases()[username][1]' in open(os.path.join(HERE, "..", "app", "main.py"), encoding="utf-8").read(),
      "대시보드에 기본 이름도 전달(되돌리기 안내)")
check("기존 자동화에는 영향이 없습니다" in page, "이벤트·로그는 그대로라는 안내")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
