-- Phase F: Idempotent HORUS experiment tracking schema for ephemeral Neon branch checks.
-- Compatible with PostgreSQL (Neon) and SQLite 3.35+ verification harnesses.

CREATE TABLE IF NOT EXISTS horus_experiment_manifests (
    manifest_id TEXT PRIMARY KEY,
    manifest_sha256 TEXT NOT NULL UNIQUE,
    source_hash TEXT NOT NULL,
    compiler_revision TEXT NOT NULL,
    circuit_hash TEXT NOT NULL,
    backend TEXT NOT NULL,
    shots INTEGER NOT NULL CHECK (shots >= 0),
    seed INTEGER,
    tier TEXT NOT NULL CHECK (
        tier IN ('THEORETICAL', 'IDEAL SIM', 'NOISY SIM', 'CLOUD SIM', 'HARDWARE', 'REPLICATED')
    ),
    cost_estimate_cents INTEGER NOT NULL CHECK (cost_estimate_cents >= 0),
    approval_ref TEXT NOT NULL,
    analysis_plan_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS horus_experiment_jobs (
    job_id TEXT PRIMARY KEY,
    manifest_id TEXT NOT NULL REFERENCES horus_experiment_manifests(manifest_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS horus_experiment_results (
    result_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES horus_experiment_jobs(job_id) ON DELETE CASCADE,
    raw_counts_json TEXT NOT NULL,
    raw_counts_sha256 TEXT NOT NULL,
    total_shots INTEGER NOT NULL CHECK (total_shots >= 0),
    top_bitstring TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS horus_signed_receipts (
    receipt_id TEXT PRIMARY KEY,
    manifest_id TEXT NOT NULL REFERENCES horus_experiment_manifests(manifest_id) ON DELETE CASCADE,
    tier TEXT NOT NULL CHECK (
        tier IN ('THEORETICAL', 'IDEAL SIM', 'NOISY SIM', 'CLOUD SIM', 'HARDWARE', 'REPLICATED')
    ),
    payload_sha256 TEXT NOT NULL,
    key_id TEXT NOT NULL,
    signature_hex TEXT NOT NULL,
    verified_at TEXT NOT NULL
);
