# Aarohan Attendance · ITDA Paderu

A dynamic attendance application for Aarohan AI Training Group, ITDA Paderu, Alluri Sitharama Raju District. Cloudflare hosts the web app, a Python/FastAPI service handles authentication and attendance, and PostgreSQL stores the shared records. It is not official ITDA infrastructure.

## What it does

- Shared student, teacher, and attendance records across devices through the configured API and PostgreSQL database.
- Students use Student sign-in to create an account with their name, student ID, email, and password. New accounts can sign in immediately. Teachers use Teacher sign-in with their provisioned staff credentials. Any older pending registrations can still be reviewed.
- Separate student and teacher workspaces. Students see only their own attendance; teachers see pending requests and shared attendance, refreshed automatically.
- The teacher dashboard shows student strength, today's check-ins, approved leave for today, and pending approvals. The Requests view handles registration and leave approvals.
- After signing in, students can share an encrypted profile photo with their teacher. The teacher roster shows the registered name, student ID, account email, profile photo when shared, and face-check-in enrollment status. Students can remove their photo separately from their face template.
- Face enrollment is optional and requires explicit consent. Attendance scans are processed in the browser. Sharing a capture as a profile photo requires separate consent.
- A successful face check-in saves one encrypted, cropped photo from that scan. The student and authorized teachers can open it from the attendance record. Older check-ins and manual records display **No capture**.
- Student self-check-in requires a scheduled working day, a matching face, and a precise browser location within the ITDA Paderu check-in area. Location is checked during submission and is not retained in the attendance record. Browser location can be spoofed.
- Saturday and Sunday are days off by default. Teachers use Calendar to add public holidays and special working Saturdays. Students see today's schedule and the next exception on their dashboard, along with a month selector for present days, absences, leave requests, and approved leave days.
- Leave submissions require a reason and open a generated letter that can be printed or saved as a PDF. Teachers approve or decline from Requests. The latest decision appears in My leave.
- Students can remove their own encrypted face template at any time without deleting their attendance history.
- Face descriptors are encrypted with AES-GCM by the Python API before storage. Only the API can read encrypted templates for matching.
- Student self check-in requires a face match against the student's own template and saves one encrypted attendance photo. Teachers can record urgent manual check-ins after confirming the student in person. Those records appear as Staff assisted. Teachers can export and delete attendance records. Deleting an approved student deactivates their account and removes their face template and attendance records.
- PostgreSQL-server-time check-in window: **1:30 PM through 4:00:59 PM Asia/Kolkata**, with one check-in per participant per day.

Face matching is approximate, has **no liveness detection**, and is not proof of identity. Provide a non-biometric attendance alternative and do not use this as the sole attendance record.

## Hosting and cost

The browser app can remain on Cloudflare Workers Static Assets. The Python API needs a separate Python-capable host, and the database needs a **persistent PostgreSQL service**. Configure TLS, database network restrictions, encrypted backups, monitoring, and provider-level rate limiting before using real participant data. Free plans have changing quotas and may sleep or pause; they are not a production availability or cost guarantee.

## Install on a phone

Open the hosted attendance site over HTTPS. On Android, tap **Install app** on the sign-in screen or in **Account**. On iPhone, open the site in Safari and use **Share → Add to Home Screen**. The home-screen icon opens the student and teacher portals in an app window.

Attendance, sign-in, and shared records require an internet connection. Camera and location access use the phone's browser permission prompts. A phone opening a local development server over plain HTTP can preview the layout, while installation and camera testing require HTTPS.

## Local demo (Windows)

This gets the app past backend setup without a PostgreSQL installation. The local demo uses a separate SQLite API, binds only to `127.0.0.1`, and stores its database and generated keys under `%LOCALAPPDATA%\AarohanAttendance`. It is only for synthetic/test data on this computer; it does not sync to other devices and must not be used for real face enrollment.

1. In a terminal, start the local demo API:

   ```powershell
   Set-Location .\backend
   py -3 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python -m uvicorn app.local_demo:app --host 127.0.0.1 --port 8000
   ```

2. In a second terminal at the repository root, start the frontend:

   ```powershell
   npm.cmd install
   npm.cmd run dev
   ```

   `.env.local` points the frontend to `http://127.0.0.1:8000`. Open the Vite URL (normally `http://127.0.0.1:5173`) and create the first administrator. That one-time setup is disabled as soon as the first account is created. The account password must be at least 12 characters.

3. Keep both terminals running. Deleting `%LOCALAPPDATA%\AarohanAttendance` permanently deletes local demo users, participants, attendance, and the local encryption keys.

## Configure the shared PostgreSQL API

Requirements: Node.js 20.19+ or 22.12+, Python 3.12+, PostgreSQL 15+, and `psql` (or an equivalent SQL console).

1. Create a PostgreSQL database. Use an owner/admin connection only for schema setup and account management; the API itself should use a separate restricted role. Keep both connection URLs private. Create the `aarohan_api` database role through your provider or from an owner `psql` session. In `psql`, create the role and set its password using the secure prompt:

   ```powershell
   psql "$env:DATABASE_ADMIN_URL"
   ```

   ```sql
   CREATE ROLE aarohan_api LOGIN;
   \password aarohan_api
   \q
   ```

   Apply all migrations in order:

   ```powershell
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\001_initial.sql
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\002_runtime_role_grants.sql
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\003_student_registration.sql
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\004_student_profiles_and_leave.sql
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\005_training_calendar.sql
   psql "$env:DATABASE_ADMIN_URL" -f .\backend\migrations\006_attendance_capture.sql
   ```

   Alternatively, run the six SQL files in order in the database provider's SQL console. Create the `aarohan_api` role first. For an existing database, apply the migrations that are still pending in numerical order.
2. Set the API environment in PowerShell. Generate both keys locally; keep them in a password manager and never paste them into chat or frontend variables:

   ```powershell
   $env:DATABASE_ADMIN_URL = "postgresql://OWNER_USER:PASSWORD@HOST:5432/DATABASE"
   $env:DATABASE_URL = "postgresql://aarohan_api:PASSWORD@HOST:5432/DATABASE"
   $env:JWT_SECRET_KEY = (node -e "console.log(require('crypto').randomBytes(48).toString('base64url'))")
   $env:BIOMETRIC_ENCRYPTION_KEY = (node -e "console.log(require('crypto').randomBytes(32).toString('base64'))")
   $env:APP_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
   ```

   The JWT secret must be at least 32 bytes. The biometric key must decode to exactly 32 bytes. Losing or replacing the biometric key makes existing templates unusable; this prototype does not implement key rotation.

   The default check-in centre is the listed ITDA Paderu office at latitude `18.0880625`, longitude `82.667453125`, with a radius of 150 metres. Set `TRAINING_LATITUDE`, `TRAINING_LONGITUDE`, and `TRAINING_RADIUS_METERS` on the API to use the actual classroom location or change the radius. Set the same variables in the API terminal for a demo at a different location. Check-in requires browser location permission on HTTPS or localhost.

   With the default 150-metre radius, the reported position must be within 150 metres of the centre and the device must report accuracy of ±200 metres or better. The actual position may differ from the reported position.
3. Install and start the API in a terminal:

   ```powershell
   Set-Location .\backend
   py -3 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt -r requirements-dev.txt
   python -m app.manage_users --email ADMIN_EMAIL --role admin
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   The account command prompts securely for a password (minimum 12 characters). Use it to create administrator and kiosk accounts. Students can register directly from the Student sign-in page with their coaching ID. The account command uses `DATABASE_ADMIN_URL`; the API process uses only the restricted `DATABASE_URL`. Run staff-account administration only from a trusted machine with owner-level database access.

   To revoke access when an account should no longer sign in, run `python -m app.manage_users --email USER_EMAIL --disable` from a trusted machine. The API checks account status on every request.
4. In a second terminal, set up and start the frontend:

   ```powershell
   Copy-Item .env.example .env.local
   # Keep VITE_API_BASE_URL=/api in .env.local for same-origin local access
   npm.cmd install
   npm.cmd run dev
   ```

   Open the Vite URL shown in the terminal. Camera access works on `localhost`; production camera access requires HTTPS.

## Deployment

The public site uses one HTTPS address. The Cloudflare Worker serves the frontend and forwards `/api/*` requests to the hosted FastAPI service. The same `/api` paths work locally through Vite.

### Open the presentation on this computer

If you have the existing presentation database from this workspace, start it from the project root in PowerShell:

```powershell
Set-Location backend
$env:LOCALAPPDATA = (Resolve-Path '..\.pytest_cache').Path + '\head-presentation'
..\.venv\Scripts\python.exe -m uvicorn app.local_demo:app --host 127.0.0.1 --port 8002
```

In a second terminal at the project root, run `npm.cmd run dev -- --host 127.0.0.1` and open `http://127.0.0.1:5173/demo`. Both roles use this link. The regular local app at `http://127.0.0.1:5173/` uses the original local API on port 8000 instead.

### Password reset email

Both sign-in screens provide **Forgot password?**. Configure these variables on the Python API service to send reset emails:

- `PASSWORD_RESET_ORIGIN` is the public HTTPS origin of the frontend, with no path. A loopback HTTP origin is accepted for local testing.
- `SMTP_HOST` and `SMTP_PORT` identify a mail relay that supports STARTTLS. The port defaults to `587`.
- `SMTP_FROM` is the sender address authorized by the mail relay.
- `SMTP_USERNAME` and `SMTP_PASSWORD` are private credentials if the relay requires authentication.

Restart the API after configuring these values. The link expires after 20 minutes and becomes invalid when the password changes. Keep SMTP credentials out of frontend variables and apply the API host's request rate limit to `POST /auth/password-reset`. The local demo uses the same settings when testing email.

For local testing, keep the sender settings in the Git-ignored `.env.smtp` file. Set `PASSWORD_RESET_ORIGIN=http://127.0.0.1:5173`. For Gmail, use `smtp.gmail.com` on port `587`, set `SMTP_FROM` and `SMTP_USERNAME` to the sender's Gmail address, and use that account's Google App Password for `SMTP_PASSWORD`. Each student receives the link at their own registered address.

Stop the local API and restart it from the project root with the sender settings loaded:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.local_demo:app --app-dir backend --env-file .env.smtp --host 127.0.0.1 --port 8000
```

### Neon-backed local preview

The Neon configuration provisions a private `assets` bucket, a Function that serves the Aarohan logo, and a Realtime calendar stream. The Function sends only a refresh notification. The browser still loads attendance and calendar records through the authenticated FastAPI API. The app keeps a bundled logo and periodically refreshes records when the Function is unavailable.

Keep the Neon CLI's `.env.local` file private. Set `VITE_NEON_SERVICE_URL` to the deployed Function origin for the frontend, and set `NEON_SERVICE_ORIGIN` to the same origin in the Worker configuration. The Vite variable contains only a public HTTPS URL.

To start the Neon-backed preview alongside the SQLite demo, use the gitignored `.env.neon-api` file created during setup. It contains the restricted database connection and the API's private signing and encryption keys. From the project root, run the API in one terminal:

```powershell
$env:APP_ORIGINS = 'http://127.0.0.1:5174,http://localhost:5174'
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file ..\.env.neon-api --host 127.0.0.1 --port 8001
```

In a second terminal at the project root, start the frontend:

```powershell
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8001'
npm.cmd run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

Open `http://127.0.0.1:5174`. Students can register themselves. Provision the first teacher using the account command below before testing the teacher workspace. To publish the full app, host FastAPI on a Python-capable service and replace the local API origin with its HTTPS origin.

### Hosted website and Python API

For a pilot, use Cloudflare Workers for the web app and API proxy, Render Starter for FastAPI, and your existing Neon PostgreSQL database. Choose Render's Singapore region if your Neon database is also in Singapore. Render's free service is suitable for demos. It sleeps after 15 minutes without traffic and can take about a minute to wake up. [Render FastAPI hosting](https://render.com/hosting/fastapi) · [Render regions](https://render.com/docs/regions)

1. Provision a Python 3.12+ API service (for example, a [Render FastAPI web service](https://render.com/docs/deploy-fastapi)). Use the existing Neon database if it is already initialized. For a fresh database, create the `aarohan_api` role and use the database owner to apply migrations 001 through 006 in order. Apply only pending migrations to an existing database.
2. Configure these private API environment variables in the hosting provider:
   - `DATABASE_URL` — PostgreSQL connection URL for the restricted `aarohan_api` role, with TLS enabled.
   - `JWT_SECRET_KEY` — a random secret of at least 32 bytes.
   - `BIOMETRIC_ENCRYPTION_KEY` — the base64-encoded random 32-byte key.
   - `APP_ORIGINS` — comma-separated exact browser origins, including the deployed Cloudflare `workers.dev` origin (no paths or trailing slashes).
   - `PASSWORD_RESET_ORIGIN` — the public HTTPS frontend origin. Set the SMTP variables on the API host as described above. Use port `587` with STARTTLS on Render Starter. For a free demo using Brevo, configure port `2525` and verify password reset delivery from the deployed API. [Render SMTP restrictions](https://render.com/articles/can-i-send-email-over-smtp-from-render) · [Brevo SMTP ports](https://help.brevo.com/hc/en-us/articles/10905415650322-Which-SMTP-port-should-I-use-Port-587-465-or-2525)
3. Set the API root directory to `backend`, its build command to `pip install -r requirements.txt`, its start command to `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, and its health check path to `/health`. To provision the first teacher, run `python -m app.manage_users --email ADMIN_EMAIL --role admin` from `backend` on a trusted computer with `DATABASE_ADMIN_URL` set. Keep the owner connection URL off the hosted API. Configure provider-level rate limiting for sign-in and self-registration.
4. Set `API_ORIGIN` in `wrangler.jsonc` to the hosted API's HTTPS origin, with no path. Set `VITE_API_BASE_URL=/api` for the build. If using the optional Neon Function, set `VITE_NEON_SERVICE_URL` and the Worker's `NEON_SERVICE_ORIGIN` to its HTTPS origin.
5. Deploy the static UI:

   ```powershell
   npx wrangler login
   npm.cmd run deploy
   ```

   The deploy command checks that you configured a hosted API origin and a same-origin frontend build. Confirm the Cloudflare origin is listed in the API's `APP_ORIGINS`. Check that the public site's `/api/health` returns HTTP 200. If it reports incomplete database migrations, apply the missing migration before testing. Test both sign-in screens, student self-registration, face enrollment, student check-in at the coaching centre, opening the saved daily capture as student and teacher, leave review, and calendar dates with test data before real use.

Local SQLite accounts, face enrollments, and attendance do not automatically appear on the hosted site. Keep the local databases and their encryption keys, and handle any transfer as a separate, verified migration.

## Security and privacy

- The browser communicates only with the Python API using an eight-hour bearer token held in the current browser tab's session storage. The API checks the active account and role against PostgreSQL on each authenticated request. Passwords are hashed with Argon2; invalid logins use a generic response.
- The database connection, JWT signing key, and biometric encryption key are API-side secrets; never put them in `VITE_` variables or browser code. Do not expose PostgreSQL publicly; restrict network access to the API host where possible.
- The API stores pending registration details and password hashes until a teacher approves or declines. PostgreSQL stores participant names, IDs, attendance, consent time/version, encrypted face descriptors, encrypted optional profile photos, and one encrypted photo per successful face check-in. Removing an attendance record also removes its capture. Live video is not stored. Cloud provider systems may retain service logs and backups according to their terms.
- Face enrollment is optional. Obtain institutional approval and informed, explicit consent; define an approved retention and backup-deletion policy before collecting real biometric data. Pending registration requests retain student details and a password hash until approved or declined. Students can remove their own face template; deletion removes data from the live database, but cannot guarantee immediate forensic deletion from provider backups.
- Face matching has no liveness detection and is not proof of identity. Provide a non-biometric alternative and confirm identity when needed. This prototype does not implement automated biometric key rotation or distributed login throttling; configure provider-level API rate limiting and protect the administrator account before production.
- Use HTTPS for the API and frontend, strong unique passwords, encrypted backups, a secure key backup, and prompt account deactivation when staff leave. Review applicable privacy requirements, provider terms, and billing before using real participant data.

## Validation

From `backend/`, run `python -m pytest`. From the repository root, run `npm.cmd run build` and `npx.cmd wrangler deploy --dry-run`. Database integration and deployed camera/CORS behavior require configured services and should be tested before launch.

## Model assets

The browser uses [`@vladmandic/face-api`](https://github.com/vladmandic/face-api) version 1.7.15 and locally bundled tiny face detector, 68-point landmark, and face recognition model assets. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for license/source details.
