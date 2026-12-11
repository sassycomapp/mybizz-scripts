-- PDLF ledger roles. Run once by the developer as the postgres superuser, on the Windows side:
--   & "C:\Program Files\PostgreSQL\15\bin\psql.exe" -h 127.0.0.1 -p 5433 -U postgres -d pdlf -v ON_ERROR_STOP=1 -f "C:\mybizz\scripts\pdlf-ledger-roles.sql"
-- Then set the pdlf_developer password (kept only in the password manager, never in pgpass.conf):
--   & "C:\Program Files\PostgreSQL\15\bin\psql.exe" -h 127.0.0.1 -p 5433 -U postgres -d pdlf -c "\password pdlf_developer"
--
-- After this script:
--   pdlf_owner      owns every ledger table; cannot sign in.
--   pdlf_agent      the agents' user: reads every table, writes every table except gates.
--   pdlf_developer  the developer's user, used only by pdlf-gate.sh: reads steps and projects, writes gates.
-- The whole script runs as one transaction: it applies completely or not at all.

BEGIN;

CREATE ROLE pdlf_owner NOLOGIN;
CREATE ROLE pdlf_developer LOGIN;

ALTER TABLE public.projects        OWNER TO pdlf_owner;
ALTER TABLE public.steps           OWNER TO pdlf_owner;
ALTER TABLE public.gates           OWNER TO pdlf_owner;
ALTER TABLE public.deviations      OWNER TO pdlf_owner;
ALTER TABLE public.bft_records     OWNER TO pdlf_owner;
ALTER TABLE public.isc             OWNER TO pdlf_owner;
ALTER TABLE public.triage_findings OWNER TO pdlf_owner;

ALTER TABLE public.gates
  ADD COLUMN reopened_at   timestamptz,
  ADD COLUMN reopen_reason text;

GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.projects, public.steps, public.deviations, public.bft_records, public.isc, public.triage_findings
  TO pdlf_agent;
GRANT SELECT ON public.gates TO pdlf_agent;
GRANT USAGE, SELECT
  ON SEQUENCE public.steps_id_seq, public.deviations_id_seq, public.bft_records_id_seq,
              public.isc_id_seq, public.triage_findings_id_seq
  TO pdlf_agent;
-- Read-only on the gates counter, so the weekly backup (pg_dump as pdlf_agent) can read it.
GRANT SELECT ON SEQUENCE public.gates_id_seq TO pdlf_agent;

GRANT CONNECT ON DATABASE pdlf TO pdlf_developer;
GRANT USAGE ON SCHEMA public TO pdlf_developer;
GRANT SELECT ON public.projects, public.steps TO pdlf_developer;
GRANT SELECT, INSERT, UPDATE ON public.gates TO pdlf_developer;
GRANT USAGE, SELECT ON SEQUENCE public.gates_id_seq TO pdlf_developer;

COMMIT;
