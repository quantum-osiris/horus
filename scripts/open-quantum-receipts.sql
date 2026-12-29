-- SPDX-License-Identifier: Apache-2.0
-- Apply once as the migration owner on the selected Neon branch.
-- Grant horus_oq_writer to a separate restricted application login via GRANT.
-- The login must not own the schema or be a member of an owner/admin role.
BEGIN;
CREATE ROLE horus_oq_writer NOLOGIN;
CREATE SCHEMA horus_oq;
REVOKE ALL ON SCHEMA horus_oq FROM PUBLIC;

CREATE TABLE horus_oq.receipts (
    receipt_sha256 text PRIMARY KEY,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event jsonb NOT NULL
);
REVOKE ALL ON horus_oq.receipts FROM PUBLIC, horus_oq_writer;

-- One approval and one initial outcome. Only UNKNOWN may gain one linked reconciliation.
CREATE UNIQUE INDEX receipt_once ON horus_oq.receipts
    ((event->>'requestId'), (CASE WHEN event->>'stage' = 'APPROVED' THEN 0
        WHEN event->>'stage' = 'RECONCILED' THEN 2 ELSE 1 END));

CREATE FUNCTION horus_oq.append_receipt(e jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    uuid_pattern constant text := '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$';
    digests constant text[] := ARRAY['approvedBySha256','sourceSha256','qasmSha256','quoteSha256'];
    keys constant text[] := digests || ARRAY[
        'schema','requestId','stage','backend','shots','credits','createdAt','parentSha256','jobId'
    ];
    outcome_keys constant text[] := ARRAY['stage','createdAt','parentSha256','jobId'];
    digest text;
BEGIN
    -- Only flat, ASCII metadata. No source, QASM, token, URL, provider response or error text.
    IF (jsonb_typeof(e) = 'object' AND e ?& keys AND e - keys = '{}'::jsonb
        AND e->>'schema' = 'horus.open-quantum/1'
        AND e->>'requestId' ~ uuid_pattern
        AND NOT EXISTS (SELECT FROM unnest(digests) k
                        WHERE jsonb_typeof(e->k) <> 'string' OR e->>k !~ '^[a-f0-9]{64}$')
        AND jsonb_typeof(e->'backend') = 'string' AND e->>'backend' ~ uuid_pattern
        AND NOT EXISTS (SELECT FROM unnest(ARRAY['shots','credits','createdAt']) k
                        WHERE jsonb_typeof(e->k) <> 'number' OR e->>k !~ '^[0-9]+$'
                            OR (e->>k)::bigint > 9007199254740991)
        AND (e->>'shots')::bigint BETWEEN 1 AND 4096
    ) IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid receipt';
    END IF;

    IF e->>'stage' = 'APPROVED' THEN
        IF e->'parentSha256' <> 'null' OR e->'jobId' <> 'null' THEN
            RAISE EXCEPTION 'Invalid approval';
        END IF;
    ELSE
        IF ((e->>'stage' IN ('SUBMITTED','RECONCILED') AND jsonb_typeof(e->'jobId') = 'string'
                AND e->>'jobId' ~ uuid_pattern)
            OR (e->>'stage' = 'UNKNOWN' AND e->'jobId' = 'null')) IS NOT TRUE
            OR jsonb_typeof(e->'parentSha256') <> 'string'
            OR NOT EXISTS (
                SELECT FROM horus_oq.receipts
                WHERE receipt_sha256 = e->>'parentSha256' AND event->>'stage' =
                    CASE WHEN e->>'stage' = 'RECONCILED' THEN 'UNKNOWN' ELSE 'APPROVED' END
                    AND event - outcome_keys = e - outcome_keys
                    AND (event->>'createdAt')::bigint <= (e->>'createdAt')::bigint
            ) THEN
            RAISE EXCEPTION 'Invalid outcome or missing approval';
        END IF;
    END IF;

    -- This restricted scalar subset has the same byte representation as RFC 8785.
    SELECT encode(sha256(convert_to('{' || string_agg(to_json(key)::text || ':' || value::text,
            ',' ORDER BY key COLLATE "C") || '}', 'UTF8')), 'hex') INTO digest
    FROM jsonb_each(e);
    INSERT INTO horus_oq.receipts(receipt_sha256, event) VALUES (digest, e)
        ON CONFLICT (receipt_sha256) DO NOTHING;
    -- A lost COMMIT acknowledgement may only be recovered for the same terminal event.
    -- An approval retry must always fail, even when every byte is identical.
    IF NOT FOUND AND (e->>'stage' = 'APPROVED' OR NOT EXISTS (
        SELECT FROM horus_oq.receipts WHERE receipt_sha256 = digest AND event = e
    )) THEN
        RAISE EXCEPTION 'Duplicate receipt';
    END IF;
    RETURN digest;
END;
$$;
REVOKE ALL ON FUNCTION horus_oq.append_receipt(jsonb) FROM PUBLIC;
GRANT USAGE ON SCHEMA horus_oq TO horus_oq_writer;
GRANT EXECUTE ON FUNCTION horus_oq.append_receipt(jsonb) TO horus_oq_writer;
COMMIT;
