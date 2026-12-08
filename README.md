# Paperplay

Paperplay is a play-credit casino with persistent accounts and administrator-managed credit balances. Its games include European roulette, blackjack, Vamos a Las Vegas, and Rocketbust, a server-set rocket crash game with automatic cashout targets.

## Run locally

```sh
cd /home/serxho/Projects/paperplay
python3 server.py
```

Open `http://localhost:8000`. New players sign up with a username and password, start with 0 account credits, and wait for admin approval. Contact the admin at **+44 7836 642793** to request account approval or a credit top-up.

The admin account is username `admin`, password `rruleta777` by default. Set `PAPERPLAY_ACCESS_CODE` to change it.

## Data and deployment

Accounts, account-credit balances, completed Paperplay rounds, and admin credit top-ups are stored in SQLite. Imported blackjack is a standalone free-play table and does not alter the account ledger or Paperplay history. For Render, the supplied `render.yaml` mounts a persistent disk at `/var/data`.

Rocketbust uses virtual Paperplay credits. Each crash point is selected by the server, stakes are debited when a round starts, an automatic cashout target is chosen before launch and settled by the server, and completed rounds are recorded in account history.

All credits are for entertainment and practice only. No real-money gambling, deposits, withdrawals, or prizes are supported.
