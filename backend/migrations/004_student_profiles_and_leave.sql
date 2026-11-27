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
