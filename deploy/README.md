# Deploying Spare Change to Oracle Cloud (ADR 0012, phase 7)

One small Ubuntu server, reachable only through a Cloudflare tunnel, with Cloudflare Access letting only you in.
Budget an hour. Everything here is free except the domain (about $10 a year).

## 1. Accounts (once)

- **Cloudflare:** an account, and your domain on it (buy it there, or move its nameservers there).
  Turn on two-factor sign-in.
- **Oracle Cloud:** sign up for the Always Free tier (a card is needed). Pick a home region that offers
  "Ampere A1" shapes. Turn on two-factor sign-in.
- **Alpaca:** your live account. Turn on two-factor sign-in.
- **Plaid:** sign up; the Trial plan gives production access for up to 10 bank links.

## 2. The server

1. Oracle Console > Compute > Instances > Create: image **Ubuntu 24.04**, shape **VM.Standard.A1.Flex** with
   1 OCPU and 6 GB memory, add your SSH public key, and keep the public IP for now (needed for SSH). If A1 is
   "out of capacity" everywhere, use **VM.Standard.E2.1.Micro** (Specialty and previous generation) with the x86
   Ubuntu 24.04 image: `install.sh` adds 2 GB of swap and runs one web worker on servers under 2 GB of memory.
2. In the instance's subnet security list, allow only SSH (port 22) inbound, **from your own IP address only**
   (source CIDR `<your-ip>/32`). Nothing else is opened: the website goes out through the Cloudflare tunnel.
   Keep Oracle's own iptables rules on the server; do not install ufw (Oracle advises against it on its images).
   `install.sh` turns off SSH passwords and root login.
3. SSH in: `ssh ubuntu@<public-ip>`.

## 3. The code

```bash
sudo mkdir -p /srv/spare && sudo git clone https://github.com/<you>/<your-copy>.git /srv/spare/app
```

A private copy needs a **read-only deploy key** (GitHub > repo > Settings > Deploy keys). Do not sign in with
`gh auth login` as root: that leaves a broad GitHub token on the server.

## 4. Install

```bash
sudo bash /srv/spare/app/deploy/install.sh        # first run creates /etc/spare/spare.env and stops
sudo nano /etc/spare/spare.env                      # fill it in (see deploy/env.example for how to make keys)
sudo bash /srv/spare/app/deploy/install.sh        # second run installs, migrates and starts everything
```

## 5. Cloudflare tunnel and Access

1. Cloudflare dashboard > Zero Trust > Networks > Tunnels > Create a tunnel (Cloudflared). Follow its
   Debian/Ubuntu (arm64) steps on the server; they end with `sudo cloudflared service install <token>`. Start that
   line with a space (or run `history -d` after) so the token is not kept in your shell history. `cloudflared`
   comes from Cloudflare's own apt repository, outside the hashed Python installs: an accepted dependency.
2. Public hostname: `spare.example.com` (your domain) > service `http://127.0.0.1:8000`.
3. Zero Trust > Access > Applications > Add a self-hosted app covering the **whole** hostname
   `spare.example.com` (no path). Policy: Allow, Include, Emails = your email only. Session duration: 24 hours or
   less. Add no Bypass rules and no service tokens. Copy the app's **AUD tag** into `SPARE_ACCESS_AUD`, your team domain
   (`<team>.cloudflareaccess.com`) into `SPARE_ACCESS_TEAM_DOMAIN`, and your email into `SPARE_ACCESS_EMAIL`.
4. `sudo systemctl restart spare-web`. Opening the site now asks Cloudflare for your email first.

## 6. Alpaca and Plaid keys

- Want to practise first? Set `SPARE_ALPACA_ENV=paper`, connect a paper account and let it run for a couple of
  weeks; then change it to `live`, restart, and connect your live account (ADR 0012, "Open owner decision").
- Alpaca dashboard > Connect / OAuth Apps > register an app with redirect URI
  `https://spare.example.com/connect/alpaca/callback`. Put its client id and secret in the env file.
- Plaid dashboard > Developers > Keys: the **production** client id and secret into the env file.
- `sudo systemctl restart spare-web`.

## 7. Your owner account

Nothing to do (ADR 0013). The first time you open the site through Cloudflare Access, the app makes your account
from your verified email. There is no app password or authenticator code. Keep 2-step verification on for the
Google (or other) account you sign in to Cloudflare with.

## 8. First use, in this order

1. Open `https://spare.example.com` and sign in through Cloudflare (for example with Google). That is the only sign-in.
2. Setup > Alpaca > Connect Alpaca (live).
3. Setup > Bank > Link bank, then Sync now.
4. Setup > Targets: choose your split and save.
5. Setup > Weekly buy: it runs every weekday at 15:30 UTC in **dry run**. After dry runs on two different days
   have shown a plan you agree with, turn on real orders there by typing "turn on real orders". Keep only what you mean to invest in
   Alpaca.

## Day to day

| Job | When (UTC) | What |
|---|---|---|
| `spare-sync.timer` | daily 13:00 | records new posted purchases as round-ups |
| `spare-buy.timer` | weekdays 15:30 | buys (or dry-runs) on your buy day |
| `spare-backup.timer` | daily 04:00 | encrypted backup to `/srv/spare/backups`, newest 30 kept |

- Logs: `journalctl -u spare-web -u spare-buy -u spare-sync --since today`.
- Update: `cd /srv/spare/app && sudo git pull && sudo bash deploy/install.sh`.
- Pause everything: Setup > Weekly buy > Pause (or `sudo systemctl stop spare-buy.timer`).
- Copy backups off the server now and then (`sudo cp /srv/spare/backups/* ~ && sudo chown ubuntu ~/spare-backup-*`,
  then `scp` them to your PC). Both keys also sit in `/etc/spare/spare.env` on the server; the two-key split only
  protects copies kept elsewhere. Backups leave out sign-in sessions.
- **Rebuild on a new server:** install as above with the same `SPARE_TOKEN_KEY` and `SPARE_BACKUP_KEY`. Then:
  ```bash
  sudo systemctl stop spare-web spare-sync.timer spare-buy.timer spare-backup.timer
  sudo install -o spare -g spare -m 600 ~/spare-backup-XXXX.bin /srv/spare/restore/in.bin
  sudo bash /srv/spare/app/deploy/manage.sh restore_backup /srv/spare/restore/in.bin /srv/spare/restore/out
  sudo rm -f /srv/spare/db/app.sqlite3-wal /srv/spare/db/app.sqlite3-shm
  sudo install -o spare -g spare -m 600 /srv/spare/restore/out/db/app.sqlite3 /srv/spare/db/app.sqlite3
  sudo rm -rf /srv/spare/state && sudo cp -a /srv/spare/restore/out/state /srv/spare/state && sudo chown -R spare:spare /srv/spare/state
  sudo systemctl start spare-web spare-sync.timer spare-buy.timer spare-backup.timer
  ```

## Security checklist

- [ ] Oracle's security list allows only SSH, only from your IP; the site has no public port.
- [ ] SSH: keys only, no root login (set by `install.sh`).
- [ ] Cloudflare Access allows only your email.
- [ ] `/etc/spare/spare.env` is `root:spare 640`; the keys are also saved off the server, and
      `SPARE_BACKUP_KEY` differs from `SPARE_TOKEN_KEY` (the backup refuses otherwise).
- [ ] Two-factor sign-in on Oracle, Cloudflare, Alpaca, Plaid and GitHub.
- [ ] Real orders stay off until dry runs on two days looked right.
