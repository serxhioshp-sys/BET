import { pgTable, serial, text, integer, doublePrecision, timestamp, index, check } from "drizzle-orm/pg-core";
import { sql } from "drizzle-orm";

export const users = pgTable(
  "users",
  {
    id: serial().primaryKey(),
    username: text().notNull().unique(),
    displayName: text("display_name").notNull(),
    passwordHash: text("password_hash").notNull(),
    status: text().notNull(),
    balance: doublePrecision().notNull().default(0),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    approvedAt: timestamp("approved_at", { withTimezone: true }),
  },
  (t) => [check("users_status_check", sql`${t.status} IN ('pending','approved','rejected','admin')`)],
);

export const bets = pgTable(
  "bets",
  {
    id: serial().primaryKey(),
    userId: integer("user_id").notNull().references(() => users.id),
    stake: doublePrecision().notNull(),
    totalOdds: doublePrecision("total_odds").notNull(),
    potential: doublePrecision().notNull(),
    status: text().notNull(),
    legsJson: text("legs_json").notNull(),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    settledAt: timestamp("settled_at", { withTimezone: true }),
  },
  (t) => [index("bets_user_idx").on(t.userId, t.id.desc()), index("bets_status_idx").on(t.status)],
);

export const sessions = pgTable("sessions", {
  token: text().primaryKey(),
  userId: integer("user_id").notNull().references(() => users.id, { onDelete: "cascade" }),
  expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
});

export const loginFailures = pgTable("login_failures", {
  ip: text().primaryKey(),
  failures: integer().notNull().default(0),
  lockedUntil: timestamp("locked_until", { withTimezone: true }),
});
