"""동행복권 서버와의 통신이 '평범한 웹 사용자'처럼 보이는지 검사(가짜 서버, 실제 접속·구매 없음).

실행: python -X utf8 test_traffic.py
1. 브라우저 헤더: 페이지 이동·데이터 요청·폼 제출을 실제 크롬처럼 구분, 크롬 버전이 날짜에 맞음
2. TLS 인증서 검증이 켜져 있음
3. 로그인 보호: 최소 간격·시간당 횟수·비밀번호 오류 시 점점 길게 쉬고 3번이면 멈춤, 재시작해도 유지
4. 세션이 만료됐을 때만 한 번 다시 로그인(네트워크 오류로는 로그인하지 않음)
5. 오류가 이어지면 1분 → 2분 → … 최대 1시간으로 쉬어 감
6. 추첨이 끝난 회차 정보는 한 번만 가져옴
"""

import asyncio
import os
import ssl
import sys
import tempfile
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
os.environ.setdefault("DHL_DATA_DIR", tempfile.mkdtemp(prefix="dhl_traffic_"))

import dh_http as H  # noqa: E402
import dh_lottery_client as C  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  FAIL:", label)


# ------------------------------------------------ 1. browser headers
print("[브라우저 헤더]")
check(H.chrome_major(date(2025, 12, 2)) == 143 and H.chrome_major(date(2026, 11, 29)) == 154, "크롬 버전이 날짜에 맞게 올라감(최신보다 한 단계 낮게)")
vs = [H.chrome_major(date(2026, 1, 1) .replace(month=m)) for m in range(1, 13)]
check(all(b >= a for a, b in zip(vs, vs[1:])) and H.chrome_major(date(2040, 1, 1)) == 143 + H._CHROME_MAX_AHEAD, "버전은 줄지 않고 상한 있음")
ident = H.browser_identity(date(2026, 11, 29))
check('Chrome/154.0.0.0' in ident["User-Agent"] and 'v="154"' in ident["sec-ch-ua"] and "HeadlessChrome" not in ident["User-Agent"],
      "User-Agent 와 Client Hints 버전이 일치")
check(set(ident) == {"User-Agent", "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform", "Accept-Language"}, "공통 헤더는 브라우저 정보만")
nav0 = H.nav_headers(None, user_click=False)
check(nav0["Sec-Fetch-Site"] == "none" and "Referer" not in nav0 and "Sec-Fetch-User" not in nav0 and nav0["Sec-Fetch-Mode"] == "navigate", "주소창으로 연 첫 페이지")
nav = H.nav_headers("https://www.dhlottery.co.kr/")
check(nav["Sec-Fetch-Site"] == "same-origin" and nav["Referer"].endswith("/") and nav["Sec-Fetch-User"] == "?1", "링크로 이동한 페이지")
xhr = H.xhr_headers("https://www.dhlottery.co.kr/mypage/home")
check(xhr["X-Requested-With"] == "XMLHttpRequest" and xhr["Sec-Fetch-Mode"] == "cors" and xhr["Sec-Fetch-Dest"] == "empty"
      and "application/json" in xhr["Accept"] and "Upgrade-Insecure-Requests" not in xhr and "Origin" not in xhr and "Content-Type" not in xhr,
      "조회 API 는 화면 안 데이터 요청처럼(GET 에 Origin·Content-Type 없음)")
form = H.form_post_headers(H.DH_URL, f"{H.DH_URL}/login")
check(form["Origin"] == H.DH_URL and form["Content-Type"] == "application/x-www-form-urlencoded" and form["Sec-Fetch-Mode"] == "navigate", "로그인은 폼 제출처럼")
check(H.referer_for("mypage/selectUserMndp.do").endswith("/mypage/home") and H.referer_for("lt645/selectPstLt645Info.do").endswith("/lt645/result")
      and H.referer_for("other.do") == f"{H.DH_URL}/", "조회 API 의 Referer 는 그 기능이 있는 화면")
check(H.PURCHASE_HEADERS["Referer"] == f"{H.DH_URL}/login" and H.PURCHASE_HEADERS["Origin"] == H.DH_URL, "구매 요청 헤더는 검증된 값 그대로 고정")

ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/131.0.0.0 Safari/537.36"
check(H.unheadless_user_agent(ua) == ua.replace("HeadlessChrome", "Chrome") and "Headless" not in H.unheadless_user_agent(ua), "연금 구매 브라우저: Headless 표시만 지움(버전·OS 그대로)")
src_pen = open(os.path.join(HERE, "..", "app", "dh_pension_browser.py"), encoding="utf-8").read()
check("await self._look_like_regular_chrome(tab, cdp_network)" in src_pen
      and src_pen.index("_look_like_regular_chrome(tab, cdp_network)") < src_pen.index("await self._login(tab)"), "로그인 전에 브라우저 표시 조정")

# ------------------------------------------------ 2. TLS
print("[TLS 인증서 검증]")
ctx = H.ssl_context()
check(ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname, "인증서·호스트 이름 검증 켜짐")
src_client = open(os.path.join(HERE, "..", "app", "dh_lottery_client.py"), encoding="utf-8").read()
check("ssl=False" not in src_client and "H.ssl_context()" in src_client, "동행복권 접속에 검증을 끄는 코드 없음")

# ------------------------------------------------ 3. login guard
print("[로그인 보호]")


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


clk = Clock()
saved = {}
g = H.LoginGuard("fp1", clock=clk, on_change=lambda d: saved.update(d))
check(g.block_reason() == "", "처음엔 로그인 가능")
g.record_attempt()
check("초 뒤" in g.block_reason() and "초 뒤" in g.block_reason(manual=True), "90초 안에는 다시 로그인 안 함(직접 눌러도)")
clk.t += H.MIN_LOGIN_GAP
check(g.block_reason() == "", "90초 지나면 가능")
for _ in range(H.MAX_LOGINS_PER_HOUR - 1):
    g.record_attempt()
    clk.t += H.MIN_LOGIN_GAP
check("한 시간" in g.block_reason(), "한 시간에 6번까지만")
clk.t += 3600
check(g.block_reason() == "", "한 시간 지나면 다시 가능")
g.record_attempt()
g.record_credential_failure()
clk.t += H.MIN_LOGIN_GAP
check("분 쉬는 중" in g.block_reason() and g.block_reason(manual=True) == "", "비밀번호 오류 1번 → 30분 쉼(직접 누르면 시도 가능)")
clk.t += H.CRED_BACKOFF[0]
g.record_attempt()
g.record_credential_failure()
clk.t += H.CRED_BACKOFF[0] + 60
check("분 쉬는 중" in g.block_reason(), "2번 → 2시간 쉼")
clk.t += H.CRED_BACKOFF[1]
g.record_attempt()
g.record_credential_failure()
clk.t += 10 * 3600
check("멈췄습니다" in g.block_reason() and g.locked, "3번 연속이면 자동 로그인 멈춤(계정 잠김 방지)")
check(g.block_reason(manual=True) == "", "멈춘 뒤에도 사용자가 직접 '다시 로그인'은 가능")
g2 = H.LoginGuard("fp1", state=dict(saved), clock=clk)
check(g2.locked and g2.cred_failures == 3, "재시작해도 멈춘 상태 유지(워치독 재시작으로 잠금 우회 안 됨)")
g3 = H.LoginGuard("fp2", state=dict(saved), clock=clk)
check(not g3.locked and g3.cred_failures == 0 and g3.block_reason() == "", "비밀번호를 바꾸면 제한이 풀림")
g2.record_success()
check(not g2.locked and g2.cred_failures == 0 and g2.blocked_until == 0, "로그인 성공하면 초기화")
check(H.credential_fingerprint("sampleid01", "pw") != H.credential_fingerprint("sampleid01", "pw2")
      and "pw" not in H.credential_fingerprint("sampleid01", "pw") and len(H.credential_fingerprint("a", "b")) == 16, "비밀번호 지문은 복원 불가한 해시")
check([H.error_backoff(n) for n in range(1, 9)] == [60, 120, 240, 480, 960, 1920, 3600, 3600], "오류 재시도 간격 1분→2분→…→1시간")

# ------------------------------------------------ 4. client against a fake server
print("[가짜 동행복권 서버]")
from Crypto.PublicKey import RSA  # noqa: E402

_key = RSA.generate(1024)


class FakeResp:
    def __init__(self, url, json_data=None, text="", status=200):
        self.url, self._json, self._text, self.status, self.reason, self.history = url, json_data, text, status, "OK", []

    async def json(self, content_type="application/json"):
        if self._json is None:
            raise ValueError("not json (HTML login page)")
        return self._json

    async def text(self):
        return self._text

    async def read(self):
        return b""


class FakeReq:
    def __init__(self, resp):
        self.resp = resp

    def __await__(self):
        async def _r():
            return self.resp
        return _r().__await__()

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def __init__(self, server):
        self.server, self.closed = server, False

    def get(self, url, params=None, headers=None, allow_redirects=True):
        self.server.calls.append(("GET", url, headers or {}))
        return FakeReq(self.server.respond("GET", url))

    def post(self, url, data=None, headers=None, allow_redirects=True, **kw):
        self.server.calls.append(("POST", url, headers or {}))
        return FakeReq(self.server.respond("POST", url))

    async def close(self):
        self.closed = True


class FakeServer:
    def __init__(self):
        self.calls = []
        self.login_ok = True
        self.api = []          # 차례로 돌려줄 조회 응답: "ok" | "html" | "neterr"

    def respond(self, method, url):
        if "selectRsaModulus" in url:
            return FakeResp(url, {"data": {"rsaModulus": format(_key.n, "x"), "publicExponent": format(_key.e, "x")}})
        if "securityLoginCheck" in url:
            return FakeResp(H.DH_URL + ("/login/loginSuccess.do" if self.login_ok else "/login?loginFail=Y"), text="ok")
        if "selectUserMndp" in url or "selectMyLotteryledger" in url:
            kind = self.api.pop(0) if self.api else "ok"
            if kind == "neterr":
                raise C.aiohttp.ClientConnectionError("connection reset")
            if kind == "html":
                return FakeResp(url, None, text="<html>login</html>")
            return FakeResp(url, {"data": {"list": []}})
        return FakeResp(url, text="<html></html>")

    def logins(self):
        return sum(1 for m, u, _h in self.calls if "securityLoginCheck" in u)


def make_client(server, clk):
    async def build():
        c = C.DhLotteryClient("sampleid01", "pw")
        await c.session.close()
        return c
    c = asyncio.run(build())
    c.login_guard = H.LoginGuard("x", clock=clk)

    def fake_create():
        if not c.session or c.session.closed:
            c.session = FakeSession(server)
    c._create_session = fake_create
    c.session = FakeSession(server)
    return c


clk = Clock()
srv = FakeServer()
cl = make_client(srv, clk)
asyncio.run(cl.async_login())
order = [u.replace(H.DH_URL, "") for _m, u, _h in srv.calls]
check(order[:4] == ["/", "/user.do?method=login", "/login/selectRsaModulus.do", "/login/securityLoginCheck.do"],
      f"로그인 순서가 브라우저와 같음(메인 → 로그인 화면 → 키 → 제출) {order[:4]}")
hdr = {u.replace(H.DH_URL, ""): h for _m, u, h in srv.calls}
check(hdr["/"]["Sec-Fetch-Site"] == "none" and hdr["/user.do?method=login"]["Referer"] == f"{H.DH_URL}/", "첫 화면·로그인 화면 이동 헤더")
check(hdr["/login/selectRsaModulus.do"]["X-Requested-With"] == "XMLHttpRequest", "키 요청은 화면 안 데이터 요청")
check(hdr["/login/securityLoginCheck.do"]["Origin"] == H.DH_URL and hdr["/login/securityLoginCheck.do"]["Sec-Fetch-Mode"] == "navigate", "로그인 제출은 폼 제출")
check(cl.logged_in and srv.logins() == 1, "로그인 1번")

srv.calls.clear()
asyncio.run(cl.async_get_with_login("mypage/selectUserMndp.do", {"_": 1}))
m, u, h = srv.calls[0]
check(h.get("Referer", "").endswith("/mypage/home") and h.get("X-Requested-With") == "XMLHttpRequest", "조회는 마이페이지 화면에서 부르는 것처럼")

print("[다시 로그인 규칙]")
srv.calls.clear()
srv.api = ["neterr"]
try:
    asyncio.run(cl.async_get_with_login("mypage/selectUserMndp.do", {"_": 1}))
    check(False, "네트워크 오류는 오류로 끝")
except C.DhLotteryError:
    check(srv.logins() == 0, "네트워크 오류로는 다시 로그인하지 않음(예전: 실패마다 최대 2번 재로그인)")
clk.t += H.MIN_LOGIN_GAP
srv.calls.clear()
srv.api = ["html", "ok"]
asyncio.run(cl.async_get_with_login("mypage/selectUserMndp.do", {"_": 1}))
check(srv.logins() == 1, "세션 만료(HTML 응답)면 한 번 다시 로그인 후 성공")
clk.t += H.MIN_LOGIN_GAP
srv.calls.clear()
srv.api = ["html", "html", "html"]
try:
    asyncio.run(cl.async_get_with_login("mypage/selectUserMndp.do", {"_": 1}, retry=5))
    check(False, "계속 HTML 이면 오류")
except C.DhLotteryError:
    check(srv.logins() == 1, f"계속 실패해도 요청 하나에 재로그인은 최대 1번 ({srv.logins()})")
srv.calls.clear()
srv.api = ["html"]
try:
    asyncio.run(cl.async_get_with_login("mypage/selectUserMndp.do", {"_": 1}))
except C.DhLotteryError as e:
    check(srv.logins() == 0 and "초 뒤" in str(e), "90초 안 재로그인은 서버에 보내지 않고 이유를 알려 줌")

print("[비밀번호 오류]")
clk2 = Clock()
srv2 = FakeServer()
srv2.login_ok = False
cl2 = make_client(srv2, clk2)
msgs = []
for i in range(4):
    try:
        asyncio.run(cl2.async_login())
    except C.DhLotteryError as e:
        msgs.append(str(e))
    clk2.t += 30 * 3600
check(srv2.logins() == 3, f"비밀번호가 틀리면 3번에서 멈춤(4번째는 서버에 안 보냄) ({srv2.logins()})")
check("아이디·비밀번호를 확인" in msgs[0] and "멈췄습니다" in msgs[-1], "한국어 안내: 확인 요청 → 자동 로그인 멈춤")
check(all("Login failed" not in m for m in msgs), "영어 오류 문구 없음")
srv2.login_ok = True
asyncio.run(cl2.async_login(manual=True))
check(cl2.logged_in and not cl2.login_guard.locked, "사용자가 직접 '다시 로그인' → 성공하면 풀림")

# ------------------------------------------------ 5. background loop & round cache
print("[주기 동작]")
import main as M  # noqa: E402
import dh_lotto_645 as L  # noqa: E402


class FakeLottoClient:
    def __init__(self):
        self.n = 0

    async def async_get(self, path, params):
        self.n += 1
        r = params.get("srchLtEpsd", 1252)
        return {"list": [{"ltEpsd": r, "tm1WnNo": 1, "tm2WnNo": 2, "tm3WnNo": 3, "tm4WnNo": 4, "tm5WnNo": 5, "tm6WnNo": 6,
                          "bnsWnNo": 7, "ltRflYmd": "20261128"}]}


fc = FakeLottoClient()
lt = L.DhLotto645(fc)
L.DhLotto645._latest_shared = None
for _ in range(5):
    asyncio.run(lt.async_get_round_info(1250))
asyncio.run(lt.async_get_round_info(None))
asyncio.run(lt.async_get_round_info(None))
check(fc.n == 2, f"같은 회차 5번 → 서버 요청 1번, 최신 회차는 10분 안에 1번 ({fc.n})")
fc2 = FakeLottoClient()
asyncio.run(L.DhLotto645(fc2).async_get_round_info(None))
check(fc2.n == 0, "최신 회차는 다른 계정도 함께 씀(계정 수만큼 늘지 않음)")
L.DhLotto645._latest_shared = (L.DhLotto645._latest_shared[0] - 601, L.DhLotto645._latest_shared[1])
asyncio.run(lt.async_get_round_info(None))
check(fc.n == 3, "10분이 지나면 최신 회차를 다시 확인(새 추첨 반영)")

delays, calls = [], {"n": 0}


class Acc:
    username = "sampleid01"
    client = None
    closed_snapshot_done = True
    prev_round_result_synced_when_unavailable = True


async def flaky(account, force=False):
    calls["n"] += 1
    if calls["n"] <= 4:
        raise RuntimeError("site maintenance")


async def fake_sleep(sec):
    delays.append(sec)
    if len(delays) >= 7:
        raise asyncio.CancelledError()


orig = (M.update_sensors_for_account, M.asyncio.sleep, M.is_purchase_available_now, M.compute_poll_delay)
M.update_sensors_for_account = flaky
M.asyncio.sleep = fake_sleep
M.is_purchase_available_now = lambda: True
M.compute_poll_delay = lambda base: 3600.0
try:
    asyncio.run(M.background_tasks_for_account(Acc()))
except asyncio.CancelledError:
    pass
finally:
    M.update_sensors_for_account, M.asyncio.sleep, M.is_purchase_available_now, M.compute_poll_delay = orig
check(calls["n"] >= 5, "로그인 전이어도 멈추지 않고 주기적으로 다시 시도(예전: 재시작 전까지 멈춤)")
check(delays[1:6] == [60, 120, 240, 480, 3600.0], f"오류가 이어지면 1→2→4→8분, 성공하면 평소 주기로 ({delays})")

src_main = open(os.path.join(HERE, "..", "app", "main.py"), encoding="utf-8").read()
check("await account.client.async_login(manual=True)" in src_main, "대시보드 '다시 로그인'은 사용자 동작으로 표시")
_prep = src_main[src_main.index("def _prepare_account"):src_main.index("async def init_clients")]
_init = src_main[src_main.index("async def init_account"):src_main.index("def _prepare_account")]
check("_attach_login_guard(account)" in _prep and _init.index("_prepare_account(account)") < _init.index("async_login()"),
      "로그인 보호 상태를 불러온 뒤 첫 로그인")


# ------------------------------------------------ 6. messages people can act on
print("[사람이 읽는 오류 문구]")
fe = H.friendly_error
check("응답이 늦어" in fe("[ERROR] page fetch failed: TimeoutError()") and "다시 시도" in fe("Connection timeout"), "시간 초과 → 다음 주기에 자동 재시도 안내")
check("연결하지 못했습니다" in fe("Cannot connect to host www.dhlottery.co.kr:443"), "연결 실패 → 인터넷·점검 안내")
check("날짜·시간" in fe("SSLCertVerificationError: CERTIFICATE_VERIFY_FAILED"), "인증서 실패 → 기기 시간 확인 + 보호 이유")
check("점검 중" in fe("[ERROR] Failed to parse API response: Expecting value"), "응답 형식 오류 → 점검 안내")
check(fe("[ERROR] 주간 구매 한도(5게임)에 도달했습니다.") == "주간 구매 한도(5게임)에 도달했습니다.", "이미 한국어면 그대로([ERROR] 표시만 제거)")
check(len(fe("x" * 1000)) < 200 and fe(None).startswith("동행복권"), "길이 제한·빈 값")
src_main = open(os.path.join(HERE, "..", "app", "main.py"), encoding="utf-8").read()
blk = src_main[src_main.index("    except DhLotteryError as e:\n        # 세션이 끊긴 경우"):]
blk = blk[:blk.index("    except Exception as e:")]
check("session_lost = isinstance(e, DhAPIError)" in blk and "if account.client and session_lost:" in blk,
      "시간 초과·연결 오류로는 로그아웃 처리하지 않음(다음 주기 불필요한 로그인 방지)")
for eng in ('"Please enter manual numbers"', '"Duplicate numbers"', 'Must provide 6 values', 'Numbers must be 1-45'):
    check(eng not in src_main, f"영어 구매 오류 문구 제거: {eng}")
src_l = open(os.path.join(HERE, "..", "app", "dh_lotto_645.py"), encoding="utf-8").read()
check("Insufficient balance" not in src_l and "Purchase time not available" not in src_l and "결제 없음" in src_l,
      "로또 구매 오류는 한국어 + 결제 여부 안내")

print("[알림 서비스 고르기]")
M.config["supervisor_token"] = "x"


async def fake_get(path):
    return [{"domain": "notify", "services": {"mobile_app_pixel": {}, "kakao_me": {}, "notify": {}, "send_message": {},
                                                 "persistent_notification": {}, "bad;name": {}}},
            {"domain": "light", "services": {"turn_on": {}}}]


M._ha_get = fake_get
_oh = M._client_host
M._client_host = lambda req: "172.30.32.2"


class R2:
    headers = {}
    client = type("C", (), {"host": "172.30.32.2"})()


import json as _json  # noqa: E402
r = asyncio.run(M.api_notify_services(R2()))
svcs = _json.loads(r.body)["services"]
check(svcs == ["notify.kakao_me", "notify.mobile_app_pixel"], f"HA 알림 서비스 목록(설정에 쓸 수 있는 것만) {svcs}")
M._client_host = _oh
page = open(os.path.join(HERE, "..", "app", "dashboard_page.py"), encoding="utf-8").read()
check('list: "dhl-notify-services"' in page and "nServiceHint" in page, "알림 서비스 칸에서 목록으로 고르기")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
