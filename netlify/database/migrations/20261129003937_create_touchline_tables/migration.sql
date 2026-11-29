CREATE TABLE "bets" (
	"id" serial PRIMARY KEY,
	"user_id" integer NOT NULL,
	"stake" double precision NOT NULL,
	"total_odds" double precision NOT NULL,
	"potential" double precision NOT NULL,
	"status" text NOT NULL,
	"legs_json" text NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"settled_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "login_failures" (
	"ip" text PRIMARY KEY,
	"failures" integer DEFAULT 0 NOT NULL,
	"locked_until" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "sessions" (
	"token" text PRIMARY KEY,
	"user_id" integer NOT NULL,
	"expires_at" timestamp with time zone NOT NULL
);
--> statement-breakpoint
CREATE TABLE "users" (
	"id" serial PRIMARY KEY,
	"username" text NOT NULL UNIQUE,
	"display_name" text NOT NULL,
	"password_hash" text NOT NULL,
	"status" text NOT NULL,
	"balance" double precision DEFAULT 0 NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"approved_at" timestamp with time zone,
	CONSTRAINT "users_status_check" CHECK ("status" IN ('pending','approved','rejected','admin'))
);
--> statement-breakpoint
CREATE INDEX "bets_user_idx" ON "bets" ("user_id","id" DESC NULLS LAST);--> statement-breakpoint
CREATE INDEX "bets_status_idx" ON "bets" ("status");--> statement-breakpoint
ALTER TABLE "bets" ADD CONSTRAINT "bets_user_id_users_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id");--> statement-breakpoint
ALTER TABLE "sessions" ADD CONSTRAINT "sessions_user_id_users_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE;