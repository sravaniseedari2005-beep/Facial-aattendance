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
