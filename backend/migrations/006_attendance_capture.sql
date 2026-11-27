ALTER TABLE public.attendance_records
  ADD COLUMN capture_ciphertext bytea,
  ADD COLUMN capture_nonce bytea,
  ADD CONSTRAINT attendance_capture_pair CHECK (
    (capture_ciphertext IS NULL AND capture_nonce IS NULL)
    OR (capture_ciphertext IS NOT NULL AND capture_nonce IS NOT NULL AND octet_length(capture_nonce) = 12)
  );
