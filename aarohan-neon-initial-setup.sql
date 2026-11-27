-- Install the Aarohan schema on a fresh PostgreSQL database as its owner.
BEGIN;

DO $setup$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM unnest(ARRAY[
      'app_users', 'participants', 'face_templates', 'attendance_records',
      'student_registration_requests', 'profile_photos',
      'student_leave_requests', 'training_calendar'
    ]) AS tables(name)
    WHERE to_regclass('public.' || name) IS NOT NULL
  ) THEN
    RAISE EXCEPTION 'An Aarohan table already exists. This file is for a fresh database. Inspect the existing schema before continuing.';
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aarohan_api') THEN
    CREATE ROLE aarohan_api LOGIN;
  END IF;
END
$setup$;

-- 001_initial.sql
CREATE TABLE public.app_users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('admin', 'kiosk')),
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.participants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  participant_code text NOT NULL,
  name text NOT NULL,
  consented_at timestamptz NOT NULL,
  consented_by uuid NOT NULL REFERENCES public.app_users(id),
  consent_version text NOT NULL,
  enrolled_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX participants_code_case_insensitive_unique
  ON public.participants (lower(participant_code));

CREATE TABLE public.face_templates (
  participant_id uuid PRIMARY KEY REFERENCES public.participants(id) ON DELETE CASCADE,
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL CHECK (octet_length(nonce) = 12),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.attendance_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  participant_id uuid NOT NULL REFERENCES public.participants(id) ON DELETE CASCADE,
  attendance_date date NOT NULL,
  checked_in_at timestamptz NOT NULL DEFAULT now(),
  method text NOT NULL CHECK (method IN ('face', 'manual')),
  recorded_by uuid NOT NULL REFERENCES public.app_users(id),
  UNIQUE (participant_id, attendance_date)
);

CREATE INDEX attendance_records_date_idx
  ON public.attendance_records (attendance_date, checked_in_at DESC);

-- 002_runtime_role_grants.sql
GRANT USAGE ON SCHEMA public TO aarohan_api;

GRANT SELECT ON public.app_users TO aarohan_api;
GRANT SELECT, INSERT, DELETE ON public.participants TO aarohan_api;
GRANT SELECT, INSERT, DELETE ON public.face_templates TO aarohan_api;
GRANT SELECT, INSERT, DELETE ON public.attendance_records TO aarohan_api;

-- 003_student_registration.sql
ALTER TABLE public.app_users
  DROP CONSTRAINT app_users_role_check;

ALTER TABLE public.app_users
  ADD CONSTRAINT app_users_role_check CHECK (role IN ('admin', 'kiosk', 'student'));

ALTER TABLE public.participants
  ALTER COLUMN consented_at DROP NOT NULL,
  ALTER COLUMN consented_by DROP NOT NULL,
  ALTER COLUMN consent_version DROP NOT NULL,
  ADD COLUMN app_user_id uuid UNIQUE REFERENCES public.app_users(id) ON DELETE CASCADE;

CREATE TABLE public.student_registration_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE,
  participant_code text NOT NULL,
  name text NOT NULL,
  password_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX student_registration_code_case_insensitive_unique
  ON public.student_registration_requests (lower(participant_code));

CREATE INDEX student_registration_requests_created_idx
  ON public.student_registration_requests (created_at);

GRANT INSERT ON public.app_users TO aarohan_api;
GRANT UPDATE ON public.app_users TO aarohan_api;
GRANT UPDATE ON public.participants TO aarohan_api;
GRANT UPDATE ON public.face_templates TO aarohan_api;
GRANT SELECT, INSERT, DELETE ON public.student_registration_requests TO aarohan_api;

-- 004_student_profiles_and_leave.sql
CREATE TABLE public.profile_photos (
  participant_id uuid PRIMARY KEY REFERENCES public.participants(id) ON DELETE CASCADE,
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL CHECK (octet_length(nonce) = 12),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.student_leave_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  participant_id uuid NOT NULL REFERENCES public.participants(id) ON DELETE CASCADE,
  leave_type text NOT NULL CHECK (
    leave_type IN ('Sick leave', 'Personal leave', 'Family responsibility', 'Other')
  ),
  start_date date NOT NULL,
  end_date date NOT NULL,
  note text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
  created_at timestamptz NOT NULL DEFAULT now(),
  reviewed_at timestamptz,
  reviewed_by uuid REFERENCES public.app_users(id),
  CHECK (end_date >= start_date)
);

CREATE INDEX student_leave_requests_status_start_idx
  ON public.student_leave_requests (status, start_date);
CREATE INDEX student_leave_requests_participant_created_idx
  ON public.student_leave_requests (participant_id, created_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.profile_photos TO aarohan_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.student_leave_requests TO aarohan_api;

-- 005_training_calendar.sql
CREATE TABLE public.training_calendar (
  day date PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('working', 'holiday')),
  label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 100)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.training_calendar TO aarohan_api;

-- 006_attendance_capture.sql
ALTER TABLE public.attendance_records
  ADD COLUMN capture_ciphertext bytea,
  ADD COLUMN capture_nonce bytea,
  ADD CONSTRAINT attendance_capture_pair CHECK (
    (capture_ciphertext IS NULL AND capture_nonce IS NULL)
    OR (capture_ciphertext IS NOT NULL AND capture_nonce IS NOT NULL AND octet_length(capture_nonce) = 12)
  );

COMMIT;

SELECT to_regclass('public.training_calendar') AS calendar_table,
       has_table_privilege('aarohan_api', 'public.training_calendar', 'SELECT')
         AS api_can_read_calendar;
