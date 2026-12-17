CREATE SCHEMA matching;

-- A customer keeps the same id for as long as possible, also when more orders arrive.
CREATE TABLE matching.customers (
    customer_id uuid PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now(),
    merged_into uuid REFERENCES matching.customers
);
COMMENT ON COLUMN matching.customers.merged_into IS
    'Set when two customers turned out to be the same person. Old ids can still be followed.';

CREATE TABLE matching.customer_orders (
    order_key   text PRIMARY KEY,
    customer_id uuid NOT NULL REFERENCES matching.customers
);

-- Questions for a person. Replaced on every run.
CREATE TABLE matching.review (
    order_a     text NOT NULL,
    order_b     text NOT NULL,
    probability numeric(4, 3) NOT NULL,
    reason      text NOT NULL,
    PRIMARY KEY (order_a, order_b)
);

-- The answers. They are about orders, which never change name, so they stay valid.
CREATE TABLE matching.decisions (
    order_a    text NOT NULL,
    order_b    text NOT NULL,
    is_same    boolean NOT NULL,
    decided_by text NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (order_a, order_b),
    CHECK (order_a < order_b)
);
