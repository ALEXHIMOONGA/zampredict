# ZamPredict — Windows Setup, Step by Step

Written for Command Prompt (`cmd`). Notes for PowerShell are marked where the
two differ. Follow it in order; steps 1 to 6 are done once, and after that
starting the system is three commands.

Your project folder is:

```
C:\Users\ALEX HIMOONGA JR\Desktop\zampredict1\zampredict
```

That path contains spaces, so **always wrap it in double quotes** when you `cd`
into it.

---

## Step 0 — Check your Python version first

```cmd
python --version
```

**You need Python 3.10, 3.11 or 3.12.** All three are verified — the full test
suite, the bootstrap and every page were run against each.

If it says **3.13 or newer**, stop and install 3.12 instead. `psycopg2` (the
PostgreSQL driver) and `prophet` do not yet publish prebuilt Windows packages
for 3.13, and the install will fail with a wall of C++ compiler errors that has
nothing to do with ZamPredict.

Get 3.12 from <https://www.python.org/downloads/release/python-3128/> and tick
**"Add python.exe to PATH"** on the first installer screen.

If `python` is not recognised at all, Python either is not installed or was not
added to PATH — reinstall with that box ticked.

---

## Step 1 — Create the virtual environment

`venv\Scripts\activate` only *activates* an environment; it does not create
one. You have to build it first:

```cmd
cd "C:\Users\ALEX HIMOONGA JR\Desktop\zampredict1\zampredict"
python -m venv .venv
```

Note the **dot** in `.venv`. That is the name the project's `.gitignore` and
documentation use. It takes about ten seconds and prints nothing when it works.

Confirm it exists:

```cmd
dir .venv\Scripts\activate.bat
```

You should see the file listed. If you get "File Not Found", the `python -m
venv` command failed — scroll up for the error.

---

## Step 2 — Activate it

```cmd
.venv\Scripts\activate
```

Your prompt changes to show the environment name:

```
(.venv) C:\Users\ALEX HIMOONGA JR\Desktop\zampredict1\zampredict>
```

That `(.venv)` prefix is how you know it worked. It must be there for every
command from here on. If you close the window, you have to activate again.

**PowerShell users:** the command is `.venv\Scripts\Activate.ps1`. If you get
*"running scripts is disabled on this system"*, run this once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

---

## Step 3 — Install the dependencies

```cmd
python -m pip install --upgrade pip
pip install -r requirements.txt
```

This downloads roughly 200 MB and takes **five to fifteen minutes**. NumPy,
SciPy, pandas, scikit-learn and Prophet are all large. It is normal for it to
sit on "Building wheel for prophet" for several minutes.

### If Prophet fails to install

You will see something about `cmdstanpy`, CmdStan, or a missing C++ compiler.
**This is not fatal.** ZamPredict was built with this exact scenario in mind —
it falls back to its own statistical forecasting kernel (STL decomposition,
Holt-Winters and ridge regression over the Zambian seasonal regressors) and
every feature keeps working. `flask doctor` tells you which kernel is active.

To continue without it, open `requirements.txt`, put a `#` in front of these
two lines:

```
# prophet==1.1.6
# cmdstanpy==1.2.4
```

then run `pip install -r requirements.txt` again.

### If psycopg2 fails to install

Almost always means you are on Python 3.13+. Go back to Step 0.

---

## Step 4 — Install PostgreSQL

ZamPredict requires PostgreSQL 14 or newer. It will not run on SQLite.

1. Download the installer from
   <https://www.enterprisedb.com/downloads/postgres-postgresql-downloads>
   (pick version 16 for Windows x86-64).
2. Run it. Accept the defaults, **except**:
   - **Write down the password you set for the `postgres` user.** You need it
     in the next step and there is no way to recover it later.
   - Leave the port as **5432**.
   - You can untick "Stack Builder" at the end.

### Create the database

Open **SQL Shell (psql)** from the Start menu. Press Enter four times to accept
the defaults (Server, Database, Port, Username), then type the postgres
password you just set. At the `postgres=#` prompt, paste these three lines one
at a time:

```sql
CREATE USER zampredict WITH PASSWORD 'zampredict';
CREATE DATABASE zampredict OWNER zampredict;
GRANT ALL PRIVILEGES ON DATABASE zampredict TO zampredict;
```

Each should reply `CREATE ROLE`, `CREATE DATABASE`, `GRANT`. Then type `\q` to
quit.

---

## Step 5 — Create your `.env` file

In your project folder, copy the example:

```cmd
copy .env.example .env
```

Open it in Notepad:

```cmd
notepad .env
```

Change these two lines and save:

```env
SECRET_KEY=paste-a-long-random-string-here-at-least-32-characters
DATABASE_URL=postgresql+psycopg2://zampredict:zampredict@127.0.0.1:5432/zampredict
```

To generate a proper secret key, run this in your activated prompt and paste
the output:

```cmd
python -c "import secrets; print(secrets.token_hex(32))"
```

Leave `APP_ENV=development` as it is. Development mode is what lets you sign in
over plain `http://localhost` — production mode requires HTTPS and sign-in will
appear to silently fail without it.

Two things to check, because both cause confusing failures:

> **`DATABASE_URL` must appear exactly once**, on its own line, with no second
> `DATABASE_URL=` in front of the value. A duplicated prefix produces
> *"Unsupported database backend in DATABASE_URL"*.

> **Notepad must not save the file as `.env.txt`.** In the Save dialog set
> "Save as type" to **All Files** and the name to exactly `.env`. Check with
> `dir .env`.

---

## Step 6 — Build the database

```cmd
flask bootstrap
```

This creates all 32 tables and seeds the reference data — 8 sectors, 10
provinces, 29 Zambian seasonal factors and the security roles. It takes a few
seconds.

**No sample businesses are created.** ZamPredict ships with no demo data on
purpose: the system is for your real trading records, and you will create your
own account through the sign-up page in a moment.

### Check everything is healthy

```cmd
flask doctor
```

Reports the database connection, the table count, whether Prophet is active,
your platform counters and your email configuration. Every line should be a
`✓` or a `·`. A `!` next to Email is expected until you finish Step 8.

---

## Step 7 — Run it

```cmd
python run.py
```

You will see a banner with the local URL. Open <http://localhost:5000> in your
browser.

There are no sign-in credentials to give you, because there are no accounts
yet. Click **Create an account**, and the sign-up wizard walks you through:

1. **Your details** — name, email, a password.
2. **Your business** — name, sector, province, when you started, your monthly
   running cost and your opening cash balance. These last two matter: the
   health score and the cash-runway figure are calculated from them.
3. **Your sales** — either type records in one at a time under **Data → Add
   record**, or upload a spreadsheet under **Data → Import**.

For the import, click **Download the template** first. It gives you a CSV with
the exact column headings the system expects (Date, Product / service,
Quantity, Unit price, Revenue, Cost of goods, Discount, Customers, Channel,
Notes). Fill it in from your own books and upload it.

**The moment an import finishes, the analysis starts by itself.** A progress
bar appears; it takes roughly twenty seconds to a minute depending on how much
history you gave it. When it finishes, the dashboard, the forecast, the health
score and the alerts are all populated. You do not have to run anything by
hand.

If you ever want to force a fresh run — after correcting records, say — there
is a **Refresh insights** button at the top of the dashboard, or from the
command line:

```cmd
flask run-analytics
```

Press `Ctrl+C` in the Command Prompt to stop the server.

### How much history do you need?

More is better, but the system degrades gracefully rather than refusing:

| History you have | What you get |
|---|---|
| Under 21 days | Records, totals and the dashboard figures. Forecasting waits. |
| 21–59 days | A sales forecast and your health score. |
| 60–89 days | Adds the demand model and the unusual-day detection. |
| 90 days or more | Everything, including the survival model. |

Steps that cannot run yet say so in plain language and tell you what they need.
Nothing fails silently.

---

## Step 8 — Set up email (needed for password resets)

Password resets and address verification are sent by email. Until you configure
this, ZamPredict writes the messages to the log instead of sending them, and
`flask doctor` flags it.

The single most common mistake is using your normal Gmail password. **Gmail
will not accept it.** You need a 16-character App Password, and that option
only appears once 2-Step Verification is switched on:

1. Turn on 2-Step Verification at
   <https://myaccount.google.com/security>.
2. Go to <https://myaccount.google.com/apppasswords> and generate a password
   for "Mail". Google shows it as four groups of four, like `abcd efgh ijkl
   mnop`.
3. Put it in `.env` (the spaces are handled for you):

```env
MAIL_USERNAME=your.address@gmail.com
MAIL_PASSWORD=abcd efgh ijkl mnop
MAIL_DEFAULT_SENDER=your.address@gmail.com
MAIL_SUPPRESS_SEND=false
```

4. Test it for real:

```cmd
flask mail-test --to your.address@gmail.com
```

It prints exactly what is configured, attempts a genuine send, and if it fails
tells you the SMTP error and its likely cause. `docs/EMAIL_SETUP.md` has the
full walkthrough and a troubleshooting table.

**While you are developing you do not strictly need this.** In development mode
the password-reset page shows the reset link on screen, so you can always get
back into your own account.

---

## Step 9 — The two interfaces

ZamPredict has two front ends over the same database. Nothing is duplicated:
the same records, the same forecasts, the same account.

**The full console** is what you land on — the sidebar, the twelve headline
measures, the charts, the simulator, the reports.

**ZamPredict Simple** is at <http://localhost:5000/simple> and is designed for
owners who are not comfortable with technology. One question per screen, large
buttons, plain language, and no jargon at all: it says *"You sold K12,430 in
the last 7 days. That is K940 more than the 7 days before"* rather than showing
a metric tile. It is built mobile-first and works well on a low-end phone.

You switch between them from the account menu at the bottom of the sidebar
("Switch to the simple version"), and from the link at the foot of the simple
interface to go back.

---

## Step 10 — Plans, the trial, and mobile money

Every new account starts on a **14-day free trial with everything unlocked**.
No card, no phone number. After 14 days the account moves to the free plan:

| | Free | Pro |
|---|---|---|
| Businesses | 1 | Unlimited |
| Importing | CSV, up to 1,000 rows per file | CSV and Excel, any size |
| Headline measures | 4 core figures | All 12 |
| Charts | Sales trend, monthly performance | Every chart |
| History analysed | Last 90 days | Everything |
| **Your records** | **Kept forever** | **Kept forever** |
| Forecast | 30 days, no confidence range | Up to 365 days, with range |
| Business health score | — | Yes, fully explained |
| What-if simulator | — | Yes |
| Sector benchmarking | — | Yes |
| Alerts | 3 most urgent | All, by email too |
| PDF and Excel reports | — | Yes |

Pro is **K150 a month or K1,500 a year** (two months free). Nothing is ever
deleted when a trial ends — a free account keeps every record it has entered,
and upgrading immediately reveals the full history again.

Payment is by mobile money through PawaPay: **MTN, Airtel and Zamtel**. Out of
the box `PAWAPAY_API_TOKEN` is empty in `.env`, which runs the built-in
simulator — you can walk through the whole checkout, the PIN prompt, success
and failure without an internet connection or an account. That is the right
setting for developing and for demonstrating the system.

To take real payments, get a token from the PawaPay dashboard and set:

```env
PAWAPAY_ENVIRONMENT=sandbox
PAWAPAY_API_TOKEN=your-token-here
PAWAPAY_CALLBACK_URL=https://your-domain/billing/callback/pawapay
```

Change `PAWAPAY_ENVIRONMENT` to `production` and swap the token when you go
live. No code changes are needed. The callback URL must be reachable over
HTTPS from the internet; while it is empty the waiting page polls for the
result instead, which works fine on a laptop.

---

## Every time you come back to it

Three commands:

```cmd
cd "C:\Users\ALEX HIMOONGA JR\Desktop\zampredict1\zampredict"
.venv\Scripts\activate
python run.py
```

You only do Steps 1–6 once.

---

## The commands you have

Run these with the environment activated, from the project folder.

| Command | What it does |
|---|---|
| `flask bootstrap` | Create the tables and seed reference data. Run once. |
| `flask doctor` | Health check: database, tables, Prophet, counters, email. |
| `flask run-analytics` | Retrain and rescore every business by hand. |
| `flask mail-test --to you@example.com` | Diagnose and test email delivery. |
| `flask create-admin` | Create an administrator account. |
| `flask seed-reference` | Re-seed sectors, provinces and seasonal factors. |
| `flask init-db` | Create tables only, without seeding. |
| `flask reset-db` | **Drops every table and all your data.** Asks first. |
| `flask seed-demo` | Generate sample businesses. Not needed; for demos only. |
| `python run.py` | Start the development server. |

---

## Quick reference: common errors

| What you see | What it means | Fix |
|---|---|---|
| `The system cannot find the path specified` after `venv\Scripts\activate` | The environment was never created, or you typed `venv` instead of `.venv` | Run `python -m venv .venv` first (Step 1) |
| `'python' is not recognized` | Python is not on PATH | Reinstall Python with "Add to PATH" ticked |
| `'flask' is not recognized` | The environment is not activated | Check for `(.venv)` in your prompt; run `.venv\Scripts\activate` |
| `running scripts is disabled on this system` | PowerShell execution policy | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or use `cmd` |
| `ConfigurationError: DATABASE_URL is not set` | No `.env`, or Notepad saved it as `.env.txt` | Check with `dir .env` — the name must be exactly `.env` |
| `Unsupported database backend in DATABASE_URL` | `DATABASE_URL=` appears twice on one line | Open `.env`; the line must read `DATABASE_URL=postgresql+psycopg2://...` once |
| `connection to server at "127.0.0.1" failed` | PostgreSQL is not running | Open Services (`services.msc`) and start `postgresql-x64-16` |
| `password authentication failed for user "zampredict"` | Password mismatch | The password in `DATABASE_URL` must match what you set in Step 4 |
| `database "zampredict" does not exist` | Step 4's `CREATE DATABASE` did not run | Reopen SQL Shell and run it |
| Sign-in page reloads without an error | Running in production mode over HTTP | Make sure `.env` has `APP_ENV=development` |
| Charts are empty after an import | The analysis has not finished, or there is too little history | Wait for the progress bar; then check the message under **Refresh insights** |
| Password reset email never arrives | Email not configured, or the account password was used instead of an App Password | `flask mail-test --to you@example.com` (Step 8) |
| `535 Authentication failed` from `mail-test` | Gmail rejected the password | It must be a 16-character App Password, not your Gmail password |
| Excel upload refused | Excel import is a Pro feature and the trial has ended | Save as CSV, or upgrade |
| `That file has N rows. The free plan imports 1,000 at a time` | Free-plan import cap | Split the file, or upgrade |
| Prophet / cmdstanpy build errors | No C++ toolchain, or Python 3.13+ | Comment out the two lines (Step 3). The fallback kernel handles it |
| `psycopg2` build errors | Python 3.13+ | Install Python 3.12 (Step 0) |
| `error: Microsoft Visual C++ 14.0 or greater is required` | A package is compiling from source | You are almost certainly on Python 3.13+. Use 3.10, 3.11 or 3.12 |

---

## The shortcut

`setup_windows.bat` in the project root does Steps 0–3 for you: it checks your
Python version, creates `.venv`, upgrades pip and installs everything, then
tells you what to do next. Double-click it, or run it from a Command Prompt in
the project folder. You still need to do PostgreSQL (Step 4), `.env` (Step 5)
and `flask bootstrap` (Step 6) yourself.

---

## Where to read next

`docs/EMAIL_SETUP.md` for the Gmail walkthrough, `docs/ARCHITECTURE.md` for the
TOGAF design documentation, `docs/DATA_MODEL.md` for the schema,
`docs/DECISIONS.md` for the architecture decision records, `docs/API.md` for
the REST API and `docs/DEPLOYMENT.md` for putting it on a real server.
