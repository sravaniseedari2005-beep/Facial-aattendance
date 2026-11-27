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
