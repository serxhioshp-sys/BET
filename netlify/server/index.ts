// Touchline accounts and paper-betting API, running as a Netlify Server.
// Port of the original server.py: same routes, same JSON responses, same rules.
import type { Config, Context } from "@netlify/server";
import { onStart } from "@netlify/server";
import { pbkdf2Sync, randomBytes, timingSafeEqual } from "node:crypto";
import { and, desc, eq, gte, sql } from "drizzle-orm";
import { db } from "../../db/index.ts";
import { bets, loginFailures, sessions, users } from "../../db/schema.ts";

const ACCESS_CODE = process.env.PAPERPLAY_ACCESS_CODE || "SERXHOBET";
const TIME_ZONE = process.env.PAPERPLAY_TIMEZONE || "Europe/Tirane";
const SESSION_SECONDS = 86400;
const LEAGUES: [string, string, string][] = [
  ["eng.1", "Liga Premier", "🏴"],
  ["esp.1", "La Liga", "🇪🇸"],
  ["ita.1", "Serie A", "🇮🇹"],
  ["ger.1", "Bundesliga", "🇩🇪"],
  ["fra.1", "Ligue 1", "🇫🇷"],
];
const MARKET_ODDS: Record<string, Record<string, number>> = {
  result: { "1": 1.8, X: 3.4, "2": 4.2 },
  double: { "1X": 1.28, "12": 1.32, X2: 1.78 },
  btts: { Yes: 1.86, No: 1.92 },
  goals: { "Over 1.5": 1.34, "Under 1.5": 3.15, "Over 2.5": 1.9, "Under 2.5": 1.9, "Over 3.5": 3.15, "Under 3.5": 1.34 },
};

type Match = {
  id: string; league: string; flag: string; home: string; away: string; ha: string; aa: string;
  hLogo: string; aLogo: string; score: [number, number]; state: string; minute: string; status: string; kickoff: string;
};
type User = typeof users.$inferSelect;
type Leg = { matchId: string; marketId: string; pick: string; result?: string; [k: string]: unknown };

// ---------- passwords (same format as server.py: salthex:pbkdf2hex) ----------
function passwordHash(password: string, salt = randomBytes(16)) {
  return salt.toString("hex") + ":" + pbkdf2Sync(password, salt, 240000, 32, "sha256").toString("hex");
}
function verifyPassword(password: string, saved: string) {
  try {
    const [saltHex, digest] = saved.split(":", 2);
    const actual = pbkdf2Sync(password, Buffer.from(saltHex, "hex"), 240000, 32, "sha256");
    const expected = Buffer.from(digest, "hex");
    return expected.length === actual.length && timingSafeEqual(actual, expected);
  } catch {
    return false;
  }
}

// ---------- admin account is (re)seeded on every start, like init_db() ----------
onStart(async () => {
  const hash = passwordHash(ACCESS_CODE);
  await db
    .insert(users)
    .values({ username: "admin", displayName: "Admin", passwordHash: hash, status: "admin", balance: 0 })
    .onConflictDoUpdate({ target: users.username, set: { passwordHash: hash, status: "admin", displayName: "Admin" } });
});

// ---------- live scores (ESPN), cached for 5 s per instance ----------
const scoreCache: { at: number; matches: Match[]; error: boolean; pending: Promise<void> | null } = {
  at: 0, matches: [], error: false, pending: null,
};

const teamLogo = (team: any) => (typeof team?.logo === "string" && team.logo.startsWith("https://a.espncdn.com/") ? team.logo : "");

function localDate() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  return parts.replaceAll("-", "");
}

async function fetchLeague([code, league, flag]: [string, string, string], date: string): Promise<Match[]> {
  const url = `https://site.api.espn.com/apis/site/v2/sports/soccer/${code}/scoreboard?dates=${date}`;
  const res = await fetch(url, {
    headers: { "User-Agent": "Touchline-PaperPlay/1.0", Accept: "application/json" },
    signal: AbortSignal.timeout(8000),
  });
  if (!res.ok) throw new Error(`ESPN ${res.status}`);
  const payload: any = await res.json();
  const output: Match[] = [];
  for (const event of payload.events ?? []) {
    const comp = (event.competitions ?? [{}])[0] ?? {};
    const competitors = comp.competitors ?? [];
    const home = competitors.find((t: any) => t.homeAway === "home");
    const away = competitors.find((t: any) => t.homeAway === "away");
    if (!home || !away) continue;
    const ht = home.team ?? {}, at = away.team ?? {};
    const state = comp.status?.type?.state || event.status?.type?.state || "pre";
    let kickoff = "—";
    const d = new Date(event.date ?? "");
    if (!Number.isNaN(d.getTime())) {
      kickoff = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
    }
    const clock = comp.status?.displayClock || event.status?.displayClock || "LIVE";
    output.push({
      id: String(event.id ?? ""), league, flag,
      home: ht.displayName ?? "Home", away: at.displayName ?? "Away",
      ha: ht.abbreviation ?? "HOM", aa: at.abbreviation ?? "AWY",
      hLogo: teamLogo(ht), aLogo: teamLogo(at),
      score: [Math.trunc(Number(home.score || 0)) || 0, Math.trunc(Number(away.score || 0)) || 0],
      state, minute: clock,
      status: state === "post" ? "PËRFUNDUAR" : "NË VIJIM",
      kickoff,
    });
  }
  return output;
}

async function refreshMatches() {
  const date = localDate();
  const results = await Promise.allSettled(LEAGUES.map((l) => fetchLeague(l, date)));
  const matches = results.flatMap((r) => (r.status === "fulfilled" ? r.value : []));
  const failures = results.filter((r) => r.status === "rejected").length;
  const order: Record<string, number> = { in: 0, pre: 1, post: 2 };
  matches.sort((a, b) => (order[a.state] ?? 3) - (order[b.state] ?? 3));
  const error = failures === LEAGUES.length;
  if (!error || !scoreCache.matches.length) Object.assign(scoreCache, { matches, error });
  scoreCache.at = Date.now();
}

async function getMatches(): Promise<[Match[], boolean]> {
  if (Date.now() - scoreCache.at >= 5000) {
    scoreCache.pending ??= refreshMatches().finally(() => { scoreCache.pending = null; });
    await scoreCache.pending;
  }
  return [scoreCache.matches, scoreCache.error];
}

// ---------- settlement ----------
function grades(leg: Leg, [home, away]: [number, number]) {
  const total = home + away, pick = leg.pick ?? "", market = leg.marketId ?? "result";
  if (market === "result") return pick === "1" ? home > away : pick === "X" ? home === away : away > home;
  if (market === "double") return pick === "1X" ? home >= away : pick === "12" ? home !== away : away >= home;
  if (market === "btts") return pick === "Yes" ? home > 0 && away > 0 : home === 0 || away === 0;
  if (market === "goals") {
    const line = Number(pick.match(/[\d.]+/)?.[0] ?? 0);
    return pick.startsWith("Over") ? total > line : total < line;
  }
  return false;
}

async function settleAll(matches: Match[]) {
  const byId = new Map(matches.map((m) => [m.id, m]));
  if (![...byId.values()].some((m) => m.state === "post")) return;
  await db.transaction(async (tx) => {
    // Lock pending bets so concurrent instances never pay the same bet twice.
    const pending = await tx.select().from(bets).where(eq(bets.status, "Në pritje")).for("update", { skipLocked: true });
    for (const bet of pending) {
      const legs: Leg[] = JSON.parse(bet.legsJson);
      let done = true, won = true;
      for (const leg of legs) {
        const match = byId.get(String(leg.matchId));
        if (!match || match.state !== "post") { done = false; continue; }
        if (!grades(leg, match.score)) won = false;
        leg.result = match.score.join(" : ");
      }
      if (!done) continue;
      await tx.update(bets)
        .set({ status: won ? "Fitues" : "Humbës", legsJson: JSON.stringify(legs), settledAt: new Date() })
        .where(eq(bets.id, bet.id));
      if (won) await tx.update(users).set({ balance: sql`${users.balance} + ${bet.potential}` }).where(eq(users.id, bet.userId));
    }
  });
}

// ---------- helpers ----------
const userDict = (u: User) => ({
  id: u.id, username: u.username, displayName: u.displayName, status: u.status, balance: u.balance,
  createdAt: u.createdAt.toISOString(),
});
const betDict = (b: typeof bets.$inferSelect & { username: string }) => ({
  id: b.id, userId: b.userId, username: b.username, stake: b.stake, odd: b.totalOdds, potential: b.potential,
  status: b.status, legs: JSON.parse(b.legsJson), time: b.createdAt.toISOString(),
});
const betColumns = {
  id: bets.id, userId: bets.userId, stake: bets.stake, totalOdds: bets.totalOdds, potential: bets.potential,
  status: bets.status, legsJson: bets.legsJson, createdAt: bets.createdAt, settledAt: bets.settledAt, username: users.username,
};

function json(status: number, payload: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...headers },
  });
}

function readToken(req: Request) {
  const cookie = req.headers.get("cookie") ?? "";
  const m = cookie.match(/(?:^|;\s*)touchline_session=([^;]*)/);
  return m ? decodeURIComponent(m[1]) : "";
}

async function currentUser(req: Request): Promise<User | null> {
  const token = readToken(req);
  if (!token) return null;
  const [row] = await db.select({ user: users, expiresAt: sessions.expiresAt })
    .from(sessions).innerJoin(users, eq(users.id, sessions.userId)).where(eq(sessions.token, token));
  if (!row || row.expiresAt.getTime() < Date.now()) {
    if (row) await db.delete(sessions).where(eq(sessions.token, token));
    return null;
  }
  await db.update(sessions).set({ expiresAt: new Date(Date.now() + SESSION_SECONDS * 1000) }).where(eq(sessions.token, token));
  return row.user;
}

async function requireUser(req: Request): Promise<User | Response> {
  const user = await currentUser(req);
  if (!user) return json(401, { error: "Hyr në llogari përsëri." });
  if (user.status !== "approved" && user.status !== "admin") return json(403, { error: "Llogaria nuk është aktive." });
  return user;
}

async function sessionCookie(req: Request, userId: number) {
  const token = randomBytes(32).toString("base64url");
  await db.insert(sessions).values({ token, userId, expiresAt: new Date(Date.now() + SESSION_SECONDS * 1000) });
  // Occasional cleanup of expired sessions.
  if (Math.random() < 0.05) await db.delete(sessions).where(sql`${sessions.expiresAt} < now()`);
  const secure = new URL(req.url).protocol === "https:" ? "; Secure" : "";
  return `touchline_session=${token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${SESSION_SECONDS}${secure}`;
}

const adminOnly = () => json(403, { error: "Kjo veçori është vetëm për administratorin." });

// ---------- routes ----------
async function handleGet(req: Request, path: string) {
  if (path === "/healthz") {
    try {
      await db.execute(sql`SELECT 1`);
      return json(200, { ok: true });
    } catch {
      return json(503, { ok: false, error: "Databaza nuk është gati." });
    }
  }
  if (path === "/api/state") {
    const auth = await requireUser(req);
    if (auth instanceof Response) return auth;
    const [matches, feedError] = await getMatches();
    await settleAll(matches);
    const [user] = await db.select().from(users).where(eq(users.id, auth.id));
    const mine = await db.select(betColumns).from(bets).innerJoin(users, eq(users.id, bets.userId))
      .where(eq(bets.userId, user.id)).orderBy(desc(bets.id));
    const response: Record<string, unknown> = { user: userDict(user), bets: mine.map(betDict), matches, feedError };
    if (user.status === "admin") {
      const allUsers = await db.select().from(users)
        .orderBy(sql`CASE ${users.status} WHEN 'pending' THEN 0 ELSE 1 END`, desc(users.createdAt));
      const allBets = await db.select(betColumns).from(bets).innerJoin(users, eq(users.id, bets.userId)).orderBy(desc(bets.id));
      response.users = allUsers.map(userDict);
      response.allBets = allBets.map(betDict);
    }
    return json(200, response);
  }
  return json(404, { error: "Nuk u gjet." });
}

async function handlePost(req: Request, path: string, context: Context) {
  let data: any;
  try {
    const raw = await req.text();
    data = raw ? JSON.parse(raw) : {};
    if (!data || typeof data !== "object" || Array.isArray(data)) data = {};
  } catch {
    return json(400, { error: "Kërkesë e pavlefshme." });
  }

  if (path === "/api/signup") {
    const username = String(data.username ?? "").trim().toLowerCase();
    let display = String(data.displayName ?? "").trim().slice(0, 60);
    const password = String(data.password ?? "");
    if (!/^[a-z0-9_.-]{3,24}$/.test(username)) return json(400, { error: "Emri duhet të ketë 3–24 shenja: shkronja, numra, pikë, _ ose - ." });
    if (username === "admin") return json(400, { error: "Ky emër përdoret nga administratori." });
    if (password.length < 8) return json(400, { error: "Fjalëkalimi duhet të ketë të paktën 8 shenja." });
    if (!display) display = username;
    const inserted = await db.insert(users)
      .values({ username, displayName: display, passwordHash: passwordHash(password), status: "pending", balance: 0 })
      .onConflictDoNothing({ target: users.username }).returning({ id: users.id });
    if (!inserted.length) return json(409, { error: "Ky emër përdoruesi është marrë." });
    return json(201, { ok: true, message: "Llogaria u krijua. Prit miratimin e administratorit." });
  }

  if (path === "/api/login") {
    const ip = context.ip || "unknown";
    const [fail] = await db.select().from(loginFailures).where(eq(loginFailures.ip, ip));
    if (fail?.lockedUntil && fail.lockedUntil.getTime() > Date.now()) return json(429, { error: "Shumë përpjekje. Provo përsëri pas 15 minutash." });
    const username = String(data.username ?? "").trim().toLowerCase();
    const password = String(data.password ?? "");
    const [user] = await db.select().from(users).where(eq(users.username, username));
    if (!user || !verifyPassword(password, user.passwordHash)) {
      const failures = (fail && !(fail.lockedUntil && fail.lockedUntil.getTime() <= Date.now()) ? fail.failures : 0) + 1;
      const lockedUntil = failures >= 8 ? new Date(Date.now() + 900_000) : null;
      await db.insert(loginFailures).values({ ip, failures, lockedUntil })
        .onConflictDoUpdate({ target: loginFailures.ip, set: { failures, lockedUntil } });
      if (failures >= 8) return json(429, { error: "Shumë përpjekje. Provo përsëri pas 15 minutash." });
      return json(401, { error: "Emri ose fjalëkalimi është i pasaktë." });
    }
    await db.delete(loginFailures).where(eq(loginFailures.ip, ip));
    if (user.status === "pending") return json(403, { error: "Llogaria pret miratimin e administratorit." });
    if (user.status === "rejected") return json(403, { error: "Kërkesa për llogari nuk u miratua." });
    return json(200, { ok: true, user: userDict(user) }, { "Set-Cookie": await sessionCookie(req, user.id) });
  }

  if (path === "/api/logout") {
    const token = readToken(req);
    if (token) await db.delete(sessions).where(eq(sessions.token, token));
    return json(200, { ok: true }, { "Set-Cookie": "touchline_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" });
  }

  const auth = await requireUser(req);
  if (auth instanceof Response) return auth;
  const user = auth;

  if (path === "/api/place-bet") {
    const [matches] = await getMatches();
    const byId = new Map(matches.map((m) => [m.id, m]));
    const raw = data.legs;
    if (!Array.isArray(raw) || raw.length < 1 || raw.length > 20) return json(400, { error: "Zgjidh nga 1 deri në 20 ndeshje për kombinimin." });
    const legs: Leg[] = [];
    const seen = new Set<string>();
    let totalOdds = 1;
    for (const item of raw) {
      if (!item || typeof item !== "object" || Array.isArray(item)) return json(400, { error: "Përzgjedhja nuk është e vlefshme." });
      const mid = String(item.matchId ?? ""), market = String(item.marketId ?? ""), pick = String(item.pick ?? "");
      const match = byId.get(mid);
      const odd = Object.hasOwn(MARKET_ODDS, market) && Object.hasOwn(MARKET_ODDS[market], pick) ? MARKET_ODDS[market][pick] : undefined;
      if (!match || match.state === "post" || odd === undefined) return json(409, { error: "Një ndeshje ose përzgjedhje nuk është më e vlefshme." });
      const key = `${mid}|${market}`;
      if (seen.has(key)) return json(400, { error: "Ka më shumë se një zgjedhje nga i njëjti treg i ndeshjes." });
      seen.add(key);
      totalOdds *= odd;
      legs.push({
        matchId: mid, home: match.home, away: match.away, league: match.league, marketId: market,
        marketLabel: String(item.marketLabel ?? "").slice(0, 60), pick,
        selectionLabel: String(item.selectionLabel ?? "").slice(0, 80), odd,
      });
    }
    const stake = Number(data.stake ?? 0);
    if (!Number.isFinite(stake)) return json(400, { error: "Vendos shumën e bastit." });
    if (!(stake > 0 && stake <= 1_000_000) || totalOdds > 100_000_000) return json(400, { error: "Kontrollo shumën ose koeficientin e kombinuar." });
    const potential = Math.round(stake * totalOdds * 100) / 100;
    const ok = await db.transaction(async (tx) => {
      const debited = await tx.update(users).set({ balance: sql`${users.balance} - ${stake}` })
        .where(and(eq(users.id, user.id), gte(users.balance, stake))).returning({ id: users.id });
      if (!debited.length) return false;
      await tx.insert(bets).values({ userId: user.id, stake, totalOdds, potential, status: "Në pritje", legsJson: JSON.stringify(legs) });
      return true;
    });
    if (!ok) return json(400, { error: "Bilanci nuk mjafton për këtë bast." });
    return json(200, { ok: true });
  }

  if (path === "/api/admin/approve") {
    if (user.status !== "admin") return adminOnly();
    const uid = Math.trunc(Number(data.userId ?? 0)) || 0;
    const action = data.action;
    if (action !== "approve" && action !== "reject") return json(400, { error: "Veprimi nuk njihet." });
    const status = action === "approve" ? "approved" : "rejected";
    const updated = await db.update(users)
      .set({ status, approvedAt: status === "approved" ? new Date() : null })
      .where(and(eq(users.id, uid), eq(users.status, "pending"))).returning({ id: users.id });
    if (!updated.length) return json(404, { error: "Kërkesa nuk u gjet." });
    return json(200, { ok: true });
  }

  if (path === "/api/admin/topup") {
    if (user.status !== "admin") return adminOnly();
    const uid = Math.trunc(Number(data.userId ?? 0));
    const amount = Number(data.amount ?? 0);
    if (!Number.isFinite(uid) || !Number.isFinite(amount)) return json(400, { error: "Llogaria ose shuma nuk është e vlefshme." });
    if (!(amount > 0 && amount <= 100_000_000)) return json(400, { error: "Shuma duhet të jetë mbi zero dhe jo më shumë se 100.000.000 AL." });
    const updated = await db.update(users).set({ balance: sql`${users.balance} + ${amount}` })
      .where(and(eq(users.id, uid), eq(users.status, "approved"))).returning({ id: users.id });
    if (!updated.length) return json(404, { error: "Llogaria aktive nuk u gjet." });
    return json(200, { ok: true });
  }

  if (path.startsWith("/api/admin/") && user.status !== "admin") return adminOnly();
  return json(404, { error: "Nuk u gjet." });
}

export default async (req: Request, context: Context) => {
  const path = new URL(req.url).pathname;
  try {
    if (req.method === "GET" || req.method === "HEAD") return await handleGet(req, path);
    if (req.method === "POST") return await handlePost(req, path, context);
    return json(405, { error: "Metoda nuk lejohet." });
  } catch (error) {
    console.error(error);
    return json(500, { error: "Gabim i brendshëm i serverit. Provo përsëri." });
  }
};

export const config: Config = {
  path: ["/api/*", "/healthz"],
};
