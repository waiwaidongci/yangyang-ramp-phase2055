-- Corrections and supplementary observations create a new immutable version of a
-- batch instead of being rejected or merged. Runs keep binding the snapshot they
-- were submitted against; stale unreviewed runs move to the terminal 'superseded'
-- state and are recomputed against the new head version.

ALTER TABLE datasets ADD COLUMN version integer;
UPDATE datasets SET version = 1 WHERE version IS NULL;
ALTER TABLE datasets ALTER COLUMN version SET NOT NULL;
ALTER TABLE datasets DROP CONSTRAINT datasets_name_key;
ALTER TABLE datasets ADD CONSTRAINT datasets_name_version_key UNIQUE (name, version);

-- Rebuild the run state checks with explicit names so the new terminal state and
-- the report a suspended run may retain are both representable.
DO $$
DECLARE constraint_row record;
BEGIN
    FOR constraint_row IN
        SELECT conname FROM pg_constraint WHERE conrelid = 'runs'::regclass AND contype = 'c'
    LOOP
        EXECUTE format('ALTER TABLE runs DROP CONSTRAINT %I', constraint_row.conname);
    END LOOP;
END $$;

ALTER TABLE runs ADD CONSTRAINT runs_state_check
    CHECK (state IN ('queued','running','succeeded','failed','superseded'));
ALTER TABLE runs ADD CONSTRAINT runs_lease_check
    CHECK ((state='running') = (lease_until IS NOT NULL AND claim_token IS NOT NULL));
ALTER TABLE runs ADD CONSTRAINT runs_report_presence_check
    CHECK (state <> 'succeeded' OR report IS NOT NULL);
ALTER TABLE runs ADD CONSTRAINT runs_report_absence_check
    CHECK (state NOT IN ('queued','running','failed') OR report IS NULL);
ALTER TABLE runs ADD CONSTRAINT runs_failure_check
    CHECK ((state='failed') = (failure IS NOT NULL));
ALTER TABLE runs ADD CONSTRAINT runs_finished_check
    CHECK ((state IN ('succeeded','failed','superseded')) = (finished_at IS NOT NULL));
