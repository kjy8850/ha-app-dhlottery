"""재시작 내성(v2.15.0) 테스트: HA 재시작·애드온 재시작·정전 등 어떤 순간에 꺼졌다 켜져도 문제가 없는지.

- 파일: 쓰는 도중 꺼져도 깨지지 않음, 깨졌으면 백업으로 복구(손상본은 따로 보관)
- HA 가 재시작 중일 때 보낸 알림·이벤트·가계부 기록은 보관했다가 HA 가 돌아오면 보냄(애드온 재시작해도 유지)
- 구매 직후 재시작해도 예산 가드가 방금 지출을 기억, 가계부로 보내기 전 기록도 이어서 보냄
- 재시작 직후 정기 자동 구매: 로그인이 끝날 때까지 기다렸다가 사고, 두 번 사지 않음
- HA 재시작(MQTT birth 메시지) → 센서·버튼 다시 알림, 로그인 전이어도 버튼 등록
- 웹(대시보드·watchdog)은 로그인을 기다리지 않고 바로 뜸, 종료 신호를 받으면 정리 후 종료

실행: python -X utf8 test_restart.py   (실제 구매·네트워크 없음: 가짜 계정, 가짜 HA)
"""

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
DATA = tempfile.mkdtemp(prefix="dhl_restart_")
os.environ["DHL_DATA_DIR"] = DATA

import features as F  # noqa: E402
import main as M  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


def path(name):
    return os.path.join(DATA, name)


KST = F.KST if hasattr(F, "KST") else M.FT.now_kst().tzinfo

# ------------------------------------------------ 1. 파일: 원자적 저장·손상 복구
print("[파일 저장·손상 복구]")
M._write_json(F.LEDGER_FILE, [{"k": 1}])
M._write_json(F.LEDGER_FILE, [{"k": 1}, {"k": 2}])
check(json.load(open(path(F.LEDGER_FILE), encoding="utf-8")) == [{"k": 1}, {"k": 2}], "저장")
check(json.load(open(path(F.LEDGER_FILE) + ".bak", encoding="utf-8")) == [{"k": 1}], "바꾸기 전 내용을 .bak 으로 보관")
check(not os.path.exists(path(F.LEDGER_FILE) + ".tmp"), "임시파일 남기지 않음")

with open(path(F.LEDGER_FILE), "w", encoding="utf-8") as f:   # 정전으로 반쯤 쓰인 파일
    f.write('[{"k": 1}, {"k"')
got = M._read_json(F.LEDGER_FILE, [])
check(got == [{"k": 1}], f"깨진 원장 → 마지막 백업으로 복구 ({got})")
check(os.path.exists(path(F.LEDGER_FILE) + ".corrupt"), "손상본은 .corrupt 로 따로 보관(덮어쓰지 않음)")
check(json.load(open(path(F.LEDGER_FILE), encoding="utf-8")) == [{"k": 1}], "복구한 내용을 본 파일에 되돌려 둠")

open(path(F.STATE_FILE), "w").close()                          # 0바이트 파일(전원 차단 직후 흔함)
check(M._read_json(F.STATE_FILE, {"d": 1}) == {"d": 1}, "빈 파일 + 백업 없음 → 기본값")
check(os.path.exists(path(F.STATE_FILE) + ".corrupt") and not os.path.exists(path(F.STATE_FILE)),
      "빈 파일은 .corrupt 로 옮김(다음 저장이 새로 만든다)")
check(M._read_json("nothing.json", ["x"]) == ["x"] and not os.path.exists(path("nothing.json.corrupt")),
      "없는 파일 → 기본값(손상 처리 안 함)")
M._write_json("sensor_cache.json", {"v": 1})
M._write_json("sensor_cache.json", {"v": 2})
check(not os.path.exists(path("sensor_cache.json.bak")), "다시 만들 수 있는 센서 캐시는 백업 안 함")
M._save_prefs({"theme": "dark"})
M._save_prefs({"theme": "light"})
check(os.path.exists(path(M.PREFS_FILE) + ".bak") and isinstance(M._load_prefs(), dict), "대시보드 설정도 같은 방식")
src = open(os.path.join(HERE, "..", "app", "main.py"), encoding="utf-8").read()
wj = src[src.index("def _write_json"):src.index("def _load_settings")]
check("os.fsync(f.fileno())" in wj and wj.index("os.fsync(f.fileno())") < wj.index("os.replace(tmp, path)"),
      "디스크에 확실히 기록(fsync)한 뒤 바꿔 넣음")

# ------------------------------------------------ 2. HA 재시작 중 보낸 알림 → 보관 후 재전송
print("[HA 재시작 중 알림 보관]")
M._feature_state = {}
M.config["supervisor_token"] = "x"
replies, sent = [], []


async def fake_status(p, payload):
    sent.append((p, payload))
    return replies.pop(0) if replies else "ok"


M._ha_post_status = fake_status
replies[:] = ["retry"]
ok = asyncio.run(M._ha_post("services/persistent_notification/create", {"title": "🎉 당첨", "message": "5등"}))
check(ok is False and len(M._state()["outbox"]) == 1, "HA 가 응답 없으면 보관")
disk = json.load(open(path(F.STATE_FILE), encoding="utf-8"))
check(disk["outbox"][0]["path"] == "services/persistent_notification/create", "보관함은 /data 에 저장(애드온이 재시작해도 유지)")
replies[:] = ["fail"]
asyncio.run(M._ha_post("services/notify/bad", {"title": "x"}))
check(len(M._state()["outbox"]) == 1, "보내도 안 되는 요청(4xx)은 보관하지 않음")
replies[:] = ["retry"]
asyncio.run(M._ha_post("events/dhlotto45_purchase", {"a": 1}))
check(len(M._state()["outbox"]) == 2, "이벤트도 보관")

sent.clear()
replies[:] = ["retry"]
check(asyncio.run(M._flush_outbox()) == 0 and len(sent) == 1 and len(M._state()["outbox"]) == 2,
      "HA 가 아직 꺼져 있으면 첫 건만 확인하고 멈춤(두드리지 않음)")

M._feature_state = None                                          # 애드온 재시작 흉내: 디스크에서 다시 읽기
sent.clear()
replies[:] = []
check(asyncio.run(M._flush_outbox()) == 2, "HA 가 돌아오면 보관분을 보냄")
check([p for p, _ in sent] == ["services/persistent_notification/create", "events/dhlotto45_purchase"], "보낸 순서 유지")
check(M._state()["outbox"] == [] and json.load(open(path(F.STATE_FILE), encoding="utf-8"))["outbox"] == [], "보낸 뒤 비움")

M._state()["outbox"] = [{"path": "events/old", "payload": {}, "ts": time.time() - 25 * 3600}, {"bad": 1}, "x"]
sent.clear()
asyncio.run(M._flush_outbox())
check(sent == [] and M._state()["outbox"] == [], "24시간 지난 것·형식이 틀린 것은 버림")

for i in range(150):
    M._outbox_add(f"events/e{i}", {})
check(len(M._state()["outbox"]) == M.OUTBOX_MAX and M._state()["outbox"][0]["path"] == "events/e50", "최대 100건(오래된 것부터 버림)")
M._state()["outbox"] = [{"path": "events/a", "payload": {}, "ts": time.time()}]


async def status_adds_more(p, payload):
    M._outbox_add("events/new", {})                             # 보내는 도중 새 알림이 보관됨
    return "ok"


M._ha_post_status = status_adds_more
asyncio.run(M._flush_outbox())
check([x["path"] for x in M._state()["outbox"]] == ["events/new"], "보내는 도중 새로 보관된 건은 잃지 않음")
M._state()["outbox"] = []
M._ha_post_status = fake_status
check("await _flush_outbox()" in src[src.index("async def auto_buy_loop"):], "30초마다 보관함 확인")
check("if _startup_done:" in src[src.index("async def auto_buy_loop"):], "시작(로그인)이 끝나기 전에는 리포트·마감 알림을 보내지 않음")

# ------------------------------------------------ 3. 구매 직후 재시작: 예산 대기분·가계부 대기열
print("[구매 직후 재시작]")


class Client:
    def __init__(self, logged_in=True):
        self.logged_in = logged_in
        self.logins = 0
        self.login_ok = True

    async def async_login(self, manual=False):
        self.logins += 1
        if self.login_ok:
            self.logged_in = True
        else:
            raise RuntimeError("site down")


M.accounts.clear()
a1 = M.AccountData("sampleid01", "pw")
a1.client = Client()
a1.lotto_645 = object()
M.accounts["sampleid01"] = a1
M._ledger = F.Ledger([])
M._feature_state = {}
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"budget": {"monthly": 3000}}))
M._pending_spend = []
M._note_spend(a1, 3000)
check("예산" in M._budget_block_reason(a1, 1000), "구매 직후 예산 반영")
M._pending_spend = []                                            # 재시작: 메모리 비움
M._feature_state = None
check(M._budget_block_reason(a1, 1000) == "", "(복원 전에는 모름)")
M._restore_runtime_state()
check("예산" in M._budget_block_reason(a1, 1000), "재시작해도 원장에 잡히기 전 지출을 기억(예산 초과 구매 방지)")
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"budget": {"monthly": 0}, "household": {"enabled": True}}))

items = [{"key": "lotto:account_1:1253:0:1", "acct": "account_1", "kind": "buy", "game": "lotto", "amount": 1000,
          "round": 1253, "info": "", "month": "2026-11", "ts": 1}]


async def queue_then_restart():
    M._queue_household(items)
    M._household_task.cancel()                                   # 90초 안에 재시작
    try:
        await M._household_task
    except asyncio.CancelledError:
        pass


asyncio.run(queue_then_restart())
check(len(json.load(open(path(F.STATE_FILE), encoding="utf-8")).get("household_queue") or []) == 1, "가계부 대기열을 /data 에 저장")
M._household_queue.clear()
M._feature_state = None
M._household_task = None
M.FT.now_kst = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=KST)
sent.clear()


async def restore_and_flush():
    orig = M.asyncio.sleep

    async def no_sleep(_s):
        return None
    M.asyncio.sleep = no_sleep
    try:
        M._restore_runtime_state()
        await M._household_task
    finally:
        M.asyncio.sleep = orig


asyncio.run(restore_and_flush())
check(any(p == "services/kr_ledger/add_transaction" for p, _ in sent), "재시작 후 가계부 기록을 이어서 보냄")
check("household_queue" not in M._state(), "보낸 뒤 대기열 비움")

# ------------------------------------------------ 4. 재시작 직후 정기 자동 구매
print("[재시작 직후 정기 자동 구매]")
started, after = [], []
M._start_action = lambda account, action, source: started.append((account.username, action)) or None


async def fake_after(*a):
    after.append(a)


M._after_purchase = fake_after
M.is_purchase_available_now = lambda: True
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"auto_buy": {"enabled": True, "schedules": [
    {"id": "s1", "name": "월요일", "enabled": True, "account": "all", "action": "lotto_auto_1", "days": [0], "time": "09:00"}]}}))
mon = datetime(2026, 11, 30, 9, 1, tzinfo=KST)                   # 월요일 09:01
M.FT.now_kst = lambda: mon
M._feature_state = {}
M._startup_done = False
asyncio.run(M._auto_buy_tick())
check(started == [] and not M._state().get("auto_done"), "애드온이 막 켜져 로그인 중이면 기다림(건너뛰지 않음)")
M._startup_done = True
a1.client = Client(logged_in=False)
a1.client.login_ok = False
asyncio.run(M._auto_buy_tick())
check(started == [] and a1.client.logins == 1 and not M._state().get("auto_done"), "로그인 전이면 한 번 로그인해 보고, 안 되면 기다림")
a1.client.login_ok = True
asyncio.run(M._auto_buy_tick())
check(started == [("sampleid01", "lotto_auto_1")] and "s1:2026-11-30" in M._state()["auto_done"], "로그인되면 구매")
M._feature_state = None                                          # 구매 도중 재시작
asyncio.run(M._auto_buy_tick())
check(len(started) == 1, "재시작해도 같은 날 두 번 사지 않음(실행 전에 기록)")

started.clear()
M._feature_state = {}
a1.client = Client(logged_in=False)
a1.client.login_ok = False
M.FT.now_kst = lambda: mon.replace(minute=8, second=30)          # 실행 창 끝나기 1분 30초 전
asyncio.run(M._auto_buy_tick())
check(started == [] and "s1:2026-11-30" in M._state()["auto_done"] and after and after[-1][3] == "skipped",
      "창이 거의 끝나면 더 기다리지 않고 '건너뜀'으로 알림(늦게 몰아서 사지 않음)")
M._feature_state = {}
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"auto_buy": {"enabled": True, "schedules": [
    {"id": "p1", "name": "연금", "enabled": True, "account": "all", "action": "pension_auto_1", "days": [0], "time": "09:00"}]}}))
M.FT.now_kst = lambda: mon
a1.pension = object()
asyncio.run(M._auto_buy_tick())
check(started == [("sampleid01", "pension_auto_1")], "연금은 자체 로그인이라 로또 로그인을 기다리지 않음")
check(F.schedule_minutes_left({"time": "09:00"}, mon) == 9.0, "실행 창 남은 시간 계산")

# ------------------------------------------------ 5. HA 재시작(MQTT birth)·로그인 전 버튼
print("[HA 재시작 → MQTT]")


class Msg:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload.encode()


online = []
orig_online = M._mqtt_ha_online
M._mqtt_ha_online = lambda: online.append(1)
M.on_button_command(None, None, Msg("homeassistant/status", "online"))
M.on_button_command(None, None, Msg("homeassistant/status", "offline"))
check(online == [1], "HA 가 다시 켜지면(online) 센서·버튼 다시 알림, offline 은 무시")
M._mqtt_ha_online = orig_online

import mqtt_discovery as MD  # noqa: E402


class FakeMqtt:
    def __init__(self):
        self.subs, self.pubs, self.on_message = [], [], None

    def subscribe(self, topic):
        self.subs.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.pubs.append((topic, payload, retain))

        class R:
            rc = 0
        return R()


mc = MD.MQTTDiscovery("mqtt://core-mosquitto:1883")
mc.client = FakeMqtt()
mc.connected = True
M.mqtt_client = mc
registered = []


async def fake_register(account):
    registered.append(account.username)


orig_reg = M.register_buttons_for_account
M.register_buttons_for_account = fake_register
a1.client = Client(logged_in=False)
asyncio.run(M._mqtt_on_ready())
check(registered == ["sampleid01"], "로그인 전이어도 버튼 등록(시작 때 로그인이 늦어도 버튼이 사라지지 않음)")
check("homeassistant/status" in mc.subscriptions, "HA 상태(birth) 토픽 구독 — 재연결 때도 다시 구독")
M.register_buttons_for_account = orig_reg

# ------------------------------------------------ 6. 웹 먼저, 로그인은 뒤에서 / 종료 정리
print("[시작·종료 순서]")
order, saved = [], []


async def slow_init():
    order.append("init-start")
    await asyncio.sleep(0.5)                                     # 동행복권이 느린 상황
    M.accounts.clear()
    acc = M.AccountData("sampleid02", "pw")
    acc.client = Client()
    M.accounts["sampleid02"] = acc
    order.append("init-done")
    return True


async def fake_bg(account):
    order.append("bg:" + account.username)
    await asyncio.sleep(3600)


async def fake_loop():
    await asyncio.sleep(3600)


async def fake_cleanup():
    order.append("cleanup")


M.init_clients, M.background_tasks_for_account, M.auto_buy_loop, M.cleanup_clients = slow_init, fake_bg, fake_loop, fake_cleanup
M._save_sensor_cache = lambda: saved.append(1)
M._startup_done = False


class Req:
    headers = {}


async def run_lifespan():
    t0 = time.monotonic()
    async with M.lifespan(M.app):
        up = time.monotonic() - t0
        h1 = await M.health(Req())
        await asyncio.sleep(0.8)
        h2 = await M.health(Req())
    return up, h1, h2


up, h1, h2 = asyncio.run(run_lifespan())
check(up < 0.3, f"웹(대시보드·/health)은 로그인을 기다리지 않고 바로 뜸 ({up:.2f}초)")
check(h1["starting"] is True and h2["starting"] is False, "/health·대시보드에 '시작 중' 표시 후 해제")
check(order[:3] == ["init-start", "init-done", "bg:sampleid02"], f"로그인 끝난 뒤 계정 주기 작업 시작 ({order})")
check(saved == [1] and order[-1] == "cleanup", "종료할 때 마지막 센서 값 저장·연결 정리")

run_sh = open(os.path.join(HERE, "..", "run.sh"), encoding="utf-8").read()
check("\nexec python3 -u /app/main.py" in run_sh, "run.sh 가 exec 로 실행 → 종료 신호(SIGTERM)가 파이썬에 전달")
cfg = open(os.path.join(HERE, "..", "config.yaml"), encoding="utf-8").read()
check("\ntimeout: 20\n" in cfg and "timeout_graceful_shutdown=5" in src, "정리할 시간 확보(5초 안에 연결 정리, 20초 뒤 강제 종료)")
page = open(os.path.join(HERE, "..", "app", "dashboard_page.py"), encoding="utf-8").read()
check('if (data.starting)' in page and 'starting: "' in page, "대시보드에 '시작하는 중' 안내")
check("IN.in_window(now, 6, 9, 0, 180)" in src and "IN.in_window(now, 5, 18, 0, 90)" in src,
      "주간 리포트(일 09~12시)·마감 알림(토 18:00~19:30) 창을 넓혀 재시작이 겹쳐도 놓치지 않음")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
