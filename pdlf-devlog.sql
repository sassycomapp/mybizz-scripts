-- Reads one project's state from the PDLF ledger into {slug}-project-library\temp\devlog.json, for pdlf-devlog.py.
-- Read-only. Run through pdlf-sql.sh, which sets the variable slug first:
--   bash /mnt/c/mybizz/scripts/pdlf-sql.sh '\set slug {slug} \\ \i C:/mybizz/scripts/pdlf-devlog.sql'
\set out 'C:/dev/dev-' :slug '/' :slug '-project-library/temp/devlog.json'
\o :out
WITH live AS (
  SELECT * FROM steps WHERE project_slug = :'slug' AND run NOT LIKE '%-retired-%'
), row_state AS (
  SELECT l.id, l.run, l.step_number, l.status,
    EXISTS (SELECT 1 FROM gates g WHERE g.step_id = l.id AND g.passed AND g.reopened_at IS NULL) AS gate_open,
    EXISTS (SELECT 1 FROM gates g WHERE g.step_id = l.id AND g.reopened_at IS NOT NULL) AS gate_reopened,
    (SELECT count(*) FROM triage_findings t WHERE t.step_id = l.id AND t.triage_label <> 'wontfix' AND t.resolved_at IS NULL)
    + (SELECT count(*) FROM deviations d WHERE d.step_id = l.id AND d.decided_at IS NULL) AS issues
  FROM live l
), per_step AS (
  SELECT run, step_number, count(*) AS rows,
    count(*) FILTER (WHERE status = 'complete') AS complete,
    count(*) FILTER (WHERE status = 'skipped') AS skipped,
    count(*) FILTER (WHERE status = 'in_progress') AS in_progress,
    count(*) FILTER (WHERE status = 'blocked') AS blocked,
    count(*) FILTER (WHERE status = 'pending') AS pending,
    count(*) FILTER (WHERE gate_open) AS gates_passed,
    count(*) FILTER (WHERE gate_reopened AND NOT gate_open) AS gates_reopened,
    sum(issues) AS issues
  FROM row_state GROUP BY run, step_number
)
SELECT json_build_object(
  'slug', :'slug',
  'read_at', extract(epoch FROM now()),
  'project_name', (SELECT project_name FROM projects WHERE slug = :'slug'),
  'entries', (SELECT coalesce(json_agg(json_build_object('run', run, 'step', step_number, 'app_number', app_number,
                'record', inputs_used) ORDER BY id), '[]'::json) FROM live WHERE step_number ~ '^(0[2-9]|10)$'),
  'steps', (SELECT coalesce(json_agg(per_step), '[]'::json) FROM per_step),
  'tickets', (SELECT coalesce(json_agg(x), '[]'::json) FROM (
      SELECT l.run, l.ticket,
        json_object_agg(l.step_number, l.status) AS steps,
        bool_or(l.step_number = '39' AND r.gate_open) AS passed,
        bool_or(l.step_number = '39' AND l.status = 'in_progress'
                AND coalesce(l.notes_for_next_session, '') ILIKE 'Ready for the group review%') AS ready
      FROM live l JOIN row_state r ON r.id = l.id WHERE l.ticket <> '' GROUP BY l.run, l.ticket) x),
  'waiting', (SELECT coalesce(json_agg(json_build_object('run', run, 'step', step_number, 'ticket', ticket,
                'status', status, 'notes', notes_for_next_session, 'blockers', blockers) ORDER BY id), '[]'::json)
              FROM live WHERE status = 'blocked'
                OR (status IN ('in_progress', 'pending') AND notes_for_next_session ILIKE 'Waiting for David%'))
);
\o
\echo ledger read for the devlog
