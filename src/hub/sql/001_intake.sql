CREATE SCHEMA intake;
CREATE SCHEMA staging;
CREATE SCHEMA vault;

-- One row per delivery, including duplicates and rejected files.
CREATE TABLE intake.files (
    file_id          uuid PRIMARY KEY,
    source           text NOT NULL,
    filename         text NOT NULL,
    period           date,
    sha256           text NOT NULL,
    size_bytes       bigint NOT NULL,
    received_at      timestamptz NOT NULL,
    status           text NOT NULL
        CHECK (status IN ('received', 'loaded', 'rejected', 'superseded', 'duplicate')),
    reason           text,
    raw_key          text,
    raw_deleted_at   timestamptz,
    related_file_id  uuid REFERENCES intake.files,
    contract_version integer,
    new_columns      text[] NOT NULL DEFAULT '{}',
    rows_in          integer,
    rows_accepted    integer,
    rows_rejected    integer,
    rows_duplicate   integer,
    loaded_at        timestamptz,
    -- Every row in a loaded file must be accounted for.
    CONSTRAINT rows_reconcile CHECK (
        status NOT IN ('loaded', 'superseded')
        OR (rows_in IS NOT NULL
            AND rows_in = rows_accepted + rows_rejected + rows_duplicate)
    )
);
COMMENT ON COLUMN intake.files.related_file_id IS
    'duplicate: the first delivery. superseded: the file that replaced this one.';

-- The same content is registered once, and a sales day has one current file per source.
CREATE UNIQUE INDEX one_original ON intake.files (source, sha256) WHERE status <> 'duplicate';
CREATE UNIQUE INDEX one_current_file ON intake.files (source, period) WHERE status = 'loaded';

CREATE TABLE intake.rejected_rows (
    file_id    uuid NOT NULL REFERENCES intake.files,
    row_number integer NOT NULL,
    reasons    text[] NOT NULL,
    content    jsonb,
    PRIMARY KEY (file_id, row_number)
);
COMMENT ON COLUMN intake.rejected_rows.content IS
    'The row as received, without the personal number. Removed together with the raw file.';

CREATE TABLE intake.alerts (
    alert_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind        text NOT NULL CHECK (kind IN ('missing_file', 'rejected_file')),
    source      text NOT NULL,
    period      date,
    file_id     uuid REFERENCES intake.files,
    message     text NOT NULL,
    created_at  timestamptz NOT NULL,
    notified_at timestamptz,
    resolved_at timestamptz
);
CREATE UNIQUE INDEX one_open_missing ON intake.alerts (source, period)
    WHERE kind = 'missing_file' AND resolved_at IS NULL;
CREATE UNIQUE INDEX one_open_rejected ON intake.alerts (file_id)
    WHERE kind = 'rejected_file' AND resolved_at IS NULL;

-- Kept apart from the rest, so access can be limited to the few who need it.
CREATE TABLE vault.personal_numbers (
    customer_token text PRIMARY KEY,
    ciphertext     bytea NOT NULL
);

-- Everything is text on purpose: types are decided in the cleaning step, not while loading.
CREATE TABLE staging.orders (
    file_id        uuid NOT NULL REFERENCES intake.files,
    row_number     integer NOT NULL,
    order_id       text NOT NULL,
    sold_on        text,
    status         text,
    membership     text,
    price          text,
    first_name     text,
    last_name      text,
    full_name      text,
    email          text,
    phone          text,
    postal_code    text,
    seller         text,
    customer_token text,
    PRIMARY KEY (file_id, row_number),
    UNIQUE (file_id, order_id)
);

-- What the next step reads: only files that are current, never superseded ones.
CREATE VIEW staging.current_orders AS
SELECT f.source, f.period, o.*
FROM staging.orders AS o
JOIN intake.files AS f USING (file_id)
WHERE f.status = 'loaded';
