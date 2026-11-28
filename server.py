#!/usr/bin/env python3
"""Touchline shared paper-play server. Standard-library only."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import hmac
import http.cookies
import json
import os
from pathlib import Path
import secrets
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DATA_FILE = Path(os.environ.get("PAPERPLAY_DATA_FILE", str(ROOT / "paperplay-data.json")))
ACCESS_CODE = os.environ.get("PAPERPLAY_ACCESS_CODE", "SERXHOBET")
HOST = os.environ.get("PAPERPLAY_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", os.environ.get("PAPERPLAY_PORT", "8000")))
LEAGUES = [
    ("eng.1", "Liga Premier", "🏴"),
    ("esp.1", "La Liga", "🇪🇸"),
    ("ita.1", "Serie A", "🇮🇹"),
    ("ger.1", "Bundesliga", "🇩🇪"),
    ("fra.1", "Ligue 1", "🇫🇷"),
]
STATE_LOCK = threading.RLock()
SESSIONS: dict[str, float] = {}
SCORE_LOCK = threading.Lock()
SCORE_CACHE: dict = {"at": 0.0, "matches": [], "error": False}


def load_state() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        balance = max(0, float(data.get("balance", 10000)))
        bets = data.get("bets", [])
        return {"balance": balance, "bets": bets if isinstance(bets, list) else []}
    except (OSError, ValueError, TypeError):
        return {"balance": 10000, "bets": []}


def save_state(state: dict) -> None:
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def team_logo(team: dict) -> str:
    logo = team.get("logo", "")
    return logo if logo.startswith("https://a.espncdn.com/") else ""


def fetch_league(entry: tuple[str, str, str], date: str) -> list[dict]:
    code, league, flag = entry
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/scoreboard?dates={date}"
    request = Request(url, headers={"User-Agent": "Touchline-PaperPlay/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    output = []
    for event in payload.get("events", []):
        comp = (event.get("competitions") or [{}])[0]
        competitors = comp.get("competitors", [])
        home = next((team for team in competitors if team.get("homeAway") == "home"), None)
        away = next((team for team in competitors if team.get("homeAway") == "away"), None)
        if not home or not away:
            continue
        ht, at = home.get("team", {}), away.get("team", {})
        state = (((comp.get("status") or {}).get("type") or {}).get("state")
                 or (((event.get("status") or {}).get("type") or {}).get("state")) or "pre")
        event_date = event.get("date", "")
        try:
            kickoff = dt.datetime.fromisoformat(event_date.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
        except (ValueError, AttributeError):
            kickoff = "—"
        clock = ((comp.get("status") or {}).get("displayClock")
                 or (event.get("status") or {}).get("displayClock") or "LIVE")
        output.append({
            "id": str(event.get("id", "")), "league": league, "flag": flag,
            "home": ht.get("displayName", "Home"), "away": at.get("displayName", "Away"),
            "ha": ht.get("abbreviation", "HOM"), "aa": at.get("abbreviation", "AWY"),
            "hLogo": team_logo(ht), "aLogo": team_logo(at),
            "score": [int(float(home.get("score") or 0)), int(float(away.get("score") or 0))],
            "state": state, "minute": clock,
            "status": "PËRFUNDUAR" if state == "post" else "NË VIJIM",
            "kickoff": kickoff,
        })
    return output


def get_matches() -> tuple[list[dict], bool]:
    now = time.monotonic()
    if now - SCORE_CACHE["at"] < 5:
        return SCORE_CACHE["matches"], SCORE_CACHE["error"]
    with SCORE_LOCK:
        now = time.monotonic()
        if now - SCORE_CACHE["at"] < 5:
            return SCORE_CACHE["matches"], SCORE_CACHE["error"]
        date = dt.datetime.now().strftime("%Y%m%d")
        matches: list[dict] = []
        failures = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(fetch_league, league, date) for league in LEAGUES]
            for future in futures:
                try:
                    matches.extend(future.result(timeout=10))
                except Exception:
                    failures += 1
        matches.sort(key=lambda match: {"in": 0, "pre": 1, "post": 2}.get(match["state"], 3))
        error = failures == len(LEAGUES)
        if not error or not SCORE_CACHE["matches"]:
            SCORE_CACHE.update(at=time.monotonic(), matches=matches, error=error)
        else:
            SCORE_CACHE["at"] = time.monotonic()
        return SCORE_CACHE["matches"], SCORE_CACHE["error"]


def grades(bet: dict, score: list[int]) -> bool:
    home, away = score
    total = home + away
    pick = bet.get("pick", "")
    market = bet.get("marketId", "result")
    if market == "result":
        return home > away if pick == "1" else home == away if pick == "X" else away > home
    if market == "double":
        return home >= away if pick == "1X" else home != away if pick == "12" else away >= home
    if market == "btts":
        return (home > 0 and away > 0) if pick == "Yes" else (home == 0 or away == 0)
    if market == "goals":
        import re
        match = re.search(r"[\d.]+", pick)
        line = float(match.group()) if match else 0
        return total > line if pick.startswith("Over") else total < line
    return False


def settle(state: dict, matches: list[dict]) -> bool:
    by_id = {match["id"]: match for match in matches}
    changed = False
    for bet in state["bets"]:
        match = by_id.get(str(bet.get("matchId", "")))
        if not match or match["state"] != "post" or bet.get("status") not in ("Open", "Në pritje"):
            continue
        won = grades(bet, match["score"])
        bet["status"] = "Fitues" if won else "Humbës"
        bet["result"] = " : ".join(map(str, match["score"]))
        if won:
            state["balance"] += float(bet.get("stake", 0)) * float(bet.get("odd", 0))
        changed = True
    return changed


class Handler(SimpleHTTPRequestHandler):
    server_version = "Touchline/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def send_json(self, status: int, payload: dict, headers: dict | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = min(int(self.headers.get("Content-Length", "0")), 64_000)
        raw = self.rfile.read(length) if length else b"{}"
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}

    def token(self) -> str:
        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            return cookie.get("touchline_session").value if cookie.get("touchline_session") else ""
        except http.cookies.CookieError:
            return ""

    def authorized(self) -> bool:
        token = self.token()
        expiry = SESSIONS.get(token, 0)
        if expiry < time.time():
            SESSIONS.pop(token, None)
            return False
        SESSIONS[token] = time.time() + 86400
        return True

    def do_GET(self):
        if self.path == "/api/state":
            if not self.authorized():
                return self.send_json(401, {"error": "Kodi i hyrjes kërkohet."})
            matches, feed_error = get_matches()
            with STATE_LOCK:
                state = load_state()
                if settle(state, matches):
                    save_state(state)
                return self.send_json(200, {**state, "matches": matches, "feedError": feed_error, "user": "SERXHO"})
        if self.path == "/paperplay-data.json" or self.path.startswith("/api/"):
            return self.send_json(404, {"error": "Nuk u gjet."})
        return super().do_GET()

    def do_POST(self):
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "Kërkesë e pavlefshme."})
        if self.path == "/api/unlock":
            code = str(data.get("code", ""))
            if not hmac.compare_digest(code.encode("utf-8"), ACCESS_CODE.encode("utf-8")):
                return self.send_json(403, {"error": "Kodi është i pasaktë. Provo përsëri."})
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = time.time() + 86400
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
            cookie = f"touchline_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400{secure}"
            return self.send_json(200, {"ok": True, "user": "SERXHO"}, {"Set-Cookie": cookie})
        if not self.authorized():
            return self.send_json(401, {"error": "Hyr përsëri me kodin."})
        with STATE_LOCK:
            state = load_state()
            if self.path == "/api/topup":
                state["balance"] += 1000
            elif self.path == "/api/place-bet":
                try:
                    amount, odd = float(data["stake"]), float(data["odd"])
                except (KeyError, TypeError, ValueError):
                    return self.send_json(400, {"error": "Shuma ose kuota nuk është e vlefshme."})
                if amount <= 0 or amount > state["balance"] or odd < 1 or odd > 1000:
                    return self.send_json(400, {"error": "Kontrollo shumën dhe bilancin."})
                required = ("matchId", "home", "away", "league", "marketId", "marketLabel", "pick", "selectionLabel")
                if any(not data.get(key) for key in required):
                    return self.send_json(400, {"error": "Mungojnë të dhënat e bastit."})
                matches, _ = get_matches()
                match = next((item for item in matches if item["id"] == str(data["matchId"])), None)
                if not match or match["state"] == "post":
                    return self.send_json(409, {"error": "Ndeshja ka përfunduar ose nuk është e disponueshme."})
                bet = {key: data[key] for key in required}
                bet.update(stake=amount, odd=odd, status="Në pritje", time=dt.datetime.now().strftime("%H:%M"))
                state["balance"] -= amount
                state["bets"].insert(0, bet)
            else:
                return self.send_json(404, {"error": "Nuk u gjet."})
            save_state(state)
            return self.send_json(200, state)

    def do_HEAD(self):
        if self.path.startswith("/api/"):
            return self.send_error(404)
        return super().do_HEAD()


if __name__ == "__main__":
    if not ACCESS_CODE:
        raise SystemExit("PAPERPLAY_ACCESS_CODE nuk mund të jetë bosh")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Touchline po shërben në portin {PORT}; përdor URL-në që jep hosti.")
    print("Bilanci dhe bastet ndahen nga të gjithë përdoruesit që hyjnë me kodin.")
    print("Për qasje nga interneti, vendose pas HTTPS reverse proxy dhe aktivizo ruajtjen e skedarit paperplay-data.json.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServeri u ndal.")
    finally:
        server.server_close()
