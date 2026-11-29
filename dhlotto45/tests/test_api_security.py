"""실제 HTTP 요청으로 보는 보안 검사(v2.18.4). 포트 60099 로 직접 들어오는 사람과 HA 사이드바(Ingress)를 구분하는지.

- 모든 쓰기 API(POST/PUT/…)는 HA 밖에서 오면 403, HA 안이어도 보안 토큰(CSRF) 없으면 403
- 데이터를 내주는 GET API 는 HA 밖에서 오면 403
- 인증 없이 열리는 주소(/health 등)에는 실제 아이디·비밀번호·바꾼 이름이 없음
- 캘린더 주소는 비밀번호 없으면 401
- 너무 큰 요청은 413, 화면 응답에는 보안 헤더(CSP 등)

실행: python -X utf8 test_api_security.py   (네트워크·구매 없음)
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
os.environ["DHL_DATA_DIR"] = tempfile.mkdtemp(prefix="dhl_apisec_")

from fastapi.routing import APIRoute  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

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


async def _no_buy(*a, **k):
    raise AssertionError("구매 함수가 불리면 안 됨")


M.execute_button_purchase = M.execute_pension_purchase = M.execute_pension_manual_purchase = _no_buy
M.config["accounts"] = [{"username": "sampleid01", "password": "secretpw1"}, {"username": "sampleid02", "password": "secretpw2"}]
M.config["supervisor_token"] = ""


class Client:
    logged_in = True


M.accounts.clear()
for u in ("sampleid01", "sampleid02"):
    a = M.AccountData(u, "secretpw")
    a.client = Client()
    a.sensor_cache["lotto45_balance"] = {"state": 5000, "attributes": {}, "ts": 1}
    M.accounts[u] = a
M._write_json(F.SETTINGS_FILE, F.merge_settings(None, {"account_names": {"account_1": "아빠"}}))

LAN = TestClient(M.app, client=("203.0.113.5", 50000))      # 같은 와이파이의 다른 기기(포트 60099 직접)
ING = TestClient(M.app, client=("172.30.32.2", 50000))      # HA 사이드바(Ingress 프록시)
CSRF = {M.CSRF_HEADER if hasattr(M, "CSRF_HEADER") else "X-DHL-CSRF": M.DASHBOARD_CSRF_TOKEN}

routes = [(m, r.path) for r in M.app.routes if isinstance(r, APIRoute) for m in r.methods]
PUBLIC_GET = {"/", "/health", "/accounts", "/api/ingress", "/calendar.ics"}


def fill(path):
    return path.replace("{", "").replace("}", "")


# ------------------------------------------------ 1. 쓰기 API
print("[쓰기 API: HA 밖·토큰 없음 차단]")
writes = [(m, p) for m, p in routes if m not in ("GET", "HEAD")]
check(len(writes) >= 6, f"쓰기 API 수집 ({len(writes)}개)")
for m, p in writes:
    r = LAN.request(m, fill(p), json={})
    check(r.status_code == 403, f"{m} {p}: HA 밖에서 오면 403 ({r.status_code})")
    r = ING.request(m, fill(p), json={})
    check(r.status_code == 403, f"{m} {p}: HA 안이어도 보안 토큰 없으면 403 ({r.status_code})")

# ------------------------------------------------ 2. 데이터 GET API
print("[데이터 API: HA 밖 차단]")
gets = [p for m, p in routes if m == "GET" and p not in PUBLIC_GET and not p.startswith(("/docs", "/redoc", "/openapi"))]
check(len(gets) >= 10, f"데이터 API 수집 ({len(gets)}개)")
for p in gets:
    r = LAN.get(fill(p))
    check(r.status_code == 403, f"GET {p}: HA 밖에서 오면 403 ({r.status_code})")

# ------------------------------------------------ 3. 공개 주소에 개인정보 없음
print("[공개 주소]")
for p in ("/health", "/accounts", "/api/ingress"):
    r = LAN.get(p)
    body = r.text
    check(r.status_code == 200 and "sampleid" not in body and "secretpw" not in body and "아빠" not in body,
          f"GET {p}: 아이디·비밀번호·바꾼 이름 없음 ({r.status_code})")
r = LAN.get("/")
check("sampleid" not in r.text and "secretpw" not in r.text and M.DASHBOARD_CSRF_TOKEN not in r.text,
      f"GET / (HA 밖): 대시보드 보안 토큰·개인정보를 내주지 않음 ({r.status_code})")
r = LAN.get("/calendar.ics")
check(r.status_code == 401 and "Basic" in r.headers.get("WWW-Authenticate", ""), f"캘린더: 비밀번호 없으면 401 ({r.status_code})")
r = LAN.get("/calendar.ics", auth=("dhlotto", "wrong-password"))
check(r.status_code == 401, "캘린더: 비밀번호 틀리면 401")
r = LAN.get("/calendar.ics", auth=(M.CALENDAR_USER, M._calendar_secret()))
check(r.status_code == 200 and "BEGIN:VCALENDAR" in r.text and "sampleid" not in r.text, "캘린더: 맞는 비밀번호면 일정(아이디 없음)")

# ------------------------------------------------ 4. 크기 제한·보안 헤더
print("[크기 제한·보안 헤더]")
big = "x" * (F.SETTINGS_MAX_BODY + 10)
r = ING.put("/api/settings", content=big, headers={**CSRF, "Content-Type": "application/json"})
check(r.status_code == 413, f"너무 큰 설정 요청은 413 ({r.status_code})")
r = ING.put("/api/prefs", content="y" * 5000, headers={**CSRF, "Content-Type": "application/json"})
check(r.status_code == 413, f"너무 큰 화면 설정 요청은 413 ({r.status_code})")
r = ING.post("/api/purchase", json={"account": "account_1", "action": "rm -rf"}, headers=CSRF)
check(r.status_code in (400, 422), f"알 수 없는 구매 작업은 거부 ({r.status_code})")
r = ING.get("/")
csp = r.headers.get("Content-Security-Policy", "")
check(M.DASHBOARD_CSRF_TOKEN in r.text, "HA 사이드바로 열면 보안 토큰이 들어 있음(구매 가능)")
check(r.status_code == 200 and "default-src 'none'" in csp and "frame-ancestors 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0],
      "대시보드: CSP(스크립트는 nonce 만, 다른 사이트에 끼워 넣기 금지)")
check(r.headers.get("X-Content-Type-Options") == "nosniff", "대시보드: X-Content-Type-Options")
check("sampleid" not in r.text and "secretpw" not in r.text, "대시보드 HTML 에 실제 아이디·비밀번호 없음")
r = ING.get("/api/dashboard")
check(r.status_code == 200 and "sampleid" not in r.text and "secretpw" not in r.text, "대시보드 데이터에 실제 아이디·비밀번호 없음")
r = ING.get("/api/diagnostics")
check(r.status_code == 200 and "sampleid" not in r.text and "secretpw" not in r.text and "아빠" not in r.text,
      "진단 리포트(이슈에 공유): 아이디·비밀번호·바꾼 이름 없음")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
