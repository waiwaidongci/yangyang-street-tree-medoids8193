-- Shared confirmation clock: work reports and calibration corrections both draw from it,
-- so two concurrent confirmations have one deterministic precedence.
CREATE SEQUENCE cleanout_action_seq;

CREATE TABLE calibration_corrections (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    gauge_id text NOT NULL,
    previous_offset_mm numeric NOT NULL CHECK (previous_offset_mm BETWEEN -80 AND 80),
    corrected_offset_mm numeric NOT NULL CHECK (corrected_offset_mm BETWEEN -80 AND 80),
    note text NOT NULL CHECK (char_length(note) BETWEEN 4 AND 400),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','confirmed','superseded')),
    recorded_by uuid NOT NULL REFERENCES users(id),
    confirmed_by uuid REFERENCES users(id),
    action_seq bigint UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    confirmed_at timestamptz,
    CHECK ((state='pending') = (confirmed_by IS NULL AND confirmed_at IS NULL)),
    CHECK ((state<>'pending') = (action_seq IS NOT NULL))
);
CREATE INDEX corrections_dataset ON calibration_corrections (dataset_id, gauge_id, action_seq DESC);

-- One recomputation of one rain-event run against the latest calibration pins.
CREATE TABLE calibration_impacts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    correction_id uuid NOT NULL REFERENCES calibration_corrections(id),
    run_id uuid NOT NULL REFERENCES runs(id),
    action_seq bigint NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('resumed','paused')),
    gate_eligible boolean NOT NULL,
    report jsonb,
    detail jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (correction_id, run_id)
);
CREATE INDEX impacts_latest ON calibration_impacts (run_id, action_seq DESC, id DESC);

CREATE TABLE cleanout_orders (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    basin_id text NOT NULL,
    street_segment text NOT NULL,
    chainage_m numeric NOT NULL,
    basin_profile text NOT NULL,
    reference_basin_id text NOT NULL,
    -- Open-order evidence: worst scenario, per-scenario distances, gate and calibration pins.
    basis jsonb NOT NULL,
    planned_quantity numeric NOT NULL DEFAULT 1 CHECK (planned_quantity >= 0),
    settled_quantity numeric NOT NULL DEFAULT 0 CHECK (settled_quantity >= 0),
    settleable_quantity numeric NOT NULL DEFAULT 0 CHECK (settleable_quantity >= 0),
    state text NOT NULL DEFAULT 'ordered'
        CHECK (state IN ('ordered','paused','resumed','settled')),
    pause_reason text,
    last_correction_id uuid REFERENCES calibration_corrections(id),
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, basin_id)
);

CREATE TABLE cleanout_confirmations (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES cleanout_orders(id),
    quantity numeric NOT NULL CHECK (quantity > 0),
    note text,
    confirmed_by uuid NOT NULL REFERENCES users(id),
    -- Confirmation order IS settlement order; unique sequence makes ties impossible.
    action_seq bigint NOT NULL UNIQUE DEFAULT nextval('cleanout_action_seq'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX confirmations_order ON cleanout_confirmations (order_id, action_seq);

CREATE TABLE cleanout_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id uuid REFERENCES cleanout_orders(id),
    run_id uuid NOT NULL REFERENCES runs(id),
    action text NOT NULL,
    state text NOT NULL,
    detail jsonb NOT NULL,
    actor_id uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_run ON cleanout_events (run_id, id DESC);

CREATE INDEX orders_open ON cleanout_orders (run_id, state)
    WHERE state IN ('ordered','paused','resumed');
