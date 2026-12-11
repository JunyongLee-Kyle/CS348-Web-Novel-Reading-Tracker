# Deployment: Google Cloud VM

This document records how the Web Novel Reading Tracker was deployed for
grading, how to check and maintain it, and how to remove it afterwards.
Everything below was actually run on December 10–11, 2026 (UTC times on
the server). Passwords, keys, and certificates are **not** in this
repository. They exist only on the VM, in root-only files.

| | |
|---|---|
| **Public URL** | **<https://35.208.69.28/>** (trusted Let's Encrypt certificate for the IP address) |
| Login | HTTP Basic Auth, username `cs348`. The password is given to the TA privately, never in Git. |
| Plain HTTP | `http://35.208.69.28/` only redirects to HTTPS. It never asks for the password. |
| Available until | **December 23, 2026, 11:59 PM Eastern** (= December 24, 04:59 UTC) |

---

## 1. Architecture

```
Browser ──HTTPS:443──▶ Nginx ──Unix socket──▶ Gunicorn (2 workers) ──▶ Flask app ──▶ SQLite (WAL)
          (TLS, Basic Auth,    /run/novel-tracker.sock   user noveltracker            /var/lib/novel-tracker/novels.db
           security headers)   www-data:www-data 0660    conda env cs348_stage3
Browser ──HTTP:80───▶ Nginx: Let's Encrypt challenge files + redirect to HTTPS (no app, no password)
```

| Part | Version / location |
|---|---|
| VM | `cs348-novel-tracker`, e2-small (2 vCPU, 2 GB RAM), 20 GB disk, us-central1-a, project `<gcp-project-id>` |
| Static IP | `cs348-novel-tracker-ip` = 35.208.69.28 |
| OS | Ubuntu 26.04.1 LTS. System Python 3.14.4 and system SQLite 3.46.1 were **not changed** |
| App Python | Miniforge 26.9.4-2 in `/opt/miniforge3`, env `cs348_stage3`: **Python 3.13.18, SQLite 3.55.0**, Flask 3.1.3, Flask-WTF 1.3.0, Gunicorn 27.0.1 |
| Exact packages | `docs/deployment/conda-linux-64-explicit.txt` (URLs + MD5 hashes) and `docs/deployment/conda-packages.txt` |
| Web server | Nginx 1.28.3-2ubuntu1.14 (Ubuntu package) |
| Certificates | lego 5.9.0 (`/usr/local/bin/lego`), Let's Encrypt `shortlived` profile (160 hours), data in `/etc/lego` (root only) |
| Code | `/opt/novel-tracker` (Git checkout, owned by root, files 644: **read-only for the service user**) |
| Data | `/var/lib/novel-tracker/novels.db` (+ `backups/`), owned by `noveltracker`, mode 750/640 |
| Secrets | `/etc/novel-tracker/secret_key`, `/etc/novel-tracker/basic_auth_password` (root:root 600); `/etc/nginx/novel-tracker.htpasswd` (root:www-data 640, SHA-512 crypt hash) |
| Config files in Git | `deploy/systemd/*`, `deploy/nginx/*` (no secrets in them) |

### Why the SQLite version matters

SQLite's documentation describes a WAL-reset bug in versions 3.7.0–3.51.2
that *"could, in rare cases, lead to database corruption"* when two
connections write or checkpoint at the same instant. It is fixed in 3.51.3
([wal.html](https://www.sqlite.org/wal.html#the_wal_reset_bug)). The app
uses WAL with several Gunicorn workers, so the server runs Python with
**SQLite 3.55.0**, checked with the Python that actually serves requests:

```
/opt/miniforge3/envs/cs348_stage3/bin/python -c "import sqlite3; print(sqlite3.sqlite_version)"
3.55.0
```

Ubuntu's own package (`libsqlite3-0 3.46.1-9ubuntu0.5`) also has the fix
backported. Its changelog says, for `3.46.1-9ubuntu0.4`, *"Fix WAL-Reset
corruption race. (LP: #2171337)"*. The deployment still uses the conda
environment, because upstream SQLite documents 3.51.3+ as fixed and the
system Python must not be modified.

---

## 2. Security decisions

| Topic | What was done | Why |
|---|---|---|
| Access control | Nginx Basic Auth (one shared account), reachable from any network | The TA must be able to reach it from anywhere. No IP allowlist. |
| Password never over HTTP | Basic Auth exists **only** in the port-443 server. Port 80 returns redirects and challenge files only. | Browsers only send Basic Auth credentials after a 401 from that origin, and `http://` never sends a 401. |
| HTTPS | Trusted Let's Encrypt certificate for the bare IP (generally available since Jan 15, 2026: [announcement](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability/)) | Tested on the **staging** server first, then production. No domain purchase needed. |
| HSTS | Not used | Browsers ignore HSTS for IP addresses ([RFC 6797 §8.1](https://www.rfc-editor.org/rfc/rfc6797#section-8.1)). |
| CSRF | Flask-WTF `CSRFProtect`: every POST (add, edit, delete) needs a token from this site's own form. Over HTTPS it also requires a same-origin `Referer`. | With Basic Auth, the browser attaches credentials to requests that other sites trigger, so a login alone does not prove intent. |
| Session cookie | `Secure; HttpOnly; SameSite=Lax`. Secret key from a root-only file, given to the service via systemd `LoadCredential` | The key never appears in Git or in the unit file. |
| Security headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `CSP: frame-ancestors 'none'`, `Referrer-Policy: same-origin`, `server_tokens off` | `same-origin` (not `no-referrer`) because Flask-WTF checks the Referer on HTTPS. |
| Rate limit | 10 requests/s per IP (burst 40) | Slows password guessing. Normal use never reaches it. |
| Service user | `noveltracker`: system account, shell `/usr/sbin/nologin`, home `/nonexistent` | Cannot log in. Cannot write the code. |
| systemd hardening | `ProtectSystem=strict` (only `/var/lib/novel-tracker` writable), `NoNewPrivileges`, `PrivateTmp`, `PrivateDevices`, empty capability set, … | `systemd-analyze security` exposure 4.0 ("OK"). |
| Socket | `/run/novel-tracker.sock` owned `www-data:www-data`, mode `0660` | Only Nginx (and root) can connect. Tested: `www-data` → 200, normal user → denied. |
| SSH | Key-only. `PermitRootLogin no`, `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `MaxAuthTries 3` (`/etc/ssh/sshd_config.d/10-cs348-hardening.conf`) | Port 22 stays open to `0.0.0.0/0` because Google's browser SSH needs it for VMs with an external IP ([docs](https://cloud.google.com/compute/docs/ssh-in-browser)). |
| Firewall | 80 (`default-allow-http`, tag `http-server`), 443 (`allow-https-novel-tracker`, tag `novel-tracker-https`, **this VM only**), 22, ICMP. `default-allow-rdp` **disabled** (no Windows VMs in the project). | Only the needed ports. |

---

## 3. How it was deployed (commands actually used)

Commands marked **[Mac]** were run on the developer's Mac. **[VM]** commands
ran on the VM as root (through `sudo`). The originals were run through
`gcloud compute ssh <vm-user>@cs348-novel-tracker --zone us-central1-a`.

**Placeholders used below** (replace them with your own values):

| Placeholder | Meaning |
|---|---|
| `<gcp-project-id>` | The Google Cloud project ID that holds the VM (Console → project picker) |
| `<vm-user>` | Your Linux username on the VM (the one `gcloud compute ssh` creates for your Google account) |

The VM name (`cs348-novel-tracker`), zone (`us-central1-a`), and static IP
name (`cs348-novel-tracker-ip`) are the real values used.

### 3.1 Access from the Mac

```bash
# [Mac] Google Cloud CLI (Homebrew), then sign in through the browser
brew install --cask gcloud-cli
gcloud auth login
gcloud config set project <gcp-project-id>
gcloud config set compute/zone us-central1-a
gcloud config set compute/region us-central1

# [Mac] Always name the Linux user (otherwise gcloud uses the Mac username)
gcloud compute ssh <vm-user>@cs348-novel-tracker --zone us-central1-a
```

### 3.2 Swap (1 GB file on the existing disk)

```bash
# [VM]
fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

### 3.3 Miniforge and the `cs348_stage3` environment

```bash
# [VM] Download a fixed release and verify its SHA-256 two ways
V=26.9.4-2; F=Miniforge3-$V-Linux-x86_64.sh
B=https://github.com/conda-forge/miniforge/releases/download/$V
curl -fsSLO $B/$F && curl -fsSLO $B/$F.sha256
sha256sum -c $F.sha256              # official checksum file  -> OK
sha256sum $F                        # also compared with the GitHub release asset digest:
                                    # bbaf16b3897da24c4be50315934ba74848f617b4495982841d6a0a60e0edbbdf
bash $F -b -p /opt/miniforge3       # -b: does not edit any .bashrc

# Environment from conda-forge only (dry run first, then for real)
/opt/miniforge3/bin/conda create -n cs348_stage3 --override-channels -c conda-forge \
    "python=3.13" "sqlite>=3.51.3" "flask>=3,<4" "flask-wtf>=1.2,<2" gunicorn

# Record exact versions (copied to docs/deployment/)
/opt/miniforge3/bin/conda list -n cs348_stage3 --explicit --md5 > conda-linux-64-explicit.txt
```

To recreate the identical environment elsewhere:
`conda create -n cs348_stage3 --file docs/deployment/conda-linux-64-explicit.txt`.

### 3.4 Service user, code, data, secret key

```bash
# [Mac] Package the committed code and make a consistent copy of the local database
git bundle create novel-tracker.bundle main before-step3
python3 -c "import sqlite3; s=sqlite3.connect('file:novels.db?mode=ro', uri=True); d=sqlite3.connect('deploy-copy.db'); s.backup(d)"
gcloud compute scp novel-tracker.bundle deploy-copy.db <vm-user>@cs348-novel-tracker:/tmp/ --zone us-central1-a

# [VM]
useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin noveltracker
git clone --branch main /tmp/novel-tracker.bundle /opt/novel-tracker
chown -R root:root /opt/novel-tracker
find /opt/novel-tracker -type d -exec chmod 755 {} +; find /opt/novel-tracker -type f -exec chmod 644 {} +

install -d -o noveltracker -g noveltracker -m 750 /var/lib/novel-tracker /var/lib/novel-tracker/backups
install -o noveltracker -g noveltracker -m 640 /tmp/deploy-copy.db /var/lib/novel-tracker/novels.db

install -d -m 700 /etc/novel-tracker
(umask 077; /opt/miniforge3/envs/cs348_stage3/bin/python -c "import secrets; print(secrets.token_hex(32))" > /etc/novel-tracker/secret_key)

# Tests (as the service user; they use temporary databases only) and the idempotent migration check
cd /opt/novel-tracker
sudo -u noveltracker env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
    /opt/miniforge3/envs/cs348_stage3/bin/python -m unittest discover -s tests     # Ran 72 tests ... OK
```

The local `novels.db` was only **read** (backup API, read-only URI).
The deployed copy's row hash (SHA-256 over every row of all three tables)
equals the local one: `5b15c58e…52a6`, 15 novels.

### 3.5 Gunicorn under systemd

```bash
# [VM] Files from deploy/systemd/ in this repository
install -m 644 novel-tracker.socket novel-tracker.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now novel-tracker.socket novel-tracker.service
```

`ExecStart` uses `/opt/miniforge3/envs/cs348_stage3/bin/gunicorn`, and the
running workers' executable is confirmed with
`readlink /proc/<pid>/exe` → `/opt/miniforge3/envs/cs348_stage3/bin/python3.13`.
Gunicorn 27's optional control socket is turned off (`--no-control-socket`).
It would try to write to the service user's nonexistent home.

### 3.6 Nginx, Let's Encrypt, Basic Auth

```bash
# [VM] Nginx with the port-80 config only (deploy/nginx/novel-tracker-http.conf)
apt-get install -y nginx
install -d -m 755 /var/www/acme/.well-known/acme-challenge
rm /etc/nginx/sites-enabled/default
install -m 644 novel-tracker-http.conf /etc/nginx/sites-available/
ln -s /etc/nginx/sites-available/novel-tracker-http.conf /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx

# [VM] lego 5.9.0: tarball checked against the release checksums file AND the GitHub asset digest
#   996d191bd3684e812df703d8dd72cf4f8afe8965f41c5bf49da1f2df9904a793  lego_v5.9.0_linux_amd64.tar.gz
install -m 755 lego /usr/local/bin/lego

# 1) STAGING test (untrusted test CA, no rate-limit risk): succeeded
lego run --server letsencrypt-staging --accept-tos --domains 35.208.69.28 \
    --http --http.webroot /var/www/acme --profile shortlived --key-type EC256 --path /root/lego-staging
# 2) PRODUCTION
install -d -m 700 /etc/lego
lego run --accept-tos --domains 35.208.69.28 --http --http.webroot /var/www/acme \
    --profile shortlived --key-type EC256 --path /etc/lego --deploy-hook "systemctl reload nginx"

# [VM] Basic Auth: random password in a root-only file, SHA-512-crypt hash for Nginx
(umask 077; /opt/miniforge3/envs/cs348_stage3/bin/python -c "import secrets; print(secrets.token_urlsafe(15))" \
    > /etc/novel-tracker/basic_auth_password)
printf 'cs348:%s\n' "$(openssl passwd -6 -stdin < /etc/novel-tracker/basic_auth_password)" > /etc/nginx/novel-tracker.htpasswd
chown root:www-data /etc/nginx/novel-tracker.htpasswd; chmod 640 /etc/nginx/novel-tracker.htpasswd

# [VM] HTTPS server (deploy/nginx/novel-tracker-https.conf)
install -m 644 novel-tracker-https.conf /etc/nginx/sites-available/
ln -s /etc/nginx/sites-available/novel-tracker-https.conf /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

The certificate has **no subject**. The IP is in the SAN as `IP Address:35.208.69.28`,
issuer `Let's Encrypt YE1`, and it is valid for 160 hours.

### 3.7 Firewall and SSH

```bash
# [Mac] 443 for this VM only (unique tag); RDP rule disabled, not deleted
gcloud compute firewall-rules create allow-https-novel-tracker --network default \
    --direction INGRESS --action ALLOW --rules tcp:443 --source-ranges 0.0.0.0/0 \
    --target-tags novel-tracker-https
gcloud compute instances add-tags cs348-novel-tracker --zone us-central1-a --tags novel-tracker-https
gcloud compute firewall-rules update default-allow-rdp --disabled

# [VM] SSH hardening, validated before reload, with a second SSH session kept open
install -m 644 10-cs348-hardening.conf /etc/ssh/sshd_config.d/
sshd -t && systemctl reload ssh
```

After the reload: a new login from the Mac worked, `sudo` worked, and
`root@…` was refused with `Permission denied (publickey)`. The server
offers only the `publickey` method.

### 3.8 Automatic certificate renewal and daily backups

```bash
# [VM] deploy/systemd/lego-renew.{service,timer} and novel-tracker-backup.{service,timer}
install -m 644 lego-renew.service lego-renew.timer novel-tracker-backup.service novel-tracker-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now lego-renew.timer novel-tracker-backup.timer
```

- **Renewal:** `lego-renew.timer` runs every 6 hours. lego renews only when
  due: Let's Encrypt's renewal info (ARI), or about half the lifetime for
  short-lived certificates. After a renewal, the deploy hook runs
  `systemctl reload nginx`. Verified: a normal run printed *"Skip renewal …
  can be performed in 3d7h"*. One forced renewal produced a new serial,
  Nginx reloaded, and the new serial was served externally.
- **Backups:** `novel-tracker-backup.timer` runs daily at about 08:30 UTC
  as `noveltracker`, using `scripts/backup_db.py`. It uses SQLite's online
  backup API, runs `integrity_check` on each copy, and keeps 14 copies in
  `/var/lib/novel-tracker/backups/`. The first backup's row hash equals the
  live database's.

---

## 4. Verification results (December 11, 2026, UTC)

Results below are from tests run from the Mac against
`https://35.208.69.28`, with TLS verified by the macOS trust store, unless
noted.

| Check | Result |
|---|---|
| 72 unit tests on the server (service user, conda Python, SQLite 3.55.0) | `Ran 72 tests … OK` (see `docs/test_results.txt`) |
| Certificate | Trusted (verify result 0), HTTP/2, SAN `IP Address:35.208.69.28` |
| No password / wrong password / right password | 401 / 401 / 200 |
| `http://35.208.69.28/report` | `301` to `https://…/report`, no `WWW-Authenticate` |
| Create / update / delete through the forms with CSRF tokens | 302 each; changes visible |
| POST without token / another session's token / cross-site Referer | 400 / 400 / 400 (nothing changed) |
| Invalid data (current 99 > total 10) | 400 "Invalid data …" |
| Report: all filters / blank filters / invalid / `1 OR 1=1` | 200 / 200 (no filter) / 400 / 400 |
| SQL-injection-like title `Robert'); DROP TABLE novels;--` | Stored and shown as plain text |
| Query plans on the deployed database (`explain_report_queries.py`) | Identical to `docs/eqp_after.txt` (diffed; saved as `docs/deployment/eqp_server.txt`): `SEARCH … USING INDEX` for all 7 filtered combinations |
| Write lock held on the server (`BEGIN IMMEDIATE`, 15 s) | Report read **200 in 0.13 s** (WAL); edit **503 after 5.15 s** (busy timeout); nothing saved |
| Persistence across `systemctl restart` | Marker novel still present |
| **VM reboot** | All units started by themselves; marker still present; Gunicorn running the conda Python |
| Final data | Marker deleted; server row hash = local row hash (`5b15c58e…52a6`), 15 novels, `integrity_check` ok, 0 FK violations, WAL |

---

## 5. Day-to-day commands

```bash
# [Mac] log in (always name the user)
gcloud compute ssh <vm-user>@cs348-novel-tracker --zone us-central1-a

# [VM] status and logs
systemctl status novel-tracker nginx
systemctl list-timers lego-renew.timer novel-tracker-backup.timer
journalctl -u novel-tracker -n 50          # Gunicorn access/error log
journalctl -u lego-renew -n 20             # renewal decisions
sudo openssl x509 -in /etc/lego/certificates/35.208.69.28.crt -noout -enddate

# [VM] Basic Auth password (to give to the TA privately)
sudo cat /etc/novel-tracker/basic_auth_password

# [VM] query plans / integrity on the live database (read-only, as the service user)
sudo -u noveltracker /opt/miniforge3/envs/cs348_stage3/bin/python \
    /opt/novel-tracker/explain_report_queries.py /var/lib/novel-tracker/novels.db
```

Never open the live database with tools that might use an older SQLite (for
example the system `sqlite3` command line, which is not installed). Use the
conda Python, as the `noveltracker` user, so no file ends up owned by root.

### Updating the code

```bash
# [Mac] after committing
git bundle create novel-tracker.bundle main
gcloud compute scp novel-tracker.bundle <vm-user>@cs348-novel-tracker:/tmp/ --zone us-central1-a
# [VM]
git -C /opt/novel-tracker fetch /tmp/novel-tracker.bundle main
git -C /opt/novel-tracker reset --hard FETCH_HEAD
chown -R root:root /opt/novel-tracker
find /opt/novel-tracker -type d -exec chmod 755 {} +; find /opt/novel-tracker -type f -exec chmod 644 {} +
systemctl restart novel-tracker
```

### Restoring a backup

```bash
# [VM]
systemctl stop novel-tracker
sudo -u noveltracker /opt/miniforge3/envs/cs348_stage3/bin/python -c "
import sqlite3
src = sqlite3.connect('file:/var/lib/novel-tracker/backups/<backup file>.db?mode=ro', uri=True)
dst = sqlite3.connect('/var/lib/novel-tracker/novels.db'); src.backup(dst); dst.close()"
systemctl start novel-tracker
```

---

## 6. Cost

- **Billable resources:** the e2-small VM with its 20 GB disk, and the static
  external IP. These are paid from the $300 free-trial credit. A static IP
  is also billed while the VM is stopped, so release it at cleanup.
- **Free:** firewall rules, Let's Encrypt certificates, the software installed.
- No new billable resources were created during deployment: no second VM, no
  load balancer, no domain, no extra disk.

---

## 7. Cleanup after grading

Keep everything running until **December 23, 2026, 11:59 PM Eastern
(December 24, 04:59 UTC)**. After that:

```bash
# [Mac] 1. (optional) keep a final copy of the database
gcloud compute ssh <vm-user>@cs348-novel-tracker --zone us-central1-a --command \
  'sudo systemctl start novel-tracker-backup.service && sudo ls -t /var/lib/novel-tracker/backups | head -1'
gcloud compute ssh <vm-user>@cs348-novel-tracker --zone us-central1-a --command \
  'sudo cp /var/lib/novel-tracker/backups/<newest file> /tmp/final.db && sudo chmod 644 /tmp/final.db'
gcloud compute scp <vm-user>@cs348-novel-tracker:/tmp/final.db ./final_server_copy.db --zone us-central1-a

# [Mac] 2. delete the VM. Its boot disk is deleted with it (autoDelete: true was verified).
gcloud compute instances describe cs348-novel-tracker --zone us-central1-a --format="value(disks[].autoDelete)"   # expect True
gcloud compute instances delete cs348-novel-tracker --zone us-central1-a

# [Mac] 3. release the static IP (billed even when unused)
gcloud compute addresses delete cs348-novel-tracker-ip --region us-central1

# [Mac] 4. remove the project-specific firewall rule (the default rules can stay)
gcloud compute firewall-rules delete allow-https-novel-tracker

# [Mac] 5. confirm nothing is left
gcloud compute instances list
gcloud compute disks list
gcloud compute addresses list
gcloud compute firewall-rules list
```

Optional:

- Re-enable RDP only if a Windows VM is ever needed:
  `gcloud compute firewall-rules update default-allow-rdp --no-disabled`.
- Remove the Mac's gcloud SSH key from project metadata in Console →
  Compute Engine → Metadata → SSH keys, and delete
  `~/.ssh/google_compute_engine*` on the Mac.
- Check **Billing → Reports** a day later to confirm charges stopped.
- Shut down the whole project (Console → IAM & Admin → Settings → Shut down)
  if nothing else uses it. This removes everything in it.

Nothing is deleted automatically. All cleanup steps above are manual.

---

## 8. Known limitations of the deployment

- **Short-lived certificate.** Each certificate lasts 160 hours, so HTTPS
  depends on the renewal timer. Renewal starts about 3 days before expiry,
  and every attempt is in `journalctl -u lego-renew`. If renewal keeps
  failing, browsers will show a certificate error after expiry. Check the
  expiry date (Section 5) during the grading period.
- **One shared Basic Auth account.** There are no per-user accounts and no
  logout (browsers cache Basic Auth until they are closed). It is an access
  gate for grading, not an account system.
- **Single VM, single disk.** No redundancy. Daily backups are on the same
  disk, so they protect against mistakes, not against losing the VM.
- **SSH port open to the internet**, because Google's browser SSH needs it.
  Mitigated by key-only login, no root login, and `MaxAuthTries 3`.
- **Stale-form lost update** (README Section 10) applies on the server too.
