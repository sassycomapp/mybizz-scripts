-- The lock of the PDLF ledger: a task starts only with its job sheet, a task closes only after the QC has passed it, and a
-- step closes only when its tasks are closed. Run once by the developer, through install-pdlf-lock.sh, as the postgres superuser.
-- The whole script runs as one transaction: it applies completely or not at all. It may be run again without harm.
--
-- After this script:
--   tasks           one row for each task of a step. pdlf_agent reads it and cannot write it.
--   pdlf_checker    the user of pdlf-task.py, which records a pass only from evidence and only for the QC.
--   pdlf_developer  may release a task by hand, with the reason (pdlf-release.sh).
--   steps           a row closes (complete or skipped) only when every task of the step is complete. The entry points,
--                   Steps 02 to 10, are David's own answers and have no task.

BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pdlf_checker') THEN CREATE ROLE pdlf_checker LOGIN; END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.tasks (
  id             serial PRIMARY KEY,
  project_slug   text NOT NULL REFERENCES public.projects(slug),
  run            text NOT NULL,
  step_number    text NOT NULL,
  ticket         text NOT NULL DEFAULT '',
  task_no        smallint NOT NULL CHECK (task_no > 0),
  title          text NOT NULL,
  status         text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'complete', 'superseded')),
  sheet          text,
  sheet_hash     text,
  session        text,
  started_at     timestamptz,
  evidence_at    timestamptz,
  evidence_hash  text,
  qc_at          timestamptz,
  qc_by          text,
  qc_hash        text,
  completed_at   timestamptz,
  released_at    timestamptz,
  release_reason text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
-- One pass, the QC's. The columns of any other pass are removed, unless a task that still counts holds one.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'tasks' AND column_name = 'method_at') THEN
    IF EXISTS (SELECT 1 FROM public.tasks WHERE status <> 'superseded' AND (method_at IS NOT NULL OR quality_at IS NOT NULL)) THEN
      RAISE EXCEPTION 'LOCK: a task that still counts holds a pass that is not the QC''s; nothing was changed';
    END IF;
    ALTER TABLE public.tasks DROP COLUMN method_at, DROP COLUMN method_by, DROP COLUMN method_hash,
                             DROP COLUMN quality_at, DROP COLUMN quality_by, DROP COLUMN quality_hash;
  END IF;
END $$;
ALTER TABLE public.tasks ADD COLUMN IF NOT EXISTS qc_at timestamptz, ADD COLUMN IF NOT EXISTS qc_by text, ADD COLUMN IF NOT EXISTS qc_hash text;
CREATE UNIQUE INDEX IF NOT EXISTS tasks_one_live ON public.tasks (project_slug, run, step_number, ticket, task_no)
  WHERE status <> 'superseded';
ALTER TABLE public.tasks OWNER TO pdlf_owner;

CREATE OR REPLACE FUNCTION public.tasks_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  what text := format('Step %s of %s, run %s%s, task %s', NEW.step_number, NEW.project_slug, NEW.run,
                      CASE WHEN NEW.ticket <> '' THEN ', ticket ' || NEW.ticket ELSE '' END, NEW.task_no);
  open_count integer;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'pending' OR NEW.evidence_at IS NOT NULL OR NEW.qc_at IS NOT NULL OR NEW.released_at IS NOT NULL THEN
      RAISE EXCEPTION 'LOCK: % must begin as pending, without a pass', what;
    END IF;
    RETURN NEW;
  END IF;
  IF OLD.status IN ('complete', 'superseded') AND NEW.status <> 'superseded' THEN
    RAISE EXCEPTION 'LOCK: % is closed and cannot be changed', what;
  END IF;
  IF (NEW.project_slug, NEW.run, NEW.step_number, NEW.ticket, NEW.task_no)
     IS DISTINCT FROM (OLD.project_slug, OLD.run, OLD.step_number, OLD.ticket, OLD.task_no) THEN
    RAISE EXCEPTION 'LOCK: % cannot become another task', what;
  END IF;
  IF (NEW.released_at IS DISTINCT FROM OLD.released_at OR NEW.release_reason IS DISTINCT FROM OLD.release_reason)
     AND session_user <> 'pdlf_developer' THEN
    RAISE EXCEPTION 'LOCK: only David releases a task by hand';
  END IF;
  IF NEW.sheet_hash IS DISTINCT FROM OLD.sheet_hash THEN      -- a new job sheet: the evidence and the pass are asked again
    NEW.evidence_at := NULL; NEW.qc_at := NULL;
  END IF;
  IF NEW.status = 'in_progress' AND (NEW.sheet IS NULL OR NEW.sheet_hash IS NULL) THEN
    RAISE EXCEPTION 'LOCK: % has no job sheet and cannot start', what;
  END IF;
  IF NEW.status = 'in_progress' AND (NEW.session IS NULL OR NEW.started_at IS NULL) THEN
    RAISE EXCEPTION 'LOCK: % cannot start without its session', what;
  END IF;
  IF NEW.status = 'complete' AND OLD.status <> 'complete' THEN
    IF OLD.status <> 'in_progress' THEN
      RAISE EXCEPTION 'LOCK: % was not started and cannot close', what;
    END IF;
    IF NEW.released_at IS NULL THEN
      IF NEW.evidence_at IS NULL OR NEW.evidence_at < NEW.started_at THEN
        RAISE EXCEPTION 'LOCK: % has no pass of the evidence check', what;
      END IF;
      IF NEW.qc_at IS NULL OR NEW.qc_by IS NULL OR NEW.qc_at < NEW.started_at THEN
        RAISE EXCEPTION 'LOCK: % has no pass of the QC', what;
      END IF;
      IF NEW.qc_by = NEW.session THEN
        RAISE EXCEPTION 'LOCK: % was passed by the agent that did it', what;
      END IF;
      IF NEW.evidence_hash IS NULL OR NEW.evidence_hash IS DISTINCT FROM NEW.qc_hash THEN
        RAISE EXCEPTION 'LOCK: % changed after the pass; the changed work is inspected again', what;
      END IF;
      SELECT count(*) INTO open_count FROM triage_findings t JOIN steps s ON s.id = t.step_id
       WHERE s.project_slug = NEW.project_slug AND s.run = NEW.run AND s.ticket = NEW.ticket
         AND (s.step_number = NEW.step_number OR NEW.ticket <> '')
         AND t.resolved_at IS NULL AND t.triage_label NOT IN ('wontfix', 'clear', 'ready-for-human');
      IF open_count > 0 THEN
        RAISE EXCEPTION 'LOCK: % has % open finding(s)', what, open_count;
      END IF;
    END IF;
    NEW.completed_at := now();
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.steps_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  loop_step boolean := NEW.ticket <> '' AND NEW.step_number <> '39';
  key_step  text := CASE WHEN loop_step THEN '39' ELSE NEW.step_number END;
  what text := format('Step %s of %s, run %s%s', NEW.step_number, NEW.project_slug, NEW.run,
                      CASE WHEN NEW.ticket <> '' THEN ', ticket ' || NEW.ticket ELSE '' END);
  every integer;
  ready integer;
BEGIN
  IF NEW.status NOT IN ('complete', 'skipped') OR NEW.step_number ~ '^(0[2-9]|10)$' THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND OLD.status IN ('complete', 'skipped')
     AND (NEW.project_slug, NEW.step_number, NEW.ticket) IS NOT DISTINCT FROM (OLD.project_slug, OLD.step_number, OLD.ticket)
     AND (NEW.run = OLD.run OR NEW.run LIKE '%-retired-%') THEN RETURN NEW; END IF;
  SELECT count(*), count(*) FILTER (WHERE status = 'complete' OR (loop_step AND status = 'in_progress')) INTO every, ready
    FROM tasks WHERE project_slug = NEW.project_slug AND run = NEW.run AND step_number = key_step
     AND ticket = NEW.ticket AND status <> 'superseded';
  IF every = 0 THEN
    RAISE EXCEPTION 'LOCK: % has no task map and cannot close', what;
  END IF;
  IF ready < every THEN
    RAISE EXCEPTION 'LOCK: % has % task(s) that are not closed', what, every - ready;
  END IF;
  RETURN NEW;
END $$;

-- A step that is opened again, retired or removed needs its tasks done again: the old passes no longer count.
CREATE OR REPLACE FUNCTION public.steps_reopened() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NOT ((OLD.status IN ('complete', 'skipped') AND NEW.status NOT IN ('complete', 'skipped'))
            OR (NEW.project_slug, NEW.run, NEW.step_number, NEW.ticket)
               IS DISTINCT FROM (OLD.project_slug, OLD.run, OLD.step_number, OLD.ticket)) THEN RETURN NULL; END IF;
  END IF;
  UPDATE tasks SET status = 'superseded' WHERE project_slug = OLD.project_slug AND run = OLD.run
     AND step_number = OLD.step_number AND ticket = OLD.ticket AND status <> 'superseded';
  RETURN NULL;
END $$;

ALTER FUNCTION public.tasks_guard() OWNER TO pdlf_owner;
ALTER FUNCTION public.steps_guard() OWNER TO pdlf_owner;
ALTER FUNCTION public.steps_reopened() OWNER TO pdlf_owner;

DROP TRIGGER IF EXISTS tasks_guard ON public.tasks;
CREATE TRIGGER tasks_guard BEFORE INSERT OR UPDATE ON public.tasks FOR EACH ROW EXECUTE FUNCTION public.tasks_guard();
DROP TRIGGER IF EXISTS steps_guard ON public.steps;
CREATE TRIGGER steps_guard BEFORE INSERT OR UPDATE ON public.steps FOR EACH ROW EXECUTE FUNCTION public.steps_guard();
DROP TRIGGER IF EXISTS steps_reopened ON public.steps;
CREATE TRIGGER steps_reopened AFTER UPDATE OR DELETE ON public.steps FOR EACH ROW EXECUTE FUNCTION public.steps_reopened();

REVOKE ALL ON public.tasks FROM PUBLIC, pdlf_agent;
GRANT SELECT ON public.tasks TO pdlf_agent, pdlf_developer, pdlf_checker;
GRANT SELECT ON SEQUENCE public.tasks_id_seq TO pdlf_agent;          -- the weekly backup reads it
GRANT CONNECT ON DATABASE pdlf TO pdlf_checker;
-- The database belongs to pdlf_agent; its schema does not, or an agent could remove a table.
ALTER SCHEMA public OWNER TO pdlf_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, pdlf_agent;
GRANT USAGE ON SCHEMA public TO pdlf_agent, pdlf_developer, pdlf_checker;
GRANT INSERT, UPDATE ON public.tasks TO pdlf_checker;
GRANT USAGE, SELECT ON SEQUENCE public.tasks_id_seq TO pdlf_checker;
GRANT SELECT ON public.projects, public.steps, public.triage_findings TO pdlf_checker;
GRANT UPDATE (released_at, release_reason, status) ON public.tasks TO pdlf_developer;

COMMIT;
