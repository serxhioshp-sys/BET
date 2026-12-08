#!/usr/bin/env python3
"""Paperplay: play-credit casino with persistent accounts and admin controls."""
from __future__ import annotations
import datetime as dt, hashlib, hmac, http.cookies, json, math, os, re, secrets, sqlite3, threading, time
from pathlib import Path
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT=Path(__file__).resolve().parent
DB_FILE=Path(os.environ.get("PAPERPLAY_DB_FILE", "/var/data/paperplay.sqlite3" if os.environ.get("RENDER") else str(ROOT/"paperplay.sqlite3")))
ACCESS_CODE=os.environ.get("PAPERPLAY_ACCESS_CODE", "rruleta777")
HOST=os.environ.get("PAPERPLAY_HOST", os.environ.get("HOST", "0.0.0.0")); PORT=int(os.environ.get("PORT", os.environ.get("PAPERPLAY_PORT", "8000")))
LOCK=threading.RLock(); SESSIONS={}; FAILURES={}
def opt(key,label,chance,multiplier,category="Main bets",**extra):
 return {"id":key,"label":label,"chance":chance,"multiplier":multiplier,"category":category,**extra}
RED_NUMBERS={1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
ROULETTE_OPTIONS=[]
for key,label,nums,mult,cat in [("red","Red · pays 1:1",sorted(RED_NUMBERS),2,"Outside bets"),("black","Black · pays 1:1",sorted(set(range(1,37))-RED_NUMBERS),2,"Outside bets"),("even","Even · pays 1:1",[n for n in range(1,37) if n%2==0],2,"Outside bets"),("odd","Odd · pays 1:1",[n for n in range(1,37) if n%2],2,"Outside bets"),("low","1–18 · pays 1:1",list(range(1,19)),2,"Outside bets"),("high","19–36 · pays 1:1",list(range(19,37)),2,"Outside bets"),("dozen-1","1st dozen (1–12) · pays 2:1",list(range(1,13)),3,"Dozens · 2:1"),("dozen-2","2nd dozen (13–24) · pays 2:1",list(range(13,25)),3,"Dozens · 2:1"),("dozen-3","3rd dozen (25–36) · pays 2:1",list(range(25,37)),3,"Dozens · 2:1"),("column-1","Column 1 · pays 2:1",list(range(1,37,3)),3,"Columns · 2:1"),("column-2","Column 2 · pays 2:1",list(range(2,37,3)),3,"Columns · 2:1"),("column-3","Column 3 · pays 2:1",list(range(3,37,3)),3,"Columns · 2:1")]:
 ROULETTE_OPTIONS.append(opt(key,label,len(nums)/37*100,mult,cat,kind="roulette",numbers=nums))
for n in map(str,range(37)):
 ROULETTE_OPTIONS.append(opt("number-"+n,f"Straight up · {n} · pays 35:1",1/37*100,36,"Single number · 35:1",kind="roulette",numbers=[int(n)]))
GAMES={
 "roulette":{"name":"European Roulette · 37 pockets","wheel":"European · single zero · 37 pockets","options":ROULETTE_OPTIONS},
 "blackjack":{"name":"Blackjack · dealer stands on soft 17","options":[opt("deal","Deal a hand · natural pays 3:2",42.4,2,"Hand",naturalMultiplier=2.5,push=8.5)]},
 "vamos":{"name":"Vamos a Las Vegas · slot machine","options":[opt("spin","Spin · 5 paylines",97,0,"Slot spin")]},
 "mines":{"name":"Mines · 5×5 grid","options":[opt("round","Choose mines and cash out anytime",97,0,"Mines round")]},
 "rocketbust":{"name":"Rocketbust · crash game","options":[opt("round","Set an auto cashout target before launching",97,0,"Crash round")]}}
VAMOS_SYMBOLS=("7","STAR","CHERRY","LEMON","BELL","TICKET","CASINO","WILD")
VAMOS_WEIGHTS=(3,8,14,18,17,8,5,5)
VAMOS_PAYS={"7":(0,0,0,80),"STAR":(0,0,0,35),"CHERRY":(0,0,0,20),"LEMON":(0,0,0,12),"BELL":(0,0,0,10),"CASINO":(0,0,0,50)}
def _vamos_spin(sticky=()):
 rng=secrets.SystemRandom()
 reels=[[rng.choices(VAMOS_SYMBOLS,weights=VAMOS_WEIGHTS,k=1)[0] for _ in range(3)] for _ in range(3)]
 for col,row in sticky:
  if 0<=col<3 and 0<=row<3: reels[row][col]="WILD"
 return reels
def _vamos_wins(reels,bet):
 lines=(reels[0],reels[1],reels[2],[reels[i][i] for i in range(3)],[reels[i][2-i] for i in range(3)])
 total=0
 for line in lines:
  if all(s=="WILD" for s in line):total+=bet*100;continue
  symbol=next((s for s in line if s!="WILD" and s!="TICKET"),"WILD")
  if symbol=="WILD":continue
  if all(s in (symbol,"WILD") for s in line): total+=bet*VAMOS_PAYS.get(symbol,(0,0,0,0))[3]
 return round(total,2)
def _bj_score(cards):
 total=sum(card["value"] for card in cards); aces=sum(card["value"]==11 for card in cards)
 while total>21 and aces: total-=10; aces-=1
 return total
def _bj_shoe():
 ranks=[("A",11),*( (str(n),n) for n in range(2,11)),("J",10),("Q",10),("K",10)]
 shoe=[{"rank":rank,"suit":suit,"value":value} for _ in range(4) for suit in ("♠","♥","♦","♣") for rank,value in ranks]
 secrets.SystemRandom().shuffle(shoe); return shoe
def _bj_payload(hand,balance,complete=False,outcome="",payout=0):
 return {"player":hand["player"],"dealer":hand["dealer"] if complete else hand["dealer"][:1],"playerTotal":_bj_score(hand["player"]),"dealerTotal":_bj_score(hand["dealer"]) if complete else _bj_score(hand["dealer"][:1]),"stake":hand["stake"],"balance":balance,"complete":complete,"outcome":outcome,"payout":payout}
def _bj_finish(db,user_id,hand,balance,label,won,payout):
 balance=round(balance+payout,2); outcome=f"{label} · Player {_bj_score(hand['player'])} · Dealer {_bj_score(hand['dealer'])}"
 db.execute("UPDATE users SET balance=? WHERE id=?",(balance,user_id))
 db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(user_id,"blackjack","deal",outcome,hand["stake"],int(won),payout,balance,now()))
 db.execute("DELETE FROM active_blackjack WHERE user_id=?",(user_id,))
 return _bj_payload(hand,balance,True,outcome,payout)
def _crash_multiplier(started_at): return math.floor(math.exp(min(7.0,max(0.0,time.time()-started_at)*0.12))*100)/100
def _mines_multiplier(bombs,safe):
 probability=1.0
 for i in range(safe): probability*=((25-bombs-i)/(25-i))
 return round(.97/probability,4)
def _mines_payload(game,balance,complete=False,won=False,payout=0):
 return {"active":not complete,"balance":balance,"stake":game["stake"],"bombCount":game["bombCount"],"revealed":game["revealed"],"multiplier":_mines_multiplier(game["bombCount"],len(game["revealed"])),"payout":payout,"complete":complete,"won":won,"bombs":game["bombs"] if complete else []}
def _crash_settle(db,user_id,row,balance,cashed_at=None):
 multiplier=cashed_at
 payout=round(row["stake"]*multiplier,2) if multiplier is not None else 0
 balance=round(balance+payout,2)
 outcome=f"Rocket crash · {'AUTO CASHOUT '+format(multiplier,'.2f')+'×' if multiplier is not None else 'CRASH'} · {'WIN' if payout>row['stake'] else 'NO WIN'}"
 db.execute("UPDATE users SET balance=? WHERE id=?",(balance,user_id))
 db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(user_id,"rocketbust","auto cashout" if multiplier is not None else "crash",outcome,row["stake"],int(payout>row["stake"]),payout,balance,now()))
 db.execute("DELETE FROM active_crash WHERE user_id=?",(user_id,))
 return {"balance":balance,"running":False,"busted":multiplier is None,"autoCashedOut":multiplier is not None,"stake":row["stake"],"multiplier":multiplier if multiplier is not None else row["crash_point"],"payout":payout,"outcome":outcome}
def _crash_observe(db,user_id,row,balance):
 multiplier=_crash_multiplier(row["started_at"])
 target=row["auto_cashout"]
 if row["crash_point"]<=target and multiplier>=row["crash_point"]:return _crash_settle(db,user_id,row,balance)
 if multiplier>=target:return _crash_settle(db,user_id,row,balance,target)
 if multiplier>=row["crash_point"]:return _crash_settle(db,user_id,row,balance)
 return {"balance":balance,"running":True,"roundId":row["round_id"],"stake":row["stake"],"startedAt":row["started_at"],"multiplier":multiplier,"autoCashout":target}
def connect():
 DB_FILE.parent.mkdir(parents=True,exist_ok=True); db=sqlite3.connect(DB_FILE,timeout=20); db.row_factory=sqlite3.Row; db.execute("PRAGMA foreign_keys=ON"); return db
@contextmanager
def database():
 db=connect()
 try: yield db; db.commit()
 except Exception: db.rollback(); raise
 finally: db.close()
def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def password_hash(password,salt=None):
 salt=salt or secrets.token_bytes(16); return salt.hex()+":"+hashlib.pbkdf2_hmac("sha256",password.encode(),salt,240000).hex()
def verify_password(password,saved):
 try:
  s,d=saved.split(":",1); return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(s),240000).hex(),d)
 except (ValueError,TypeError): return False
def init_db():
 with database() as db:
  db.executescript("""
  CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT NOT NULL UNIQUE,display_name TEXT NOT NULL,password_hash TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','admin')),balance REAL NOT NULL DEFAULT 0,created_at TEXT NOT NULL,approved_at TEXT);
  CREATE TABLE IF NOT EXISTS games(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),game TEXT NOT NULL,pick TEXT NOT NULL,outcome TEXT NOT NULL,stake REAL NOT NULL,won INTEGER NOT NULL,payout REAL NOT NULL,balance_after REAL NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS active_blackjack(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,session_json TEXT NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS active_vamos(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,session_json TEXT NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS active_mines(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,session_json TEXT NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS active_crash(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,round_id TEXT NOT NULL,stake REAL NOT NULL,started_at REAL NOT NULL,crash_point REAL NOT NULL,auto_cashout REAL NOT NULL DEFAULT 2.0);
  CREATE INDEX IF NOT EXISTS games_user_idx ON games(user_id,id DESC);
  CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),admin_id INTEGER,amount REAL NOT NULL,reason TEXT NOT NULL,balance_after REAL NOT NULL,created_at TEXT NOT NULL);
  CREATE INDEX IF NOT EXISTS ledger_user_idx ON ledger(user_id,id DESC);
  """)
  crash_columns={row["name"] for row in db.execute("PRAGMA table_info(active_crash)")}
  if "auto_cashout" not in crash_columns:db.execute("ALTER TABLE active_crash ADD COLUMN auto_cashout REAL NOT NULL DEFAULT 2.0")
  row=db.execute("SELECT id FROM users WHERE username='admin'").fetchone()
  if row: db.execute("UPDATE users SET password_hash=?,status='admin',display_name='Admin' WHERE id=?",(password_hash(ACCESS_CODE),row['id']))
  else: db.execute("INSERT INTO users(username,display_name,password_hash,status,balance,created_at) VALUES('admin','Admin',?,'admin',0,?)",(password_hash(ACCESS_CODE),now()))
def uobj(r): return {"id":r["id"],"username":r["username"],"displayName":r["display_name"],"status":r["status"],"balance":r["balance"],"createdAt":r["created_at"]}
def gameobj(r): return {"id":r["id"],"userId":r["user_id"],"username":r["username"],"game":r["game"],"pick":r["pick"],"outcome":r["outcome"],"stake":r["stake"],"won":bool(r["won"]),"payout":r["payout"],"balanceAfter":r["balance_after"],"time":r["created_at"]}
class Handler(SimpleHTTPRequestHandler):
 server_version="Paperplay/3.0"
 def __init__(self,*a,**kw): super().__init__(*a,directory=str(ROOT),**kw)
 def log_message(self,fmt,*a): print(f"[{self.log_date_time_string()}] {fmt%a}")
 def send_json(self,status,payload,headers=None):
  raw=json.dumps(payload,ensure_ascii=False).encode(); self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(raw))); self.send_header("Cache-Control","no-store")
  for k,v in (headers or {}).items(): self.send_header(k,v)
  self.end_headers(); self.wfile.write(raw)
 def read_json(self):
  length=min(int(self.headers.get("Content-Length","0")),64000); raw=self.rfile.read(length) if length else b"{}"; x=json.loads(raw.decode()); return x if isinstance(x,dict) else {}
 def token(self):
  c=http.cookies.SimpleCookie()
  try: c.load(self.headers.get("Cookie","")); return c.get("paperplay_session").value if c.get("paperplay_session") else ""
  except http.cookies.CookieError: return ""
 def current(self):
  t=self.token(); s=SESSIONS.get(t)
  if not s or s["expires"]<time.time(): SESSIONS.pop(t,None); return None
  s["expires"]=time.time()+86400
  with database() as db: return db.execute("SELECT * FROM users WHERE id=?",(s["uid"],)).fetchone()
 def require(self):
  u=self.current()
  if not u: self.send_json(401,{"error":"Please log in again."}); return None
  if u["status"] not in ("approved","admin"): self.send_json(403,{"error":"This account is not active."}); return None
  return u
 def admin(self,u):
  if u["status"]!="admin": self.send_json(403,{"error":"Admin access required."}); return False
  return True
 def cookie(self,uid):
  t=secrets.token_urlsafe(32); SESSIONS[t]={"uid":uid,"expires":time.time()+86400}; secure="; Secure" if self.headers.get("X-Forwarded-Proto","").lower()=="https" else ""
  return f"paperplay_session={t}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400{secure}"
 def do_GET(self):
  path=self.path.split("?",1)[0]
  if path=="/healthz":
   try:
    with database() as db: db.execute("SELECT 1")
    return self.send_json(200,{"ok":True})
   except sqlite3.Error: return self.send_json(503,{"ok":False})
  if path=="/api/games": return self.send_json(200,{"games":GAMES})
  if path=="/api/blackjack/current":
   u=self.require()
   if not u:return
   with database() as db:
    row=db.execute("SELECT session_json FROM active_blackjack WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
   if not row:return self.send_json(200,{"active":False,"balance":acct["balance"]})
   hand=json.loads(row["session_json"]); return self.send_json(200,{"active":True,**_bj_payload(hand,acct["balance"])})
  if path=="/api/vamos/current":
   u=self.require()
   if not u:return
   with database() as db:
    row=db.execute("SELECT session_json FROM active_vamos WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
   return self.send_json(200,{"balance":acct["balance"],"bonus":json.loads(row["session_json"]) if row else None})
  if path=="/api/mines/current":
   u=self.require()
   if not u:return
   with database() as db:
    row=db.execute("SELECT session_json FROM active_mines WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
   if not row:return self.send_json(200,{"active":False,"balance":acct["balance"]})
   return self.send_json(200,_mines_payload(json.loads(row["session_json"]),acct["balance"]))
  if path=="/api/crash/current":
   u=self.require()
   if not u:return
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone(); row=db.execute("SELECT * FROM active_crash WHERE user_id=?",(u["id"],)).fetchone()
    state=_crash_observe(db,u["id"],row,acct["balance"]) if row else {"balance":acct["balance"],"running":False}
   return self.send_json(200,state)
  if path=="/api/state":
   u=self.require()
   if not u:return
   with LOCK,database() as db:
    u=db.execute("SELECT * FROM users WHERE id=?",(u["id"],)).fetchone()
    crash=db.execute("SELECT * FROM active_crash WHERE user_id=?",(u["id"],)).fetchone()
    if crash:_crash_observe(db,u["id"],crash,u["balance"])
    u=db.execute("SELECT * FROM users WHERE id=?",(u["id"],)).fetchone()
    rows=db.execute("SELECT g.*,u.username FROM games g JOIN users u ON u.id=g.user_id WHERE g.user_id=? ORDER BY g.id DESC",(u["id"],)).fetchall()
    out={"user":uobj(u),"games":[gameobj(x) for x in rows]}
    if u["status"]=="admin":
     us=db.execute("SELECT * FROM users ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC").fetchall()
     allg=db.execute("SELECT g.*,u.username FROM games g JOIN users u ON u.id=g.user_id ORDER BY g.id DESC").fetchall()
     led=db.execute("SELECT l.*,u.username FROM ledger l JOIN users u ON u.id=l.user_id ORDER BY l.id DESC").fetchall()
     totals=db.execute("SELECT COUNT(*) rounds,COALESCE(SUM(stake),0) wagers,COALESCE(SUM(payout),0) payouts FROM games").fetchone()
     out.update(users=[uobj(x) for x in us],allGames=[gameobj(x) for x in allg],ledger=[{"id":x["id"],"username":x["username"],"amount":x["amount"],"reason":x["reason"],"balanceAfter":x["balance_after"],"time":x["created_at"]} for x in led],totals=dict(totals))
   return self.send_json(200,out)
  if path in ("/","/index.html","/games/blackjack.html","/games/european-roulette.html","/games/vamos-a-las-vegas.html","/games/rocketbust.html","/games/mines.html"): self.path=path; return super().do_GET()
  return self.send_json(404,{"error":"Not found."})
 def do_POST(self):
  try: data=self.read_json()
  except (ValueError,UnicodeDecodeError): return self.send_json(400,{"error":"Invalid request."})
  if self.path=="/api/signup":
   username=str(data.get("username","")).strip().lower(); display=str(data.get("displayName","")).strip()[:60]; password=str(data.get("password",""))
   if not re.fullmatch(r"[a-z0-9_.-]{3,24}",username) or username=="admin": return self.send_json(400,{"error":"Username must be 3–24 letters, numbers, dots, _ or -."})
   if len(display)<2:return self.send_json(400,{"error":"Enter your full name."})
   if len(password)<8:return self.send_json(400,{"error":"Password must have at least 8 characters."})
   with LOCK,database() as db:
    try: db.execute("INSERT INTO users(username,display_name,password_hash,status,balance,created_at) VALUES(?,?,?,'pending',0,?)",(username,display or username,password_hash(password),now()))
    except sqlite3.IntegrityError:return self.send_json(409,{"error":"That username is already taken."})
   return self.send_json(201,{"ok":True,"message":"Signup submitted. Your balance starts at 0 and awaits admin approval."})
  if self.path=="/api/login":
   ip=self.client_address[0]; failures,until=FAILURES.get(ip,(0,0))
   if until>time.time():return self.send_json(429,{"error":"Too many attempts. Try again in 15 minutes."})
   username=str(data.get("username","")).strip().lower(); password=str(data.get("password",""))
   with database() as db:u=db.execute("SELECT * FROM users WHERE username=?",(username,)).fetchone()
   if not u or not verify_password(password,u["password_hash"]):
    failures+=1; FAILURES[ip]=(failures,time.time()+900 if failures>=8 else 0); return self.send_json(401 if failures<8 else 429,{"error":"Incorrect username or password."})
   FAILURES.pop(ip,None)
   if u["status"]=="pending":return self.send_json(403,{"error":"Your account is waiting for admin approval."})
   if u["status"]=="rejected":return self.send_json(403,{"error":"Your signup request was declined."})
   return self.send_json(200,{"ok":True,"user":uobj(u)},{"Set-Cookie":self.cookie(u["id"])})
  if self.path=="/api/logout": SESSIONS.pop(self.token(),None); return self.send_json(200,{"ok":True},{"Set-Cookie":"paperplay_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
  u=self.require()
  if not u:return
  if self.path=="/api/mines/start":
   try:stake=round(float(data.get("stake",0)),2); bombs=int(data.get("bombCount",3))
   except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid stake and mine count."})
   if not 0.10<=stake<=1000000:return self.send_json(400,{"error":"Stake must be between 0.10 and 1,000,000 credits."})
   if not 1<=bombs<=24:return self.send_json(400,{"error":"Choose between 1 and 24 mines."})
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if db.execute("SELECT 1 FROM active_mines WHERE user_id=?",(u["id"],)).fetchone():return self.send_json(409,{"error":"Finish your current Mines round first."})
    if stake>acct["balance"]:return self.send_json(400,{"error":"Your Paperplay balance is too low."})
    game={"stake":stake,"bombCount":bombs,"bombs":secrets.SystemRandom().sample(range(25),bombs),"revealed":[]}
    balance=round(acct["balance"]-stake,2)
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    db.execute("INSERT INTO active_mines(user_id,session_json,created_at) VALUES(?,?,?)",(u["id"],json.dumps(game),now()))
   return self.send_json(200,_mines_payload(game,balance))
  if self.path=="/api/mines/reveal":
   try:cell=int(data.get("cell",-1))
   except (ValueError,TypeError):return self.send_json(400,{"error":"Choose a valid cell."})
   if not 0<=cell<25:return self.send_json(400,{"error":"Choose a valid cell."})
   with LOCK,database() as db:
    row=db.execute("SELECT session_json FROM active_mines WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if not row:return self.send_json(409,{"error":"Start a Mines round first."})
    game=json.loads(row["session_json"])
    if cell in game["revealed"]:return self.send_json(409,{"error":"That cell is already open."})
    if cell in game["bombs"]:
     db.execute("DELETE FROM active_mines WHERE user_id=?",(u["id"],))
     outcome=f"Mines · HIT MINE · {game['bombCount']} mines · LOSS"
     db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(u["id"],"mines",f"{game['bombCount']} mines",outcome,game["stake"],0,0,acct["balance"],now()))
     return self.send_json(200,{**_mines_payload(game,acct["balance"],True,False,0),"hit":cell,"outcome":outcome})
    game["revealed"].append(cell)
    db.execute("UPDATE active_mines SET session_json=? WHERE user_id=?",(json.dumps(game),u["id"]))
    return self.send_json(200,{**_mines_payload(game,acct["balance"]),"hit":cell})
  if self.path=="/api/mines/cashout":
   with LOCK,database() as db:
    row=db.execute("SELECT session_json FROM active_mines WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if not row:return self.send_json(409,{"error":"There is no active Mines round."})
    game=json.loads(row["session_json"])
    if not game["revealed"]:return self.send_json(400,{"error":"Reveal at least one safe cell before cashing out."})
    multiplier=_mines_multiplier(game["bombCount"],len(game["revealed"]))
    payout=round(game["stake"]*multiplier,2); balance=round(acct["balance"]+payout,2)
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    db.execute("DELETE FROM active_mines WHERE user_id=?",(u["id"],))
    outcome=f"Mines · CASH OUT {multiplier:.2f}× · WIN"
    db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(u["id"],"mines",f"{len(game['revealed'])} safe · {game['bombCount']} mines",outcome,game["stake"],int(payout>game["stake"]),payout,balance,now()))
   return self.send_json(200,{**_mines_payload(game,balance,True,True,payout),"outcome":outcome})
  if self.path=="/api/crash/start":
   try:stake=round(float(data.get("stake",0)),2)
   except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid stake."})
   try:auto_cashout=round(float(data.get("autoCashout",2.0)),2)
   except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid auto cashout multiplier."})
   if not 0.10<=stake<=1000000:return self.send_json(400,{"error":"Stake must be between 0.10 and 1,000,000 credits."})
   if not 1.30<=auto_cashout<=1000:return self.send_json(400,{"error":"Auto cashout must be between 1.30× and 1,000×."})
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone(); row=db.execute("SELECT * FROM active_crash WHERE user_id=?",(u["id"],)).fetchone()
    if row:
     state=_crash_observe(db,u["id"],row,acct["balance"])
     if state["running"]:return self.send_json(409,{"error":"Your rocket is already in flight."})
     acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if stake>acct["balance"]:return self.send_json(400,{"error":"Your Paperplay balance is too low."})
    balance=round(acct["balance"]-stake,2); started=time.time(); r=secrets.randbelow(1_000_000)/1_000_000
    point=max(1.0,min(1000.0,math.floor((0.97/(1-r))*100)/100))
    rid=secrets.token_urlsafe(10)
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    db.execute("INSERT INTO active_crash(user_id,round_id,stake,started_at,crash_point,auto_cashout) VALUES(?,?,?,?,?,?)",(u["id"],rid,stake,started,point,auto_cashout))
   return self.send_json(200,{"running":True,"roundId":rid,"stake":stake,"startedAt":started,"multiplier":1.0,"autoCashout":auto_cashout,"balance":balance})
  if self.path=="/api/blackjack/start":
   try:stake=round(float(data.get("stake",0)),2)
   except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid bet."})
   if not 0<stake<=1000000:return self.send_json(400,{"error":"Bet must be between 0.01 and 1,000,000 credits."})
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if db.execute("SELECT 1 FROM active_blackjack WHERE user_id=?",(u["id"],)).fetchone():return self.send_json(409,{"error":"Finish your current blackjack hand first."})
    if not acct or stake>acct["balance"]:return self.send_json(400,{"error":"Your Paperplay balance is too low."})
    balance=round(acct["balance"]-stake,2); hand={"stake":stake,"player":[],"dealer":[],"shoe":_bj_shoe()}
    for _ in range(2):hand["player"].append(hand["shoe"].pop());hand["dealer"].append(hand["shoe"].pop())
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    natural_player=_bj_score(hand["player"])==21; natural_dealer=_bj_score(hand["dealer"])==21
    if natural_player or natural_dealer:
     if natural_player and natural_dealer:payload=_bj_finish(db,u["id"],hand,balance,"PUSH",False,stake)
     elif natural_player:payload=_bj_finish(db,u["id"],hand,balance,"BLACKJACK",True,round(stake*2.5,2))
     else:payload=_bj_finish(db,u["id"],hand,balance,"DEALER BLACKJACK",False,0)
     return self.send_json(200,payload)
    db.execute("INSERT INTO active_blackjack(user_id,session_json,created_at) VALUES(?,?,?)",(u["id"],json.dumps(hand),now()))
   return self.send_json(200,_bj_payload(hand,balance))
  if self.path=="/api/blackjack/action":
   action=str(data.get("action",""))
   if action not in ("hit","stand","double"):return self.send_json(400,{"error":"Choose hit, stand, or double."})
   with LOCK,database() as db:
    row=db.execute("SELECT session_json FROM active_blackjack WHERE user_id=?",(u["id"],)).fetchone()
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if not row:return self.send_json(409,{"error":"There is no active blackjack hand."})
    hand=json.loads(row["session_json"]); balance=round(acct["balance"],2)
    if action=="double":
     if len(hand["player"])!=2:return self.send_json(400,{"error":"Double is available on your first two cards only."})
     if hand["stake"]>balance:return self.send_json(400,{"error":"Your Paperplay balance is too low to double."})
     balance=round(balance-hand["stake"],2); hand["stake"]*=2
    if action in ("hit","double"):
     hand["player"].append(hand["shoe"].pop())
     if action=="hit" and _bj_score(hand["player"])<21:
      db.execute("UPDATE active_blackjack SET session_json=? WHERE user_id=?",(json.dumps(hand),u["id"]))
      return self.send_json(200,_bj_payload(hand,balance))
     if _bj_score(hand["player"])>21:payload=_bj_finish(db,u["id"],hand,balance,"BUST",False,0); return self.send_json(200,payload)
    while _bj_score(hand["dealer"])<17:hand["dealer"].append(hand["shoe"].pop())
    player_total,dealer_total=_bj_score(hand["player"]),_bj_score(hand["dealer"])
    if dealer_total>21 or player_total>dealer_total:payload=_bj_finish(db,u["id"],hand,balance,"WIN",True,round(hand["stake"]*2,2))
    elif player_total==dealer_total:payload=_bj_finish(db,u["id"],hand,balance,"PUSH",False,hand["stake"])
    else:payload=_bj_finish(db,u["id"],hand,balance,"DEALER WINS",False,0)
    return self.send_json(200,payload)
  if self.path=="/api/roulette":
   wagers=data.get("bets")
   if not isinstance(wagers,list) or not wagers or len(wagers)>100:return self.send_json(400,{"error":"Place at least one roulette bet."})
   options={x["id"]:x for x in GAMES["roulette"]["options"]}; parsed=[]
   try:
    for wager in wagers:
     option=options.get(str(wager.get("pick",""))); amount=round(float(wager.get("stake",0)),2)
     if not option or not 0<amount<=1000000:return self.send_json(400,{"error":"One of the roulette bets is invalid."})
     parsed.append((option,amount))
   except (ValueError,TypeError,AttributeError):return self.send_json(400,{"error":"One of the roulette bets is invalid."})
   total=round(sum(amount for _,amount in parsed),2)
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    if not acct or total>acct["balance"]:return self.send_json(400,{"error":"Your Paperplay balance is too low."})
    pocket=secrets.randbelow(37); returned=round(sum(amount*option["multiplier"] for option,amount in parsed if pocket in option["numbers"]),2); won=returned>0
    balance=round(acct["balance"]-total+returned,2); color="green" if pocket==0 else "red" if pocket in RED_NUMBERS else "black"
    label=f"{pocket} {color}"; outcome=f"Wheel: {label} · {len(parsed)} bet(s) · {('WIN' if won else 'LOSS')}"
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(u["id"],"roulette",f"{len(parsed)} bet(s)",outcome,total,int(won),returned,balance,now()))
   return self.send_json(200,{"ok":True,"number":pocket,"color":color,"won":won,"payout":returned,"balance":balance,"outcome":outcome})
  if self.path=="/api/vamos/spin":
   try: bet=round(float(data.get("bet",0)),2)
   except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid spin bet."})
   if not 0.05<=bet<=1000000:return self.send_json(400,{"error":"Bet must be between 0.05 and 1,000,000 credits."})
   with LOCK,database() as db:
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
    row=db.execute("SELECT session_json FROM active_vamos WHERE user_id=?",(u["id"],)).fetchone()
    bonus=json.loads(row["session_json"]) if row else None
    if bonus and bonus.get("casinoPick") is not None:return self.send_json(409,{"error":"Choose a casino before spinning again."})
    free=bool(bonus and bonus.get("freeSpins",0)>0)
    if bonus and not free:bonus=None
    if not free and bet>acct["balance"]:return self.send_json(400,{"error":"Your Paperplay balance is too low."})
    spin_bet=bonus["bet"] if free else bet
    balance=round(acct["balance"]-(0 if free else bet),2)
    sticky=bonus.get("sticky",[]) if free else []
    reels=_vamos_spin(sticky)
    payout=_vamos_wins(reels,spin_bet)
    tickets=sum(s=="TICKET" for rowx in reels for s in rowx)
    casinos=sum(s=="CASINO" for rowx in reels for s in rowx)
    if free:
     bonus["freeSpins"]-=1
     bonus["sticky"]=list({tuple(x) for x in sticky+[[c,r] for r in range(3) for c in range(3) if reels[r][c]=="WILD"]})
     if bonus["freeSpins"]<=0: bonus=None
    elif tickets>=3: bonus={"kind":"ticket","freeSpins":8,"sticky":[],"bet":bet}
    if casinos>=3:
     bonus=bonus or {"kind":"casino","freeSpins":0,"sticky":[],"bet":bet}
     bonus["kind"]="casino";bonus["casinoPick"]=secrets.randbelow(5);bonus["prize"]=round(bet*secrets.choice([5,10,15,20,40]),2)
    balance=round(balance+payout,2)
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    outcome=f"Vamos a Las Vegas · {'FREE SPIN' if free else 'SPIN'} · {('WIN' if payout else 'NO WIN')}"
    db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(u["id"],"vamos","free spin" if free else "spin",outcome,0 if free else bet,int(payout>0),payout,balance,now()))
    if bonus:db.execute("INSERT INTO active_vamos(user_id,session_json,created_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET session_json=excluded.session_json,created_at=excluded.created_at",(u["id"],json.dumps(bonus),now()))
    else:db.execute("DELETE FROM active_vamos WHERE user_id=?",(u["id"],))
   return self.send_json(200,{"reels":reels,"bet":spin_bet,"payout":payout,"balance":balance,"bonus":bonus,"freeSpin":free,"outcome":outcome})
  if self.path=="/api/vamos/choose":
   try:choice=int(data.get("choice",-1))
   except (ValueError,TypeError):return self.send_json(400,{"error":"Choose one of the five casinos."})
   if choice not in range(5):return self.send_json(400,{"error":"Choose one of the five casinos."})
   with LOCK,database() as db:
    row=db.execute("SELECT session_json FROM active_vamos WHERE user_id=?",(u["id"],)).fetchone()
    if not row:return self.send_json(409,{"error":"There is no casino bonus to choose."})
    bonus=json.loads(row["session_json"])
    if bonus.get("kind")!="casino" or bonus.get("casinoPick") is None:return self.send_json(409,{"error":"There is no casino bonus to choose."})
    prize=bonus["prize"] if choice==bonus["casinoPick"] else 0
    acct=db.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone();balance=round(acct["balance"]+prize,2)
    db.execute("UPDATE users SET balance=? WHERE id=?",(balance,u["id"]))
    db.execute("INSERT INTO games(user_id,game,pick,outcome,stake,won,payout,balance_after,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(u["id"],"vamos","casino pick",f"Casino Implosion · {'WIN' if prize else 'NO WIN'}",0,int(prize>0),prize,balance,now()))
    bonus.pop("casinoPick",None);bonus.pop("prize",None)
    if bonus.get("kind")=="casino" and bonus.get("freeSpins",0)==0:bonus=None
    if bonus:db.execute("UPDATE active_vamos SET session_json=? WHERE user_id=?",(json.dumps(bonus),u["id"]))
    else:db.execute("DELETE FROM active_vamos WHERE user_id=?",(u["id"],))
   return self.send_json(200,{"prize":prize,"balance":balance,"bonus":bonus})
  if self.path.startswith("/api/admin/"):
   if not self.admin(u):return
   if self.path=="/api/admin/approve":
    uid=int(data.get("userId",0)); action=data.get("action")
    if action not in ("approve","reject"):return self.send_json(400,{"error":"Unknown action."})
    with LOCK,database() as db:
     row=db.execute("SELECT id FROM users WHERE id=? AND status='pending'",(uid,)).fetchone()
     if not row:return self.send_json(404,{"error":"Signup request not found."})
     status="approved" if action=="approve" else "rejected"; db.execute("UPDATE users SET status=?,approved_at=? WHERE id=?",(status,now() if status=="approved" else None,uid))
    return self.send_json(200,{"ok":True})
   if self.path=="/api/admin/balance":
    try:uid=int(data.get("userId",0)); balance=round(float(data.get("balance",-1)),2)
    except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid balance."})
    if not 0<=balance<=100000000:return self.send_json(400,{"error":"Balance must be between 0 and 100,000,000 credits."})
    with LOCK,database() as db:
     row=db.execute("SELECT balance FROM users WHERE id=?",(uid,)).fetchone()
     if not row:return self.send_json(404,{"error":"Account not found."})
     previous=round(float(row["balance"]),2); delta=round(balance-previous,2)
     db.execute("UPDATE users SET balance=? WHERE id=?",(balance,uid))
     db.execute("INSERT INTO ledger(user_id,admin_id,amount,reason,balance_after,created_at) VALUES(?,?,?, ?,?,?)",(uid,u["id"],delta,f"Admin balance set to {balance:.2f}",balance,now()))
    return self.send_json(200,{"ok":True,"balance":balance})
   if self.path=="/api/admin/topup":
    try:uid=int(data.get("userId",0)); amount=round(float(data.get("amount",0)),2)
    except (ValueError,TypeError):return self.send_json(400,{"error":"Enter a valid amount."})
    if not 0<amount<=100000000:return self.send_json(400,{"error":"Amount must be between 0.01 and 100,000,000."})
    with LOCK,database() as db:
     row=db.execute("SELECT balance FROM users WHERE id=? AND status IN ('approved','pending')",(uid,)).fetchone()
     if not row:return self.send_json(404,{"error":"Active or pending account not found."})
     balance=round(row["balance"]+amount,2); db.execute("UPDATE users SET balance=? WHERE id=?",(balance,uid)); db.execute("INSERT INTO ledger(user_id,admin_id,amount,reason,balance_after,created_at) VALUES(?,?,?,'Admin credit top-up',?,?)",(uid,u["id"],amount,balance,now()))
    return self.send_json(200,{"ok":True})
   return self.send_json(404,{"error":"Not found."})
  return self.send_json(404,{"error":"Not found."})
 def do_HEAD(self):
  if self.path in ("/","/index.html","/games/blackjack.html","/games/european-roulette.html"):return super().do_HEAD()
  return self.send_error(404)
if __name__=="__main__":
 if not ACCESS_CODE:raise SystemExit("PAPERPLAY_ACCESS_CODE cannot be empty")
 init_db(); server=ThreadingHTTPServer((HOST,PORT),Handler); print(f"Paperplay server listening on port {PORT}")
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close()
