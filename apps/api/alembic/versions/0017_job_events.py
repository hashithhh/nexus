"""Record state changes in the same transaction as the job."""

from alembic import op

revision = "0017_job_events"
down_revision = "0016_usage"
branch_labels = depends_on = None


def upgrade() -> None:
    # Serialize the cutover with writers so the snapshot precedes all live events.
    op.execute("LOCK TABLE jobs IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        CREATE TABLE job_events (
            id bigserial PRIMARY KEY,
            job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
            event varchar(24) NOT NULL,
            state varchar(16) NOT NULL,
            attempt integer NOT NULL,
            error_code varchar(80),
            occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("CREATE INDEX ix_job_events_history ON job_events(job_id, id)")
    op.execute("""
        INSERT INTO job_events(job_id, event, state, attempt, error_code, occurred_at)
        SELECT id, 'snapshot', state, attempts, error_code, updated_at FROM jobs
    """)
    op.execute("""
        CREATE FUNCTION record_job_event() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE action text;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                action := 'submitted';
            ELSIF OLD.state = NEW.state AND OLD.lease IS NOT DISTINCT FROM NEW.lease THEN
                RETURN NULL;
            ELSIF NEW.state = 'running' THEN
                action := CASE WHEN OLD.state = 'running' THEN 'reclaimed' ELSE 'claimed' END;
            ELSIF NEW.state = 'queued' THEN
                action := CASE WHEN OLD.state = 'dead' THEN 'retried' ELSE 'retry_scheduled' END;
            ELSE
                action := NEW.state;
            END IF;
            INSERT INTO job_events(job_id, event, state, attempt, error_code)
            VALUES (NEW.id, action, NEW.state, NEW.attempts,
                CASE WHEN action IN ('dead','retry_scheduled') THEN NEW.error_code END);
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER job_transition AFTER INSERT OR UPDATE OF state, lease ON jobs
        FOR EACH ROW EXECUTE FUNCTION record_job_event()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER job_transition ON jobs")
    op.execute("DROP FUNCTION record_job_event()")
    op.drop_table("job_events")
