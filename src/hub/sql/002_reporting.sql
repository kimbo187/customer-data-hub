-- People who make reports get this role. It can read the analytics schema and nothing else.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hub_analyst') THEN
        CREATE ROLE hub_analyst NOLOGIN;
    END IF;
END
$$;

-- The part of the file register that reports need: which days have arrived.
CREATE VIEW intake.file_status AS
SELECT file_id, source, period, status FROM intake.files;
