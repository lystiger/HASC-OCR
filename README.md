# HASC Production Records (Hồ sơ sản xuất HASC)

Production records digitization system for HASC VN. Operators upload production sheet photos, an asynchronous worker processes them via OCR, and office members review and confirm the extracted data in Excel format.

## Setup

Requires Python 3.12+ (or active virtual environment).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Creating the First Admin Account

Use the CLI script `scripts/create_user.py` to create the initial admin user:

```bash
python3 scripts/create_user.py --username admin --role admin
```

- When `--password` is omitted, a random temporary password is generated and displayed. The admin must change this password upon first login.
- To set a specific permanent password directly:

```bash
python3 scripts/create_user.py --username admin --role admin --password "your-secure-password" --no-temporary
```

Optional arguments:
- `--db <path>`: Path to SQLite database file (defaults to `HASC_DB_PATH` or `./hasc.db`).
- Roles available: `operator`, `employee`, `boss`, `admin`.

## Running the Website Locally

The website is a FastAPI application rendered with server-side templates and htmx.

1. Set the database path and optional photo directory:

```bash
export HASC_DB_PATH="hasc.db"
# Optional photo folder setting (defaults to photos/ beside the database, or ~/.local/share/hasc/photos):
export HASC_PHOTOS_DIR="$HOME/.local/share/hasc/photos"
```

The photo folder setting `HASC_PHOTOS_DIR` specifies where uploaded photos are saved. When unset, photos default to a `photos/` folder alongside `HASC_DB_PATH`, or `~/.local/share/hasc/photos`.

2. Start the web server with Uvicorn:

```bash
uvicorn hasc.web:create_app --factory --host 127.0.0.1 --port 8000
```

3. Open your browser:
- Login: [http://localhost:8000/login](http://localhost:8000/login)
- Operator upload screen: [http://localhost:8000/operator](http://localhost:8000/operator)
- Office review screen: [http://localhost:8000/office](http://localhost:8000/office)

## Running the Worker Locally

The worker runs as a separate background process, reading photos from the queue and querying the cloud reader.

### Worker Environment File (Kept Outside the Repository)

To keep API keys and proprietary names outside git, configure worker settings in an env file stored outside the repository (for example at `~/.config/hasc/worker.env`), setting `HASC_READER_MODEL=google/gemini-3.8-flash` and optionally `HASC_READER_FALLBACK=qwen/qwen3.8-27b`:

```ini
OPENROUTER_API_KEY=your_openrouter_api_key_here
HASC_READER_MODEL=google/gemini-3.8-flash
HASC_KNOWN_NAMES=/absolute/path/outside/repo/known_names.json
# Optional fallback model:
# HASC_READER_FALLBACK=qwen/qwen3.8-27b
```

### Starting the Worker

Set `HASC_WORKER_ENV` pointing to your external env file, then start the worker:

```bash
export HASC_WORKER_ENV="$HOME/.config/hasc/worker.env"
# Optional if database or photo directory are not in default locations:
# export HASC_DB_PATH="hasc.db"
# export HASC_PHOTOS_DIR="$HOME/.local/share/hasc/photos"

python3 -m hasc.worker
```

To run the worker once (process all currently queued jobs until empty, then exit):

```bash
python3 -m hasc.worker --once
```

## Zalo Receiver (staging)

`python -m hasc.zalo` runs the Zalo bot. Workers send sheet photos to the bot in a private chat. The receiver long-polls the Zalo Bot API and keeps photos from allowed senders in the Zalo inbox. Its only chat message is the daily summary (see below). Inbox photos become sheets through the worker's gate (see **Zalo Gate** below). The AI page (`/ai`, section **Zalo Bot**) shows the receiver's health, the inbox and the usage counts. Pilot counts exclude staging senders.

Group chats are not the intake path. Zalo passes a group message to a bot only when it mentions the bot or replies to it. In a test on 2026-11-11, plain photos posted in a group never reached the bot, and a private photo did.

Bot settings go in an env file outside the repository, for example `~/.config/hasc-ocr/zalo.env`. Edit the file yourself. Never pass the token on the command line or paste it into a chat:

```ini
ZALO_BOT_TOKEN=your_bot_token_here
# Sender IDs, comma-separated. Staging is for test photos and stays out of pilot totals.
ZALO_STAGING_SENDER_IDS=sender_id_of_the_tester
# ZALO_PILOT_SENDER_IDS=worker_id_1,worker_id_2
# Group that gets the daily summary at 9:00 (optional; without it the bot sends nothing).
# ZALO_SUMMARY_CHAT_ID=office_group_id
# Private chat that gets the system health alerts (optional; without it no alert is sent).
# ZALO_ALERT_CHAT_ID=admin_chat_id
# Who gets the bot's replies: 0 (nobody; the default when unset), staging (staging senders only), 1 (every approved sender).
# HASC_BOT_REPLIES=staging
```

```bash
chmod 600 ~/.config/hasc-ocr/zalo.env
export HASC_ZALO_ENV="$HOME/.config/hasc-ocr/zalo.env"
python3 -m hasc.zalo          # keeps receiving; Ctrl+C stops
python3 -m hasc.zalo --once   # one poll, then exit
```

To find a worker's sender ID, start the receiver with `--show-ids` and have the worker send the bot one photo. The log prints `Ignored: message.image.received in PRIVATE chat from sender <ID>, not allowed`. Add that ID to the file and restart without `--show-ids`. Without the flag, the log shows only the last 5 characters of each ID.

**Daily summary (P151).** With `ZALO_SUMMARY_CHAT_ID=<group id>` in the file, the receiver posts yesterday's numbers to that group at 9:00 Vietnam time: kg and rolls per shift and machine, sheets not received, and sheets not confirmed. Each day is sent at most once. A failed send is retried every 10 minutes, up to 3 tries. A timeout or an HTTP 5xx answer is never retried, because the message may already have arrived. The AI page shows the latest summary or its error. Without the setting the bot sends nothing. To find a group's ID, mention the bot in the group while the receiver runs with `--show-ids`.

**Bot replies (`HASC_BOT_REPLIES`).** The bot answers a worker's private chat: "Đã nhận ảnh ✓" (or "Đã nhận N ảnh ✓") once the chat has sent no new photo for 30 seconds, "Ảnh này đã nhận trước đó ✓" for a photo sent twice, "Không tải được ảnh, vui lòng gửi lại." when a photo cannot be downloaded, "Ảnh này không phải báo cáo máy thổi." after the gate has looked at a photo that is not a blower report (up to `HASC_GATE_MINUTES` later), and a welcome to a stranger who writes first. A reply holds no name, number or sheet value other than the greeting's own display name. Replies are queued in the `notifications` table (keys `reply:*`) and sent only by the `hasc-zalo` receiver, never twice and never later than 2 hours after they were queued; a reply may be lost, and a lost receipt just makes the worker resend. Group chats get no reply. The setting is read when `hasc-zalo` starts: `0` (also when unset) sends no reply except the join confirm "Đã kích hoạt ✓ …", `staging` replies only to senders in `ZALO_STAGING_SENDER_IDS`, `1` replies to every approved sender. **Rollout:** set `staging`, restart `hasc-zalo`, test with the staging sender, then set `1` and restart. **Way back:** set `0` and restart; queued replies end as `skipped`. A welcome that was skipped uses up its key, so that sender gets no welcome later. Run only one receiver: do not start `python -m hasc.zalo` by hand while the service runs. The Windows installer writes `HASC_BOT_REPLIES=staging` into a new `zalo.env` (`-BotReplies 0|staging|1` changes it); on a PC that already has the file, add the line by hand (`runas /user:hasc "notepad C:\HASC\config\zalo.env"`) and restart `hasc-zalo`.

**Health alerts (watchdog).** `python -m hasc.watchdog run` checks the services, the website, disk space, the gate, the bot, the backup, the AI budget and the reads. With `ZALO_ALERT_CHAT_ID=<private chat id>` in the file it sends that chat a message when a check breaks (`❌`), when it is fine again (`✅`), a reminder every 6 hours while it stays broken (not 22:00-06:00), and one status each morning from 07:30 (`HASC ổn ✓`). No morning message by 07:45 means the PC, the internet or the watchdog is down: open the **AI** page (card **Giám sát hệ thống**, admins only) or check that the PC is on. Messages hold no customer or sheet data. Zalo lets a bot write to a private chat only after that person has written to it; a test on 2026-12-07 showed this still working 4 days later (longer is untested). On the Windows PC the installer registers the task **HASC watchdog** (every 15 minutes, as `hasc`; log `C:\HASC\logs\watchdog.log`). Way back: remove the ID, or delete the task.

Run only one receiver per bot. The receiver stops without changing anything if the bot has a webhook set, because `getUpdates` does not work while one is set.

## Zalo Gate and Plans

The worker turns the receiver's photos into sheets. Set these in the worker env file (`HASC_WORKER_ENV`):

```ini
# Minutes between gate batches. Unset or 0: no gating, the inbox only collects photos.
HASC_GATE_MINUTES=120
# Folder of production plan PDFs (KHSX). The worker reads them to give each row its machine, and also back-fills the KHSX .xlsx workbooks in it (see KHSX below).
HASC_PLAN_DIR=/absolute/path/to/production plan
```

- **Gate.** One cheap model call per photo reads the layout, the handwritten date and shift, and the first rows (a fingerprint). The code decides: the year comes from the send time, a date that disagrees with the send time makes the sheet unsure (see below), and a second front with the same date, shift and fingerprint is a resend of the same paper. A back pairs with the same sender's front sent in the 30 minutes before it. At most 100 gate calls per Vietnam day; the rest wait for the next day. One extra batch runs at 08:30 so the 9:00 summary sees the 7:00 shift change. A restart gates at once.
- **Unsure photos.** A photo the checks cannot place (bad or disagreeing date or shift, a header that could not be read, a back with no front) is still filed as a new paper on the date and shift guessed from its send time, read as usual, and marked `cần kiểm tra ngày/ca` with its reason in the sheet list and on the review screen. The summary counts them. Employees and admins correct one with `Sửa ngày / ca / tờ` on the review screen, which clears the mark. A photo whose file is missing or cannot be opened is `rejected` on the AI page and makes no sheet.
- **Machines.** A Zalo sheet has no machine of its own. After the full read each row gets its machine: the `Máy` cell if written, else the plan's machine (shown flagged with the note `theo kế hoạch` and the plan file), else blank and flagged. Rows without a machine count under `chưa rõ máy` in the daily report and the 9:00 summary.
- **Way back.** Set `HASC_GATE_MINUTES=0` and restart the worker. Sheets already filed stay.

## KHSX (Kế hoạch)

Office members (employee, boss, admin) import the production plan workbook (`KHSX  20.07.xlsx`, the one Excel file that keeps the whole year) on **Kế hoạch** (`/office/plans`, "Công việc" in the side menu).

- **Upload.** Choose an `.xlsx` of at most 20 MB (the name ends `.xlsx` in any case and the bytes start `PK`). The website keeps the bytes in the database and the worker imports it within a few seconds, one plan per loop, before it reads photos. The same bytes are never imported twice ("Tệp này đã nhập trước đó"). A `.pdf` is not accepted.
- **What is read.** The newest `KHSX MM.YY` sheet (by year, then month; the name may differ in case and spaces) and the sheet `khsx song sao` when there is one. Older month sheets, the archive and every other sheet are not read. Columns are found by their header text (the first row in 1 to 30 holding `Máy` or `STT` and a `Dày` header), not by letter; every row below it with a machine (`T1`, `M2` ...) in the first column is a line, other filled rows are counted as skipped. Each line is stored with its sheet and row. Every cell is read twice with `openpyxl`: its formula and the value Excel saved beside it. Nothing is calculated here, so a file not saved by Excel (a formula with no saved value) gives "tệp chưa được Excel tính lại" on the lines it touches. No month sheet, no header row or a missing column fails the import with that reason on the page.
- **Plan time.** The time the workbook was saved (`docProps/core.xml`, shown as "giờ lưu trong tệp"); the file name and the `Ngày Cập Nhật` cell (`=TODAY()`) say nothing. A file without a readable saved time uses the time it was received.
- **Back-fill from `HASC_PLAN_DIR`.** If the worker env file sets `HASC_PLAN_DIR` (the folder machine lookup already reads), the worker also imports the `*.xlsx` in it (never an Excel lock file `~$...`): at start and then once an hour, a file is taken when its size, modified time and file identity are the same as at the previous scan and did not change while it was read; a file that disappears from the folder is forgotten, so a new file under the same name is taken again. PDFs in the folder are still read for machine lookup but are not imported. The folder is only read, never written. Without `HASC_PLAN_DIR` the worker logs `Plan folder not set or not found` once per start and skips this.
- **Check.** Each line's `KL/cuộn` is compared with the spreadsheet's formula family (`(Dày − 1 or Dày) × Rộng × 0.92 / 0.925 / 0.93 × mét/cuộn`, within 3%, and the metres per roll against Tổng mét / Số cuộn).
- **What "cần xem lại" means.** The line is stored but its weight did not pass the check, or a number could not be read. The page shows the reason, the formula value, the sheet and row, and the `KL/cuộn` formula text from the file ("công thức trong tệp") or "gõ tay" when somebody typed the weight. An office member can `Giữ số in` (only when the printed numbers were read cleanly) or type the correct `KL/cuộn`. A line left open has no target weight for the later NG check. Nothing is lost or blocked: it is a list to clear.
- **Gỡ / Khôi phục.** `Gỡ` withdraws an import (its lines stay visible, greyed, and are not used); an admin can `Khôi phục` it. `Thử lại` re-imports a failed one (the page shows a short Vietnamese message; the raw error is in the database). The lines of a withdrawn import cannot be kept or corrected until it is restored.
- **Machine lookup is unchanged.** `hasc/plans.py` still reads only the PDFs in the folder; imports never feed it.
- **Check a real file.** `python -m hasc.plan_import --report FILE.xlsx ...` prints per file the sheets read, the lines and skipped rows per sheet, the count per check rule, the plan time and source, the seconds taken and the worksheet rows of lines that could not be read. It prints no customer, product, code or folder path (only the file's base name).

## Daily Report (Báo cáo sản xuất ngày)

The daily report aggregates production sheets across Ca 1 and Ca 2 for a given date into an Excel spreadsheet (form `HASC281224`).

- **Endpoint**: `GET /api/days/{production_date}/report` (date format `YYYY-MM-DD`, e.g. `/api/days/2026-11-04/report`).
- **File Name**: Downloaded as `HASC_BaoCaoNgay_{YYYY-MM-DD}.xlsx` (e.g. `HASC_BaoCaoNgay_2026-11-04.xlsx`).
- **Office Date Picker**: On the office review screen (`/office`), a date input labeled "Báo cáo ngày:" defaults to yesterday's date. Selecting a date updates the download link to fetch that day's report.
- **Who Can View**: Restricted to `employee`, `boss`, and `admin` roles. The `operator` role is forbidden (HTTP 403). Unauthenticated requests return HTTP 401.
- **Ghi chú `Chưa xác nhận`**: The report summarizes production lines by machine, customer, film type, and product code. If any sheet contributing to a summarized line has not yet been reviewed and confirmed by the office (`status != "reviewed"`), that line's Ghi chú column is marked `Chưa xác nhận`. When all contributing sheets are reviewed, the note remains blank. Waste, pending goods, and signature columns are left blank for manual office entry.

### Clean daily report and the book (v2.1.2)

The working report above stays as it is. Two more downloads count only sheets with status `reviewed` (decision 010):

- **Clean daily**: `GET /api/days/{date}/report?clean=1`, file `HASC_BaoCaoNgay_{date}-ban-in.xlsx`. No `Chưa xác nhận` note; a line shows `N cuộn lệch cân` for the rolls whose newest weight check is `over_limit`.
- **Book**: `GET /api/book?period=week&date=YYYY-MM-DD` (Monday to Sunday of that date's week, file `bao-cao-tuan-{Monday}-ban-in.xlsx`) or `GET /api/book?period=month&month=YYYY-MM` (`bao-cao-thang-{YYYY-MM}-ban-in.xlsx`). One worksheet `dd-mm` per day that has a reviewed sheet, each fitted to one A4 page. When the period still has sheets that are not reviewed, each worksheet carries the line `N biểu mẫu chưa xác nhận trên hệ thống, hãy xác nhận trước khi in`. A period with no reviewed day returns 404 (`no_confirmed_days`); a bad date, month or period returns 422.
- **Office screen**: the one "In báo cáo" form on `/office` (Ngày, Tuần or Tháng; Biểu mẫu `Đã kiểm tra` or `Tất cả`; then Tải bản in) is a plain GET to `/office/book` (`scope=checked|all`). `Đã kiểm tra` with confirmed days and nothing waiting goes straight to the download; otherwise it shows the count (an empty period shows `0 biểu mẫu chưa xác nhận` and the message) and a link to Hồ sơ (`/office?status=unconfirmed&from=…&to=…`) and still offers the download. `Tất cả` downloads at once: Ngày is the working daily (`HASC_BaoCaoNgay_<date>-tat-ca.xlsx`), Tuần and Tháng are a book with a worksheet for each day that has any sheet, unconfirmed lines marked `Chưa xác nhận`, no warning line (`bao-cao-tuan-<monday>-tat-ca.xlsx`, `bao-cao-thang-<yyyy-mm>-tat-ca.xlsx`). Tháng reads mm / yyyy: a Tháng select (01 to 12) and a Năm select, so every month with a sheet can be reached.
- Same roles as the working report. Print proof: `python scripts/book_print_proof.py evidence/v2.1.2`.

### Small fixes from the live site (v2.1.3)

- **Every report download has a `scope`**: `GET /api/days/{date}/report?scope=all` and `GET /api/book?...&scope=all` give the report of every sheet (`-tat-ca` in the file name); `scope=checked` gives the confirmed-only file (`-ban-in`, daily and book; a given `scope` is always validated, even with `clean=1`, and wins over `clean`); without `scope` the old behaviour is unchanged (`/api/days/{date}/report` is the working daily, `?clean=1` the confirmed-only one). Checked books are named `bao-cao-tuan-<monday>-ban-in.xlsx` and `bao-cao-thang-<yyyy-mm>-ban-in.xlsx`.
- **Máy Chia is not weight-checked.** A row whose machine reads Máy Chia (any case, accents or spaces) gets status `no_rule`, reason `machine_not_checked`, and shows `—`. On a Zalo sheet a written machine name that is not T1, T6 ... replaces the machine carried down and is carried as written, flagged for checking.
- **A plan applies to rows that had none.** With no plan received before a roll's photo time, the check uses the oldest plan received after it and says `KH nhận sau ngày làm`. A row that already uses a plan keeps it. The first worker start of v2.1.3 queues every `no_plan` sheet once (`app_settings` key `weight_requeue_no_plan_v2_1_3`).
- **Hồ sơ list**: a `Cân` column (`N lệch`, `OK`, `Đang tính…`, `—`) replaces the uploader column, and a Zalo sheet lists the machines of its rows next to a `Zalo` tag.
- **AI call page** (`/ai/calls/{id}`): plain lines on top, the technical ones behind `Chi tiết kỹ thuật`, Vietnamese number formats (`6,5 s`, `≈ 0,00484 USD`).

## Running Checks

Run the automated checks (runs the import-boundary check and full unittest suite with no network or secrets):

```bash
./scripts/check
```

## Setting Up a Linux Server (the Dell spare)

Production runs on the Windows office PC (see [Setting Up the Windows Production PC](#setting-up-the-windows-production-pc)). The Dell is the cold spare: restore the latest backup onto it if the PC fails, and use it to test restores. These steps set it up. Steps run as the user that will own the service; `~` is that user's home.

### 1. Install the code

Needs `git`, Python 3.12+ (developed on 3.14) and `sqlite3` (only for moving existing data). The repository is private, so the machine needs GitHub access (an SSH key or `gh auth login`).

```bash
git clone https://github.com/lystiger/HASC-OCR.git ~/HASC-OCR
cd ~/HASC-OCR
git checkout v1.0.1
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
./scripts/check
```

### 2. Files kept outside the repository

| Path | Holds |
|---|---|
| `~/.local/share/hasc-ocr/hasc.db` | The database. Tables are created and migrated when the website or worker starts. |
| `~/.local/share/hasc-ocr/photos/` | Uploaded photos (the default: `photos/` beside the database). |
| `~/.config/hasc-ocr/worker.env` | Worker settings, including the OpenRouter API key. |
| `~/.config/hasc-ocr/known_names.json` | Customer and product names the reader may use (`HASC_KNOWN_NAMES`). |

```bash
mkdir -p ~/.local/share/hasc-ocr/photos ~/.config/hasc-ocr
```

`~/.config/hasc-ocr/worker.env` (paths must be absolute):

```ini
OPENROUTER_API_KEY=your_openrouter_api_key_here
HASC_READER_MODEL=google/gemini-3.8-flash
HASC_READER_FALLBACK=qwen/qwen3.8-27b
HASC_KNOWN_NAMES=/home/USER/.config/hasc-ocr/known_names.json
```

```bash
chmod 600 ~/.config/hasc-ocr/worker.env
```

Copy the API key and `known_names.json` by hand (USB stick or `scp`). Never commit them. `GEMINI_API_KEY` is not used by the code.

### 3. Data: start fresh, or bring the existing data

**Fresh:** create the first admin (see [Creating the First Admin Account](#creating-the-first-admin-account)):

```bash
HASC_DB_PATH=~/.local/share/hasc-ocr/hasc.db .venv/bin/python scripts/create_user.py --username admin --role admin
```

**Move from another machine:**

1. On the old machine, stop the website and the worker so nothing writes while you copy.
2. Take a consistent copy of the database (this also folds in the `hasc.db-wal` file):

   ```bash
   sqlite3 ~/.local/share/hasc-ocr-dev/hasc.db ".backup /tmp/hasc.db"
   ```

3. Copy `/tmp/hasc.db` to `~/.local/share/hasc-ocr/hasc.db` on the new machine, and the old `photos/` folder's files into `~/.local/share/hasc-ocr/photos/`.
4. The database stores absolute photo paths. If the photo folder path differs, rewrite them (replace both paths with the real ones, each ending in `/`):

   ```bash
   sqlite3 ~/.local/share/hasc-ocr/hasc.db "
     UPDATE photos SET
       path = replace(path, '/home/OLD/.local/share/hasc-ocr-dev/photos/', '/home/NEW/.local/share/hasc-ocr/photos/'),
       small_copy_path = replace(small_copy_path, '/home/OLD/.local/share/hasc-ocr-dev/photos/', '/home/NEW/.local/share/hasc-ocr/photos/');
     SELECT path FROM photos LIMIT 3;"
   ```

### 4. Run the website and the worker as services

`~/.config/systemd/user/hasc-web.service`:

```ini
[Unit]
Description=HASC website
After=network-online.target

[Service]
WorkingDirectory=%h/HASC-OCR
Environment=HASC_DB_PATH=%h/.local/share/hasc-ocr/hasc.db
ExecStart=%h/HASC-OCR/.venv/bin/uvicorn hasc.web:create_app --factory --host 0.0.0.0 --port 8080
Restart=on-failure

[Install]
WantedBy=default.target
```

`~/.config/systemd/user/hasc-worker.service`:

```ini
[Unit]
Description=HASC photo reader worker
After=network-online.target

[Service]
WorkingDirectory=%h/HASC-OCR
Environment=HASC_DB_PATH=%h/.local/share/hasc-ocr/hasc.db
Environment=HASC_WORKER_ENV=%h/.config/hasc-ocr/worker.env
ExecStart=%h/HASC-OCR/.venv/bin/python -u -m hasc.worker
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now hasc-web hasc-worker
# Keep the services running when nobody is logged in, and start them at boot:
sudo loginctl enable-linger "$USER"
```

### 5. Network

- Give the machine a fixed address on the office network (a DHCP reservation in the router).
- Open port 8080 to the local network only. With `ufw`:

  ```bash
  sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp
  ```

- Phones open `http://<machine-ip>:8080/login`.
- The site is plain HTTP: passwords and photos cross the office network unencrypted. Keep it on the local network and never forward port 8080 from the router to the internet.

### 6. Check it works

```bash
systemctl --user status hasc-web hasc-worker
journalctl --user -u hasc-worker -f
```

Log in from a phone, upload one test photo, and watch the worker read it. Then stop the website and worker on the old machine, so no phone keeps using it.

### Updating

```bash
cd ~/HASC-OCR
git fetch --tags
git checkout <new-tag>
.venv/bin/pip install -r requirements.txt
./scripts/check
systemctl --user restart hasc-web hasc-worker
```

## Setting Up the Windows Production PC

The office PC (Intel i3-8100, 8 GB RAM, Windows) hosts the website and the worker for the factory. Office staff also use this PC, so HASC runs as its own Windows account, `hasc`, and its data is encrypted to that account with EFS: staff logged in as themselves cannot open the database or photos. Run the commands below in **PowerShell as Administrator** unless a step says otherwise.

### Quick install: the bundle (recommended)

Each release has a zip, `hasc-<version>-win64.zip`, on the GitHub **Releases** page. It holds the code, a portable Python with every library installed, `nssm.exe`, and the tools `install.cmd`, `update.cmd`, `fix.cmd`, `downgrade.cmd`, `delete.cmd` and `autopilot.cmd`. The PC needs no git, no Python installer and no `pip`. Before a bundle is published, CI runs its tools without the windows (with parameters instead) on a clean Windows machine: install, update from the local zip, delete keeping the data, reinstall from that data, install a chosen release from GitHub, repair it after its services were removed, go back to the release before it, and delete erasing it. CI also runs `autopilot.ps1` twice and checks its result, once more on another clean machine with the GitHub OpenSSH instead of Windows Update, and asks GitHub for the latest release with no token. CI does not test a real SSH login or the windows themselves.

Each tool is a double-click: Windows asks to allow it to make changes (choose **Yes**), and small windows ask the questions.

**Install**

1. Copy the zip and `known_names.json` to the PC (and, to bring existing data, the `hasc.db` backup with its `photos` folder next to it).
2. Unzip it anywhere except `C:\HASC` (for example `Downloads\hasc-bundle`) and double-click `install.cmd`.
3. Answer the windows: a password for the `hasc` Windows account (at least 8 characters; keep it, updates ask for it), `known_names.json`, the OpenRouter key, existing data or a fresh start, and the office network. A fresh start shows the admin's first password once: write it down.
4. On Windows Pro a black window opens as `hasc` to back up the encryption key: type a password for the key file there. Then copy the selected `hasc-efs-key.pfx` to a USB stick before pressing OK.
5. The website opens when it is done. The last window lists the phone addresses, where each device gets the certificate (see HTTPS below), and what to do by hand: BIOS power-on after power loss, a fixed address in the router, Windows Update paused.

**Zalo bot (optional):** install and update ask "Set up the Zalo bot now?" until it is set up. Yes asks for the bot token, the sender IDs allowed to send photos, the group ID for the 9:00 summary (empty sends nothing), and the private chat ID for health alerts (`ZALO_ALERT_CHAT_ID`, empty sends none). They are saved as `C:\HASC\config\zalo.env`, encrypted to `hasc` like the worker settings, and the installer adds the `hasc-zalo` service (log: `C:\HASC\logs\zalo.log`). A wrong token or no internet does not fail the install: the bot keeps retrying, and the AI page shows the error. To change a setting later, delete `C:\HASC\config\zalo.env` (as an administrator) and run **HASC update**, which asks again. A new file also gets `HASC_BOT_REPLIES=staging` (see **Bot replies**). To add only `ZALO_ALERT_CHAT_ID` or `HASC_BOT_REPLIES` to an existing file, edit it as `hasc` (`runas /user:hasc "notepad C:\HASC\config\zalo.env"`); the watchdog reads it at its next run.

The installer adds **HASC website** and **HASC update** to the desktop, and those plus **HASC fix**, **HASC downgrade** and **HASC delete** to the Start menu.

**HTTPS: trusting the website once on each device**

The website runs on HTTPS at `https://<PC-IP>/login`. The installer makes its own certificate authority, `HASC local CA`, and trusts it on the office PC itself. Every other device trusts it once; until then the browser shows a security warning. Plain `http://<PC-IP>:8080/...` addresses keep working: they send the browser on to HTTPS.

- **Windows PC or laptop:** open `http://<PC-IP>:8080/ca.crt`, open the downloaded `hasc-ca.crt`, choose **Install Certificate**, **Local Machine**, **Place all certificates in the following store**, **Trusted Root Certification Authorities**, then **Finish**. Restart the browser.
- **Android:** open `http://<PC-IP>:8080/ca.crt` in Chrome. Then **Settings**, **Security** (or **Security & privacy**), **More security settings**, **Encryption & credentials**, **Install a certificate**, **CA certificate**, **Install anyway**, and pick `hasc-ca.crt`. The menu names differ a little between phone makers.
- **iPhone:** open `http://<PC-IP>:8080/ca.crt` in Safari and allow the download. Then **Settings**, **Profile Downloaded**, **Install**. Then **Settings**, **General**, **About**, **Certificate Trust Settings**, and turn on **HASC local CA**.

The certificate names the PC's addresses at the time of the install or update, so give the PC a fixed address in every router it serves (the office and the factory Wi-Fi). If an address changes, run the update again (or `install.cmd`): it makes a new certificate for the new address, and phones keep trusting it, since the authority stays the same. Delete removes the authority from the PC; a reinstall makes a new one, which each device trusts again. The PC's certificate lasts about two years and is renewed by any update or install in its last year, so update at least once a year.

**Update:** double-click **HASC update**. It asks GitHub for the latest release, says what will change, downloads the bundle, checks it against the checksum published with it, and installs it, keeping the data, settings and firewall rule. Before the new code starts, the database is copied to `C:\HASC\data\backups\before-<date>` (the last 5 are kept). It asks for the `hasc` password. Over SSH (see autopilot below) it runs with `-NonInteractive -HascPassword`; there is no desktop there, so the steps that run as `hasc` go through a one-off scheduled task under `hasc` (which needs the "Log on as a batch job" right, granted then) instead of a window. No GitHub token is needed: the repository is public, so GitHub serves its releases to anyone. A token saved by an earlier version is still used if it is there, and if GitHub refuses it, HASC update deletes it and carries on without. Without internet, unzip a newer bundle and double-click its `install.cmd` instead.

**Fix:** if an update stopped half-way (an antivirus blocked it, the PC lost power) and the website is down, turn the antivirus off and double-click **HASC fix** (`fix.cmd`). It downloads the installed version again (the one in `C:\HASC\VERSION.txt`, or the latest if that is not a release) and reinstalls it the same way as an update, keeping the data. If `C:\HASC\tools` is gone too, run `fix.cmd` from an unzipped bundle.

**Downgrade:** **HASC downgrade** (`downgrade.cmd`) lists the last 15 releases and installs the one typed, the release before the installed one by default. The data is kept and backed up first. An older version may not use data that only a newer one writes; to go forward again, run **HASC update**.

**Knowing when to update:** the task **HASC update check** asks GitHub once a day (at noon, and 5 minutes after each start) whether a newer release exists, without a token (a copy of a saved token, readable by administrators and SYSTEM only, is used if one exists). When one does, admins see a banner on the website, "Có phiên bản mới …", and the version in use at the bottom of the sidebar. It never installs anything: updating stays a click on **HASC update**. If the check keeps failing for 3 days (for example, GitHub is unreachable), admins see a short note with the reason.

**Delete:** **HASC delete** in the Start menu (or `C:\HASC\tools\delete.cmd`). It asks whether to keep the database and photos: kept, they are moved, readable by administrators only, to `C:\HASC-backup-<date>`, and `install.cmd` can bring them back; otherwise they are erased. Keeping needs the `hasc` account: if it is already gone, delete stops and asks you to import the EFS key backup first. Everything else goes: the services, the firewall rule, `C:\HASC`, the shortcuts, and the `hasc` account with its profile and encryption key (the profile at the next start, by a task that retries at each start until it succeeds, if Windows still holds it).

**Warning:** never reset the `hasc` password from another account. Windows then throws away the encryption keys and the data can no longer be read.

**Remote PowerShell for Lystiger (autopilot):** run **`autopilot.cmd`** once as an administrator (it is in the bundle and in `C:\HASC\tools`); running it again is safe. It installs the OpenSSH server if missing: from Windows Update, or, if that fails (paused updates, a company update server), the MSI from Microsoft's `PowerShell/Win32-OpenSSH` GitHub release, pinned by version and SHA256 in `autopilot.ps1`, starts `sshd` automatically, and replaces `C:\ProgramData\ssh\administrators_authorized_keys` with the one key in `autopilot_keys.txt`. Passwords are refused (`PasswordAuthentication no`). Port 22 is open only to Tailscale addresses (`100.64.0.0/10`): the firewall rule `HASC autopilot SSH (Tailscale only)` is added, and any other rule that opens port 22, such as the default `OpenSSH-Server-In-TCP`, is narrowed to the same range. SSH opens Windows PowerShell. The last window shows the Windows user, the PC's Tailscale address and the line to type on the laptop, `ssh <user>@<ip>`. The user must be an administrator, since the key is stored as an administrator key.

*Turning it off.* The switch is on the Tailscale side, not on this PC: in the Tailscale admin console, remove the ACL rule that lets Lystiger's laptop reach this PC on port 22, or remove the PC from the tailnet. Nobody else can connect, because the firewall refuses addresses outside Tailscale and only the one key logs in. There is no off script on the PC. As a last resort at the PC, in PowerShell as Administrator: `Stop-Service sshd; Set-Service sshd -StartupType Disabled`. **HASC delete** does not undo autopilot.

### Sao lưu và khôi phục

Every night at 02:00 the task **HASC backup** (runs as `hasc`, so it can read the encrypted data) copies the database with SQLite's backup command, checks the copy, and uploads it and the photos folder to a private Backblaze B2 bucket with `restic` (`C:\HASC\bin\restic.exe`), which encrypts everything first. It keeps 7 daily, 4 weekly and 12 monthly snapshots and prunes on Sundays. A PC that was off at 02:00 backs up when it is next on. The result is in `C:\HASC\logs\backup-status.json` and `backup.log`, and one line shows at the top of the **AI** page for admins: green `Sao lưu: <time> OK, <n> ảnh, <size>`, red `Sao lưu lỗi/quá hạn` if the last run failed or the last good one is over 36 hours old, `Chưa bật sao lưu` if it is not set up.

**Switch it on (admin, once; also to rotate keys):** pipe the four values and the `hasc` password on stdin, one per line, in this order: key ID, application key, restic password, repository (`s3:https://s3.<region>.backblazeb2.com/<bucket>/hasc`), then the `hasc` password. Never put them in an argument.

```powershell
& C:\HASC\tools\backup-setup.ps1    # reads 5 lines from stdin, or take -HascPassword like update.ps1
```

The values are used exactly as given (UTF-8, nothing trimmed, so a password may hold spaces and accents). The new keys are first tried against the repository, and `config\backup.env` is replaced only if they work. It writes `config\backup.env` as `hasc`, creates the repository only if none exists (an existing one is kept), registers the task and runs the first backup, which can take hours. Install and update keep the task when `backup.env` exists and never ask about it. Do not run an install, update or repair while `backup-setup.ps1` is running: their cleanup deletes setup drafts, so setup stops before it registers the task (nothing is lost; run setup again). Updates are started by hand, so pick a moment when setup is not running.

**Test a restore (any time, ideally monthly):** as `hasc` (the Python must start in the code folder, where the `hasc` package is): `cd C:\HASC\HASC-OCR; & C:\HASC\python\python.exe -m hasc.backup --db C:\HASC\data\hasc.db restore-test D:\restore-test`. The folder must be empty and outside `C:\HASC\data`. It restores the latest snapshot there, checks the database, checks that every photo the restored database lists has its file in the restore, then prints `PASS` or `FAIL` with the number of missing files. It never opens the live database and writes nothing into `C:\HASC\data`.

**Restore on a new PC:** (1) install HASC with `install.cmd`, with a fresh start. (2) Have the four values to hand (they live in the password manager, not on the PC). (3) In a PowerShell with `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `RESTIC_PASSWORD` and `RESTIC_REPOSITORY` set, run `C:\HASC\bin\restic.exe restore latest --target D:\restore`. The database is `D:\restore\C\HASC\data\backups\nightly\hasc.db` and the photos are `D:\restore\C\HASC\data\photos`. (4) Delete HASC (erase everything), install again with **Yes** to existing data, and pick that `hasc.db` and its `photos` folder: the installer's import option copies both and fixes the photo paths. (5) Run `backup-setup.ps1` again to switch the nightly backup on.

The numbered steps below do the same by hand, for when the installer cannot be used. They set up the website on plain HTTP (port 8080) only; HTTPS, with its certificates, third service and trusted authority, comes with the bundle installer.

### 1. Check the Windows edition

```powershell
(Get-CimInstance Win32_OperatingSystem).Caption
```

- **Pro** (or Enterprise, Education): follow every step.
- **Home:** EFS is not available. In step 5, open the `hasc` window but skip the `cipher` commands. The folder permissions in step 3 still keep out anyone who logs in with a **standard** account, so give office staff standard accounts, not administrator ones.

An unactivated Windows runs all of this; activation only unlocks personalization settings. Windows 10 gets no more security updates (support ended in October 2025), so the firewall rule in step 9 matters: keep the PC reachable only from the office network.

### 2. Install the tools

Download these in a browser and run them as Administrator:

1. **Python 3.12.10:** <https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe>. Choose **Customize installation** and tick **Install Python 3.12 for all users** and **Add Python to environment variables**. It must install under `C:\Program Files\Python312`: a Python installed only in the Administrator's profile cannot be used by the `hasc` service. Or run it silently from the Downloads folder:

   ```powershell
   .\python-3.12.10-amd64.exe /quiet InstallAllUsers=1 PrependPath=1 Include_launcher=1
   ```

2. **Git for Windows:** <https://git-scm.com/download/win>, default options. The repository is private: the first `git clone` opens a browser to sign in to GitHub.
3. **NSSM:** <https://nssm.cc/ci/nssm-2.24-101-g897c7ad.zip> (this pre-release build fixes services failing to start on Windows 10; the older 2.24 has that bug). Unzip it and copy `win64\nssm.exe` to `C:\Windows\System32`.

Close and reopen PowerShell, then check:

```powershell
py -3.12 --version
git --version
nssm version
```

### 3. Create the `hasc` account and the folders

```powershell
net user hasc * /add          # type a strong password; keep it in your password manager
mkdir C:\HASC\data\photos, C:\HASC\config, C:\HASC\logs
icacls C:\HASC\data   /inheritance:r /grant:r "hasc:(OI)(CI)F" "Administrators:(OI)(CI)F"
icacls C:\HASC\config /inheritance:r /grant:r "hasc:(OI)(CI)F" "Administrators:(OI)(CI)F"
icacls C:\HASC\logs   /inheritance:r /grant:r "hasc:(OI)(CI)F" "Administrators:(OI)(CI)F"
```

Never reset the `hasc` password from another account (`net user hasc newpass`): Windows then throws away the EFS keys and the data can no longer be read. Change it only while logged in as `hasc`.

### 4. Install the code

```powershell
git clone https://github.com/lystiger/HASC-OCR.git C:\HASC\HASC-OCR
cd C:\HASC\HASC-OCR
git checkout v1.0.1
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests
# hasc may read and run the code, but not change it; other accounts get nothing:
icacls C:\HASC\HASC-OCR /inheritance:r /grant:r "hasc:(OI)(CI)RX" "Administrators:(OI)(CI)F" "SYSTEM:(OI)(CI)F"
```

`v1.0.1` is the first release that runs on Windows.

### 5. Encrypt the data folders to `hasc`, and back up the key

Every step that creates or copies files in `C:\HASC\data` or `C:\HASC\config` must run **as `hasc`**, so the files are encrypted to that account. Open a command prompt as `hasc` and keep it for steps 5–7:

```powershell
runas /user:hasc cmd
```

In that `hasc` window:

```bat
cipher /e /s:C:\HASC\data
cipher /e /s:C:\HASC\config
cipher /x C:\HASC\logs\hasc-efs-key
```

`cipher /x` asks for a password and writes `C:\HASC\logs\hasc-efs-key.pfx`. Copy that file to a USB stick kept away from the PC, then delete it from the PC. Without it, a broken `hasc` profile means the data is lost.

A file that another account (such as Administrator) creates or copies into `C:\HASC\data` or `C:\HASC\config` is encrypted to that account, and the service cannot read it. `cipher /c <file>` lists who can open a file; it must show `hasc`.

### 6. Worker settings

Still in the `hasc` window, create `C:\HASC\config\worker.env` (for example with `notepad C:\HASC\config\worker.env`), and copy `known_names.json` into `C:\HASC\config\` by hand:

```ini
OPENROUTER_API_KEY=your_openrouter_api_key_here
HASC_READER_MODEL=google/gemini-3.8-flash
HASC_READER_FALLBACK=qwen/qwen3.8-27b
HASC_KNOWN_NAMES=C:\HASC\config\known_names.json
```

### 7. Data: start fresh, or bring the existing data

Still in the `hasc` window.

**Fresh:**

```bat
set HASC_DB_PATH=C:\HASC\data\hasc.db
C:\HASC\HASC-OCR\.venv\Scripts\python C:\HASC\HASC-OCR\scripts\create_user.py --username admin --role admin
```

**Move from another machine:** take the `.backup` copy on the old machine as in the Linux section, step 3, copy `hasc.db` into `C:\HASC\data\` and the photos into `C:\HASC\data\photos\` (from the `hasc` window, so they are encrypted), then point the stored paths at the new folder. Replace `OLD` with the old machine's user name; this uses the venv's Python, so no extra tool is needed:

```bat
C:\HASC\HASC-OCR\.venv\Scripts\python -c "import sqlite3; c = sqlite3.connect(r'C:\HASC\data\hasc.db'); old = '/home/OLD/.local/share/hasc-ocr-dev/photos/'; new = 'C:\\HASC\\data\\photos\\'; fix = lambda p: p and p.replace(old, new).replace('/', '\\'); [c.execute('UPDATE photos SET path = ?, small_copy_path = ? WHERE id = ?', (fix(p), fix(s), i)) for i, p, s in c.execute('SELECT id, path, small_copy_path FROM photos').fetchall()]; c.commit(); print(c.execute('SELECT path FROM photos LIMIT 3').fetchall())"
```

Close the `hasc` window.

### 8. Run the website and the worker as services

Back in PowerShell as Administrator. Replace `HASC_PASSWORD` with the `hasc` password, in single quotes (`'...'`) so PowerShell does not change characters such as `$`, `&` or `;`:

```powershell
nssm install hasc-web C:\HASC\HASC-OCR\.venv\Scripts\python.exe "-m uvicorn hasc.web:create_app --factory --host 0.0.0.0 --port 8080"
nssm set hasc-web AppDirectory C:\HASC\HASC-OCR
nssm set hasc-web AppEnvironmentExtra HASC_DB_PATH=C:\HASC\data\hasc.db
nssm set hasc-web ObjectName .\hasc HASC_PASSWORD
nssm set hasc-web Start SERVICE_AUTO_START
nssm set hasc-web AppStdout C:\HASC\logs\web.log
nssm set hasc-web AppStderr C:\HASC\logs\web.log

nssm install hasc-worker C:\HASC\HASC-OCR\.venv\Scripts\python.exe "-u -m hasc.worker"
nssm set hasc-worker AppDirectory C:\HASC\HASC-OCR
nssm set hasc-worker AppEnvironmentExtra HASC_DB_PATH=C:\HASC\data\hasc.db HASC_WORKER_ENV=C:\HASC\config\worker.env
nssm set hasc-worker ObjectName .\hasc HASC_PASSWORD
nssm set hasc-worker Start SERVICE_AUTO_START
nssm set hasc-worker AppStdout C:\HASC\logs\worker.log
nssm set hasc-worker AppStderr C:\HASC\logs\worker.log

nssm start hasc-web
nssm start hasc-worker
```

NSSM restarts either service if it stops. If a service will not start with error 1069, give `hasc` the "Log on as a service" right: `secpol.msc`, Local Policies, User Rights Assignment, Log on as a service, add `hasc`.

### 9. Keep it running

- **Network port:** open 8080 to the office network only.

  ```powershell
  New-NetFirewallRule -DisplayName "HASC website" -Direction Inbound -Protocol TCP -LocalPort 8080 -RemoteAddress 192.168.1.0/24 -Profile Private -Action Allow
  ```

  Change `192.168.1.0/24` if the office network uses other addresses (`ipconfig` shows them). The office network must be set to **Private** in Windows network settings, or the rule does not apply.
- **Never sleep:**

  ```powershell
  powercfg /change standby-timeout-ac 0
  powercfg /change hibernate-timeout-ac 0
  ```

- **After a power cut:** in the BIOS, set "Restore on AC power loss" (sometimes "AC Recovery") to **Power On**. The services start at boot, before anyone logs in, so nothing needs to be started by hand.
- **Windows Update:** the shifts cover all 24 hours, longer than Windows' 18-hour active hours, so updates could restart the PC during a shift. Pause updates (Settings, Windows Update, Pause), install them during a planned shutdown, then pause again.
- **Fixed address:** give the PC a DHCP reservation in the router, so phones keep reaching `http://<pc-ip>:8080/login`.
- A PC set up by hand runs plain HTTP: keep it on the office network and never forward port 8080 from the router to the internet. The bundle installer sets up HTTPS.

### 10. Check it works

```powershell
nssm status hasc-web
nssm status hasc-worker
Get-Content C:\HASC\logs\worker.log -Tail 20 -Wait
```

Log in from a phone, upload one test photo, and watch the worker read it.

### Updating

There is no separate staging machine: CI runs every PR on Linux and Windows, and each release gets a short check on this PC before the next shift.

```powershell
cd C:\HASC\HASC-OCR
git fetch --tags
git checkout <new-tag>
.venv\Scripts\python -m pip install -r requirements.txt
nssm restart hasc-web
nssm restart hasc-worker
```

Then log in from a phone and upload one test photo before the shift starts.
