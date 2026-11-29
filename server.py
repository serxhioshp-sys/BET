#!/usr/bin/env python3
"""Touchline accounts and paper-betting server."""
from __future__ import annotations
import concurrent.futures, datetime as dt, hashlib, hmac, http.cookies, json, os, re, secrets, sqlite3, threading, time
from pathlib import Path
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
ROOT=Path(__file__).resolve().parent
DB_FILE=Path(os.environ.get("PAPERPLAY_DB_FILE", "/var/data/paperplay.sqlite3" if os.environ.get("RENDER") else str(ROOT/"paperplay.sqlite3")))
ACCESS_CODE=os.environ.get("PAPERPLAY_ACCESS_CODE", "SERXHOBET")
HOST=os.environ.get("PAPERPLAY_HOST", os.environ.get("HOST", "0.0.0.0"))
PORT=int(os.environ.get("PORT", os.environ.get("PAPERPLAY_PORT", "8000")))
LEAGUES=[("eng.1","Liga Premier","🏴"),("esp.1","La Liga","🇪🇸"),("ita.1","Serie A","🇮🇹"),("ger.1","Bundesliga","🇩🇪"),("fra.1","Ligue 1","🇫🇷")]
STATE_LOCK=threading.RLock(); SESSIONS={}; LOGIN_FAILURES={}; SCORE_LOCK=threading.Lock(); SCORE_CACHE={"at":0.0,"matches":[],"error":False}
MARKET_ODDS={"result":{"1":1.8,"X":3.4,"2":4.2},"double":{"1X":1.28,"12":1.32,"X2":1.78},"btts":{"Yes":1.86,"No":1.92},"goals":{"Over 1.5":1.34,"Under 1.5":3.15,"Over 2.5":1.9,"Under 2.5":1.9,"Over 3.5":3.15,"Under 3.5":1.34}}

def connect():
    DB_FILE.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(DB_FILE,timeout=20); db.row_factory=sqlite3.Row; db.execute("PRAGMA foreign_keys=ON"); return db

@contextmanager
def database():
    db=connect()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def password_hash(password,salt=None):
    salt=salt or secrets.token_bytes(16)
    return salt.hex()+":"+hashlib.pbkdf2_hmac("sha256",password.encode(),salt,240000).hex()

def verify_password(password,saved):
    try:
        salt_hex,digest=saved.split(":",1); salt=bytes.fromhex(salt_hex)
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",password.encode(),salt,240000).hex(),digest)
    except (ValueError,TypeError): return False

def init_db():
    with database() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT NOT NULL UNIQUE,display_name TEXT NOT NULL,password_hash TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','admin')),balance REAL NOT NULL DEFAULT 0,created_at TEXT NOT NULL,approved_at TEXT);
        CREATE TABLE IF NOT EXISTS bets(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),stake REAL NOT NULL,total_odds REAL NOT NULL,potential REAL NOT NULL,status TEXT NOT NULL,legs_json TEXT NOT NULL,created_at TEXT NOT NULL,settled_at TEXT);
        CREATE INDEX IF NOT EXISTS bets_user_idx ON bets(user_id,id DESC);
        """)
        row=db.execute("SELECT id FROM users WHERE username='admin'").fetchone()
        if row: db.execute("UPDATE users SET password_hash=?,status='admin',display_name='Admin' WHERE id=?",(password_hash(ACCESS_CODE),row['id']))
        else: db.execute("INSERT INTO users(username,display_name,password_hash,status,balance,created_at) VALUES('admin','Admin',?,'admin',0,?)",(password_hash(ACCESS_CODE),dt.datetime.now(dt.timezone.utc).isoformat()))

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


def settle_all(db,matches):
    by_id={m["id"]:m for m in matches}; changed=0
    pending=db.execute("SELECT * FROM bets WHERE status='Në pritje'").fetchall()
    for bet in pending:
        legs=json.loads(bet["legs_json"]); final=[]; won=True
        for leg in legs:
            match=by_id.get(str(leg["matchId"]))
            if not match or match["state"]!="post": final.append(False); continue
            final.append(True)
            if not grades(leg,match["score"]): won=False
            leg["result"]=" : ".join(map(str,match["score"]))
        if not all(final): continue
        status="Fitues" if won else "Humbës"; settled=dt.datetime.now(dt.timezone.utc).isoformat()
        db.execute("UPDATE bets SET status=?,legs_json=?,settled_at=? WHERE id=?",(status,json.dumps(legs,ensure_ascii=False),settled,bet["id"]))
        if won: db.execute("UPDATE users SET balance=balance+? WHERE id=?",(bet["potential"],bet["user_id"]))
        changed+=1
    return changed

def user_dict(row):
    return {"id":row["id"],"username":row["username"],"displayName":row["display_name"],"status":row["status"],"balance":row["balance"],"createdAt":row["created_at"]}

def bet_dict(row):
    return {"id":row["id"],"userId":row["user_id"],"username":row["username"],"stake":row["stake"],"odd":row["total_odds"],"potential":row["potential"],"status":row["status"],"legs":json.loads(row["legs_json"]),"time":row["created_at"]}

class Handler(SimpleHTTPRequestHandler):
    server_version="Touchline/2.0"
    def __init__(self,*args,**kwargs): super().__init__(*args,directory=str(ROOT/"public"),**kwargs)
    def log_message(self,fmt,*args): print(f"[{self.log_date_time_string()}] {fmt%args}")
    def send_json(self,status,payload,headers=None):
        body=json.dumps(payload,ensure_ascii=False).encode(); self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(body))); self.send_header("Cache-Control","no-store")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(body)
    def read_json(self):
        length=min(int(self.headers.get("Content-Length","0")),64000); raw=self.rfile.read(length) if length else b"{}"; data=json.loads(raw.decode()); return data if isinstance(data,dict) else {}
    def token(self):
        c=http.cookies.SimpleCookie()
        try: c.load(self.headers.get("Cookie","")); return c.get("touchline_session").value if c.get("touchline_session") else ""
        except http.cookies.CookieError: return ""
    def current_user(self):
        token=self.token(); session=SESSIONS.get(token)
        if not session or session["expires"]<time.time(): SESSIONS.pop(token,None); return None
        session["expires"]=time.time()+86400
        with database() as db: return db.execute("SELECT * FROM users WHERE id=?",(session["user_id"],)).fetchone()
    def require_user(self):
        user=self.current_user()
        if not user: self.send_json(401,{"error":"Hyr në llogari përsëri."}); return None
        if user["status"] not in ("approved","admin"): self.send_json(403,{"error":"Llogaria nuk është aktive."}); return None
        return user
    def is_admin(self,user):
        if user["status"]!="admin": self.send_json(403,{"error":"Kjo veçori është vetëm për administratorin."}); return False
        return True
    def cookie(self,user_id):
        token=secrets.token_urlsafe(32); SESSIONS[token]={"user_id":user_id,"expires":time.time()+86400}; secure="; Secure" if self.headers.get("X-Forwarded-Proto","").lower()=="https" else ""
        return f"touchline_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400{secure}"
    def do_GET(self):
        path=self.path.split("?",1)[0]
        if path=="/healthz":
            try:
                with database() as db: db.execute("SELECT 1").fetchone()
                return self.send_json(200,{"ok":True})
            except sqlite3.Error:
                return self.send_json(503,{"ok":False,"error":"Databaza nuk është gati."})
        if path=="/api/state":
            user=self.require_user()
            if not user:return
            matches,feed_error=get_matches()
            with STATE_LOCK,database() as db:
                settle_all(db,matches); user=db.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
                bets=db.execute("SELECT b.*,u.username FROM bets b JOIN users u ON u.id=b.user_id WHERE b.user_id=? ORDER BY b.id DESC",(user["id"],)).fetchall()
                response={"user":user_dict(user),"bets":[bet_dict(x) for x in bets],"matches":matches,"feedError":feed_error}
                if user["status"]=="admin":
                    users=db.execute("SELECT * FROM users ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC").fetchall()
                    all_bets=db.execute("SELECT b.*,u.username FROM bets b JOIN users u ON u.id=b.user_id ORDER BY b.id DESC").fetchall()
                    response["users"]=[user_dict(x) for x in users]; response["allBets"]=[bet_dict(x) for x in all_bets]
            return self.send_json(200,response)
        if path in ("/", "/index.html"):
            self.path=path
            return super().do_GET()
        return self.send_json(404,{"error":"Nuk u gjet."})
    def do_POST(self):
        try:data=self.read_json()
        except (ValueError,UnicodeDecodeError):return self.send_json(400,{"error":"Kërkesë e pavlefshme."})
        if self.path=="/api/signup":
            username=str(data.get("username","")).strip().lower(); display=str(data.get("displayName","")).strip()[:60]; password=str(data.get("password",""))
            if not re.fullmatch(r"[a-z0-9_.-]{3,24}",username):return self.send_json(400,{"error":"Emri duhet të ketë 3–24 shenja: shkronja, numra, pikë, _ ose - ."})
            if username=="admin":return self.send_json(400,{"error":"Ky emër përdoret nga administratori."})
            if len(password)<8:return self.send_json(400,{"error":"Fjalëkalimi duhet të ketë të paktën 8 shenja."})
            if not display:display=username
            with STATE_LOCK,database() as db:
                try: db.execute("INSERT INTO users(username,display_name,password_hash,status,balance,created_at) VALUES(?,?,?,'pending',0,?)",(username,display,password_hash(password),dt.datetime.now(dt.timezone.utc).isoformat()))
                except sqlite3.IntegrityError:return self.send_json(409,{"error":"Ky emër përdoruesi është marrë."})
            return self.send_json(201,{"ok":True,"message":"Llogaria u krijua. Prit miratimin e administratorit."})
        if self.path=="/api/login":
            ip=self.client_address[0]; now=time.time(); failures,locked_until=LOGIN_FAILURES.get(ip,(0,0))
            if locked_until>now:return self.send_json(429,{"error":"Shumë përpjekje. Provo përsëri pas 15 minutash."})
            username=str(data.get("username","")).strip().lower(); password=str(data.get("password",""))
            with database() as db:user=db.execute("SELECT * FROM users WHERE username=?",(username,)).fetchone()
            if not user or not verify_password(password,user["password_hash"]):
                failures+=1; LOGIN_FAILURES[ip]=(failures,time.time()+900 if failures>=8 else 0)
                if failures>=8:return self.send_json(429,{"error":"Shumë përpjekje. Provo përsëri pas 15 minutash."})
                return self.send_json(401,{"error":"Emri ose fjalëkalimi është i pasaktë."})
            LOGIN_FAILURES.pop(ip,None)
            if user["status"]=="pending":return self.send_json(403,{"error":"Llogaria pret miratimin e administratorit."})
            if user["status"]=="rejected":return self.send_json(403,{"error":"Kërkesa për llogari nuk u miratua."})
            return self.send_json(200,{"ok":True,"user":user_dict(user)},{"Set-Cookie":self.cookie(user["id"])})
        if self.path=="/api/logout":
            SESSIONS.pop(self.token(),None); return self.send_json(200,{"ok":True},{"Set-Cookie":"touchline_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
        user=self.require_user()
        if not user:return
        if self.path=="/api/place-bet":
            matches,_=get_matches(); by_id={m["id"]:m for m in matches}; raw=data.get("legs")
            if not isinstance(raw,list) or not 1<=len(raw)<=20:return self.send_json(400,{"error":"Zgjidh nga 1 deri në 20 ndeshje për kombinimin."})
            legs=[]; seen=set(); total_odds=1.0
            for item in raw:
                if not isinstance(item,dict):return self.send_json(400,{"error":"Përzgjedhja nuk është e vlefshme."})
                mid=str(item.get("matchId","")); market=str(item.get("marketId","")); pick=str(item.get("pick","")); match=by_id.get(mid); odd=MARKET_ODDS.get(market,{}).get(pick)
                if not match or match["state"]=="post" or odd is None:return self.send_json(409,{"error":"Një ndeshje ose përzgjedhje nuk është më e vlefshme."})
                if (mid,market) in seen:return self.send_json(400,{"error":"Ka më shumë se një zgjedhje nga i njëjti treg i ndeshjes."})
                seen.add((mid,market)); total_odds*=odd
                legs.append({"matchId":mid,"home":match["home"],"away":match["away"],"league":match["league"],"marketId":market,"marketLabel":str(item.get("marketLabel",""))[:60],"pick":pick,"selectionLabel":str(item.get("selectionLabel",""))[:80],"odd":odd})
            try:stake=float(data.get("stake",0))
            except (TypeError,ValueError):return self.send_json(400,{"error":"Vendos shumën e bastit."})
            if not 0<stake<=1000000 or total_odds>100000000:return self.send_json(400,{"error":"Kontrollo shumën ose koeficientin e kombinuar."})
            potential=round(stake*total_odds,2)
            with STATE_LOCK,database() as db:
                acct=db.execute("SELECT balance FROM users WHERE id=?",(user["id"],)).fetchone()
                if not acct or stake>acct["balance"]:return self.send_json(400,{"error":"Bilanci nuk mjafton për këtë bast."})
                db.execute("UPDATE users SET balance=balance-? WHERE id=?",(stake,user["id"]))
                db.execute("INSERT INTO bets(user_id,stake,total_odds,potential,status,legs_json,created_at) VALUES(?,?,?,?,'Në pritje',?,?)",(user["id"],stake,total_odds,potential,json.dumps(legs,ensure_ascii=False),dt.datetime.now(dt.timezone.utc).isoformat()))
            return self.send_json(200,{"ok":True})
        if self.path=="/api/admin/approve":
            if not self.is_admin(user):return
            uid=int(data.get("userId",0)); action=data.get("action")
            if action not in ("approve","reject"):return self.send_json(400,{"error":"Veprimi nuk njihet."})
            with STATE_LOCK,database() as db:
                row=db.execute("SELECT id,status FROM users WHERE id=? AND status='pending'",(uid,)).fetchone()
                if not row:return self.send_json(404,{"error":"Kërkesa nuk u gjet."})
                status="approved" if action=="approve" else "rejected"
                db.execute("UPDATE users SET status=?,approved_at=? WHERE id=?",(status,dt.datetime.now(dt.timezone.utc).isoformat() if status=="approved" else None,uid))
            return self.send_json(200,{"ok":True})
        if self.path=="/api/admin/topup":
            if not self.is_admin(user):return
            try:uid=int(data.get("userId",0)); amount=float(data.get("amount",0))
            except (TypeError,ValueError):return self.send_json(400,{"error":"Llogaria ose shuma nuk është e vlefshme."})
            if not 0<amount<=100000000:return self.send_json(400,{"error":"Shuma duhet të jetë mbi zero dhe jo më shumë se 100.000.000 AL."})
            with STATE_LOCK,database() as db:
                row=db.execute("SELECT id FROM users WHERE id=? AND status='approved'",(uid,)).fetchone()
                if not row:return self.send_json(404,{"error":"Llogaria aktive nuk u gjet."})
                db.execute("UPDATE users SET balance=balance+? WHERE id=?",(amount,uid))
            return self.send_json(200,{"ok":True})
        if self.path.startswith("/api/admin/") and not self.is_admin(user):return
        return self.send_json(404,{"error":"Nuk u gjet."})
    def do_HEAD(self):
        if self.path in ("/", "/index.html"):return super().do_HEAD()
        return self.send_error(404)

if __name__=="__main__":
    if not ACCESS_CODE:raise SystemExit("PAPERPLAY_ACCESS_CODE nuk mund të jetë bosh")
    init_db(); server=ThreadingHTTPServer((HOST,PORT),Handler)
    print(f"Touchline po shërben në portin {PORT}; përdor URL-në që jep hosti.")
    try:server.serve_forever()
    except KeyboardInterrupt:print("\nServeri u ndal.")
    finally:server.server_close()
