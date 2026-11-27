CREATE TABLE public.training_calendar (
  day date PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('working', 'holiday')),
  label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 100)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.training_calendar TO aarohan_api;
