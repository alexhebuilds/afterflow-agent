-- TraceWeave competition data cleaning and linking pipeline.
--
-- Target: PostgreSQL 14+
-- Input contract:
--   python scripts/prepare_competition_data.py
-- Output contract:
--   isolated, batch-addressed curated tables and read-only views.
--
-- The SQL intentionally does not parse XLSX. The Python converter owns:
-- header validation, merged-cell expansion, attachment extraction, Unicode
-- normalization, source SHA validation, and JSONL checksums.
--
-- Raw load example (psql; replace paths and SHA):
--
--   INSERT INTO competition_raw.dataset_manifest(dataset_sha256, manifest)
--   SELECT '<source-sha>', pg_read_file('/path/manifest.json')::jsonb;
--
--   CREATE TEMP TABLE load_ticket(payload jsonb);
--   \copy load_ticket(payload) FROM '/path/tickets.jsonl'
--   INSERT INTO competition_raw.ticket(dataset_sha256, payload)
--   SELECT '<source-sha>', payload FROM load_ticket
--   ON CONFLICT DO NOTHING;
--
-- Repeat the temporary-table pattern for order_record, knowledge_record, and
-- dealer_record, then run:
--
--   CALL competition_etl.refresh('<source-sha>');
--
-- pg_read_file is not required in application code. A non-superuser loader
-- should parse manifest.json and INSERT the JSON value as a bound parameter.

BEGIN;

CREATE SCHEMA IF NOT EXISTS competition_raw;
CREATE SCHEMA IF NOT EXISTS competition_curated;
CREATE SCHEMA IF NOT EXISTS competition_etl;

REVOKE ALL ON SCHEMA competition_raw FROM PUBLIC;
REVOKE ALL ON SCHEMA competition_curated FROM PUBLIC;
REVOKE ALL ON SCHEMA competition_etl FROM PUBLIC;

CREATE TABLE IF NOT EXISTS competition_raw.dataset_manifest (
    dataset_sha256 text PRIMARY KEY,
    manifest jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_competition_manifest_sha
        CHECK (dataset_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_competition_manifest_object
        CHECK (jsonb_typeof(manifest) = 'object'),
    CONSTRAINT ck_competition_manifest_source_sha
        CHECK (manifest #>> '{source,sha256}' = dataset_sha256)
);

CREATE TABLE IF NOT EXISTS competition_raw.ticket (
    raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    payload jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_competition_raw_ticket_object
        CHECK (jsonb_typeof(payload) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_competition_raw_ticket
    ON competition_raw.ticket (
        dataset_sha256,
        (payload ->> 'ticket_id')
    );

CREATE TABLE IF NOT EXISTS competition_raw.order_record (
    raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    payload jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_competition_raw_order_object
        CHECK (jsonb_typeof(payload) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_competition_raw_order
    ON competition_raw.order_record (
        dataset_sha256,
        (payload ->> 'order_ref')
    );

CREATE TABLE IF NOT EXISTS competition_raw.knowledge_record (
    raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    payload jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_competition_raw_knowledge_object
        CHECK (jsonb_typeof(payload) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_competition_raw_knowledge
    ON competition_raw.knowledge_record (
        dataset_sha256,
        (payload ->> 'knowledge_id')
    );

CREATE TABLE IF NOT EXISTS competition_raw.dealer_record (
    raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    payload jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_competition_raw_dealer_object
        CHECK (jsonb_typeof(payload) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_competition_raw_dealer
    ON competition_raw.dealer_record (
        dataset_sha256,
        (payload ->> 'dealer_id')
    );

CREATE OR REPLACE FUNCTION competition_etl.clean_text(value text)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN value IS NULL THEN NULL
        WHEN lower(btrim(regexp_replace(value, E'[\\r\\n\\t ]+', ' ', 'g')))
             IN ('', '/', '-', 'n/a', 'na', 'none', 'null', 'user not provided')
            THEN NULL
        WHEN btrim(regexp_replace(value, E'[\\r\\n\\t ]+', ' ', 'g'))
             = '用户未提供需询问'
            THEN NULL
        ELSE btrim(regexp_replace(value, E'[\\r\\n\\t ]+', ' ', 'g'))
    END
$$;

CREATE OR REPLACE FUNCTION competition_etl.normalized_code(value text)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT upper(competition_etl.clean_text(value))
$$;

CREATE OR REPLACE FUNCTION competition_etl.normalized_name(value text)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT lower(competition_etl.clean_text(value))
$$;

CREATE OR REPLACE FUNCTION competition_etl.try_date(value text)
RETURNS date
LANGUAGE plpgsql
IMMUTABLE
PARALLEL SAFE
AS $$
DECLARE
    cleaned text := competition_etl.clean_text(value);
BEGIN
    IF cleaned IS NULL OR cleaned !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}' THEN
        RETURN NULL;
    END IF;
    RETURN left(cleaned, 10)::date;
EXCEPTION
    WHEN datetime_field_overflow OR invalid_datetime_format THEN
        RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION competition_etl.try_numeric(value text)
RETURNS numeric
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN competition_etl.clean_text(value)
             ~ '^[+-]?[0-9]+([.][0-9]+)?$'
            THEN competition_etl.clean_text(value)::numeric
        ELSE NULL
    END
$$;

CREATE OR REPLACE FUNCTION competition_etl.knowledge_domain(
    category_1 text,
    product_team text,
    product_numbers jsonb
)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT CASE lower(coalesce(competition_etl.clean_text(category_1), ''))
        WHEN 'clean' THEN 'robovac'
        WHEN 'security' THEN 'security'
        WHEN 'mom & baby' THEN 'breast_pump'
        ELSE CASE
            WHEN coalesce(product_numbers, '[]'::jsonb) @> '["T8D04"]'::jsonb
                THEN 'breast_pump'
            WHEN lower(coalesce(product_team, '')) LIKE '%security%'
                THEN 'security'
            ELSE 'unknown'
        END
    END
$$;

CREATE TABLE IF NOT EXISTS competition_curated.ticket (
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    ticket_id text NOT NULL,
    case_group_id text NOT NULL,
    source_sheet text NOT NULL,
    source_row integer NOT NULL,
    product_line text,
    product_name text,
    customer_message text NOT NULL,
    order_reference_raw text,
    order_ref text,
    sku text,
    scenario_raw text,
    intent text NOT NULL,
    redaction_status text NOT NULL,
    annotation_status text NOT NULL,
    usage_scope text NOT NULL,
    evaluation_eligible boolean NOT NULL,
    cleaned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (dataset_sha256, ticket_id),
    CONSTRAINT ck_competition_ticket_source_row CHECK (source_row >= 2),
    CONSTRAINT ck_competition_ticket_order_ref
        CHECK (order_ref IS NULL OR order_ref ~* '^Anker[0-9]{3}$')
);

CREATE INDEX IF NOT EXISTS ix_competition_ticket_order_ref
    ON competition_curated.ticket(dataset_sha256, order_ref);

CREATE INDEX IF NOT EXISTS ix_competition_ticket_sku
    ON competition_curated.ticket(dataset_sha256, sku);

CREATE TABLE IF NOT EXISTS competition_curated.ticket_attachment (
    dataset_sha256 text NOT NULL,
    ticket_id text NOT NULL,
    attachment_id text NOT NULL,
    source_cell text NOT NULL,
    filename text NOT NULL,
    media_type text NOT NULL,
    bytes bigint NOT NULL,
    sha256 text NOT NULL,
    redaction_status text NOT NULL,
    file_safety_status text NOT NULL,
    usage_scope text NOT NULL,
    evaluation_eligible boolean NOT NULL,
    runtime_eligible boolean NOT NULL,
    PRIMARY KEY (dataset_sha256, attachment_id),
    FOREIGN KEY (dataset_sha256, ticket_id)
        REFERENCES competition_curated.ticket(dataset_sha256, ticket_id)
        ON DELETE CASCADE,
    CONSTRAINT ck_competition_attachment_bytes CHECK (bytes >= 0),
    CONSTRAINT ck_competition_attachment_sha CHECK (sha256 ~ '^[0-9a-f]{64}$')
);

CREATE TABLE IF NOT EXISTS competition_curated.ticket_source_link (
    dataset_sha256 text NOT NULL,
    ticket_id text NOT NULL,
    source_cell text NOT NULL,
    target text NOT NULL,
    resource_type text NOT NULL,
    target_present_in_cell_text boolean NOT NULL,
    PRIMARY KEY (dataset_sha256, ticket_id, source_cell, target),
    FOREIGN KEY (dataset_sha256, ticket_id)
        REFERENCES competition_curated.ticket(dataset_sha256, ticket_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS competition_curated.order_header (
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    order_ref text NOT NULL,
    shipping_address text,
    source_rows jsonb NOT NULL,
    data_classification text NOT NULL,
    cleaned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (dataset_sha256, order_ref),
    CONSTRAINT ck_competition_order_ref CHECK (order_ref ~* '^Anker[0-9]{3}$'),
    CONSTRAINT ck_competition_order_source_rows
        CHECK (jsonb_typeof(source_rows) = 'array')
);

CREATE TABLE IF NOT EXISTS competition_curated.order_line (
    dataset_sha256 text NOT NULL,
    line_id text NOT NULL,
    order_ref text NOT NULL,
    source_row integer NOT NULL,
    source_number text,
    sku text,
    product_description text,
    quantity_raw text,
    quantity integer,
    purchase_date_raw text,
    purchase_date date,
    warranty_end_date_raw text,
    warranty_end_date date,
    order_status text,
    carrier text,
    tracking_number text,
    tracking_status text,
    shipped_at_raw text,
    shipped_at date,
    amount_raw text,
    amount numeric(18, 4),
    currency text,
    PRIMARY KEY (dataset_sha256, line_id),
    FOREIGN KEY (dataset_sha256, order_ref)
        REFERENCES competition_curated.order_header(dataset_sha256, order_ref)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_competition_order_line_sku
    ON competition_curated.order_line(dataset_sha256, sku);

CREATE TABLE IF NOT EXISTS competition_curated.knowledge_item (
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    knowledge_id text NOT NULL,
    source_sheet text NOT NULL,
    source_row integer NOT NULL,
    source_domain text,
    normalized_domain text NOT NULL,
    category_1 text,
    category_2 text,
    category_3 text,
    title text NOT NULL,
    content text NOT NULL,
    source_type text NOT NULL,
    source_status text NOT NULL,
    consumer_visibility text NOT NULL,
    product_team text,
    runtime_eligible boolean NOT NULL,
    usage_scope text NOT NULL,
    public_eligible boolean NOT NULL,
    cleaned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (dataset_sha256, knowledge_id),
    CONSTRAINT ck_competition_knowledge_domain
        CHECK (normalized_domain IN ('robovac', 'security', 'breast_pump', 'unknown'))
);

CREATE INDEX IF NOT EXISTS ix_competition_knowledge_domain
    ON competition_curated.knowledge_item(dataset_sha256, normalized_domain);

CREATE INDEX IF NOT EXISTS ix_competition_knowledge_public
    ON competition_curated.knowledge_item(dataset_sha256, public_eligible);

CREATE TABLE IF NOT EXISTS competition_curated.knowledge_item_pn (
    dataset_sha256 text NOT NULL,
    knowledge_id text NOT NULL,
    product_number text NOT NULL,
    PRIMARY KEY (dataset_sha256, knowledge_id, product_number),
    FOREIGN KEY (dataset_sha256, knowledge_id)
        REFERENCES competition_curated.knowledge_item(dataset_sha256, knowledge_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_competition_knowledge_pn
    ON competition_curated.knowledge_item_pn(dataset_sha256, product_number);

CREATE TABLE IF NOT EXISTS competition_curated.knowledge_source_link (
    dataset_sha256 text NOT NULL,
    knowledge_id text NOT NULL,
    source_cell text NOT NULL,
    target text NOT NULL,
    resource_type text NOT NULL,
    target_present_in_cell_text boolean NOT NULL,
    PRIMARY KEY (dataset_sha256, knowledge_id, source_cell, target),
    FOREIGN KEY (dataset_sha256, knowledge_id)
        REFERENCES competition_curated.knowledge_item(dataset_sha256, knowledge_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS competition_curated.authorized_dealer (
    dataset_sha256 text NOT NULL
        REFERENCES competition_raw.dataset_manifest(dataset_sha256)
        ON DELETE CASCADE,
    dealer_id text NOT NULL,
    country text NOT NULL,
    canonical_name text NOT NULL,
    casefold_name text NOT NULL,
    normalized_name text NOT NULL,
    aliases jsonb NOT NULL,
    source_rows jsonb NOT NULL,
    match_policy text NOT NULL,
    cleaned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (dataset_sha256, dealer_id),
    UNIQUE (dataset_sha256, country, casefold_name),
    CONSTRAINT ck_competition_dealer_aliases
        CHECK (jsonb_typeof(aliases) = 'array'),
    CONSTRAINT ck_competition_dealer_source_rows
        CHECK (jsonb_typeof(source_rows) = 'array')
);

CREATE INDEX IF NOT EXISTS ix_competition_dealer_country
    ON competition_curated.authorized_dealer(dataset_sha256, country);

CREATE TABLE IF NOT EXISTS competition_curated.ticket_order_link (
    dataset_sha256 text NOT NULL,
    ticket_id text NOT NULL,
    order_ref text NOT NULL,
    match_kind text NOT NULL,
    score_bps integer NOT NULL,
    PRIMARY KEY (dataset_sha256, ticket_id, order_ref),
    FOREIGN KEY (dataset_sha256, ticket_id)
        REFERENCES competition_curated.ticket(dataset_sha256, ticket_id)
        ON DELETE CASCADE,
    FOREIGN KEY (dataset_sha256, order_ref)
        REFERENCES competition_curated.order_header(dataset_sha256, order_ref)
        ON DELETE CASCADE,
    CONSTRAINT ck_competition_order_link_score
        CHECK (score_bps BETWEEN 0 AND 10000)
);

CREATE TABLE IF NOT EXISTS competition_curated.ticket_order_item_candidate (
    dataset_sha256 text NOT NULL,
    ticket_id text NOT NULL,
    line_id text NOT NULL,
    match_kind text NOT NULL,
    score_bps integer NOT NULL,
    candidate_count integer NOT NULL,
    link_status text NOT NULL,
    PRIMARY KEY (dataset_sha256, ticket_id, line_id, match_kind),
    FOREIGN KEY (dataset_sha256, ticket_id)
        REFERENCES competition_curated.ticket(dataset_sha256, ticket_id)
        ON DELETE CASCADE,
    FOREIGN KEY (dataset_sha256, line_id)
        REFERENCES competition_curated.order_line(dataset_sha256, line_id)
        ON DELETE CASCADE,
    CONSTRAINT ck_competition_order_item_score
        CHECK (score_bps BETWEEN 0 AND 10000),
    CONSTRAINT ck_competition_order_item_status
        CHECK (link_status IN ('confirmed', 'candidate', 'ambiguous'))
);

CREATE TABLE IF NOT EXISTS competition_curated.ticket_pn_link (
    dataset_sha256 text NOT NULL,
    ticket_id text NOT NULL,
    product_number text NOT NULL,
    match_kind text NOT NULL,
    score_bps integer NOT NULL,
    PRIMARY KEY (dataset_sha256, ticket_id, product_number),
    FOREIGN KEY (dataset_sha256, ticket_id)
        REFERENCES competition_curated.ticket(dataset_sha256, ticket_id)
        ON DELETE CASCADE,
    CONSTRAINT ck_competition_ticket_pn_score
        CHECK (score_bps BETWEEN 0 AND 10000)
);

CREATE OR REPLACE PROCEDURE competition_etl.refresh(p_dataset_sha256 text)
LANGUAGE plpgsql
AS $$
DECLARE
    expected_manifest jsonb;
BEGIN
    IF p_dataset_sha256 !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid dataset SHA-256: %', p_dataset_sha256;
    END IF;

    SELECT manifest
      INTO expected_manifest
      FROM competition_raw.dataset_manifest
     WHERE dataset_sha256 = p_dataset_sha256
     FOR UPDATE;

    IF expected_manifest IS NULL THEN
        RAISE EXCEPTION 'Dataset manifest not loaded: %', p_dataset_sha256;
    END IF;

    IF (SELECT count(*) FROM competition_raw.ticket
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,tickets}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Ticket count does not match manifest';
    END IF;

    IF (SELECT count(*) FROM competition_raw.order_record
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,orders}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Order count does not match manifest';
    END IF;

    IF (SELECT count(*) FROM competition_raw.knowledge_record
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,knowledge}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Knowledge count does not match manifest';
    END IF;

    IF (SELECT count(*) FROM competition_raw.dealer_record
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,dealers}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Dealer count does not match manifest';
    END IF;

    DELETE FROM competition_curated.ticket_pn_link
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.ticket_order_item_candidate
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.ticket_order_link
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.ticket_source_link
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.ticket_attachment
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.ticket
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.knowledge_source_link
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.knowledge_item_pn
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.knowledge_item
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.order_line
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.order_header
     WHERE dataset_sha256 = p_dataset_sha256;
    DELETE FROM competition_curated.authorized_dealer
     WHERE dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.ticket (
        dataset_sha256,
        ticket_id,
        case_group_id,
        source_sheet,
        source_row,
        product_line,
        product_name,
        customer_message,
        order_reference_raw,
        order_ref,
        sku,
        scenario_raw,
        intent,
        redaction_status,
        annotation_status,
        usage_scope,
        evaluation_eligible
    )
    SELECT
        p_dataset_sha256,
        payload ->> 'ticket_id',
        payload ->> 'case_group_id',
        payload ->> 'source_sheet',
        (payload ->> 'source_row')::integer,
        competition_etl.clean_text(payload ->> 'product_line'),
        competition_etl.clean_text(payload ->> 'product_name'),
        coalesce(payload ->> 'customer_message', ''),
        competition_etl.clean_text(payload ->> 'order_reference_raw'),
        CASE
            WHEN payload ->> 'order_ref' ~* '^Anker[0-9]{3}$'
                THEN initcap(lower(payload ->> 'order_ref'))
            ELSE NULL
        END,
        competition_etl.normalized_code(payload ->> 'sku'),
        competition_etl.clean_text(payload ->> 'scenario_raw'),
        coalesce(competition_etl.clean_text(payload ->> 'intent'), 'unmapped'),
        coalesce(payload ->> 'redaction_status', 'unknown'),
        coalesce(payload ->> 'annotation_status', 'unlabeled'),
        coalesce(payload ->> 'usage_scope', 'competition_evaluation'),
        coalesce((payload ->> 'evaluation_eligible')::boolean, false)
    FROM competition_raw.ticket
    WHERE dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.ticket_attachment (
        dataset_sha256,
        ticket_id,
        attachment_id,
        source_cell,
        filename,
        media_type,
        bytes,
        sha256,
        redaction_status,
        file_safety_status,
        usage_scope,
        evaluation_eligible,
        runtime_eligible
    )
    SELECT
        p_dataset_sha256,
        raw.payload ->> 'ticket_id',
        attachment ->> 'attachment_id',
        attachment ->> 'source_cell',
        attachment ->> 'filename',
        attachment ->> 'media_type',
        (attachment ->> 'bytes')::bigint,
        attachment ->> 'sha256',
        coalesce(attachment ->> 'redaction_status', 'unknown'),
        coalesce(attachment ->> 'file_safety_status', 'unscanned'),
        coalesce(attachment ->> 'usage_scope', 'competition_evaluation'),
        coalesce((attachment ->> 'evaluation_eligible')::boolean, false),
        coalesce((attachment ->> 'runtime_eligible')::boolean, false)
    FROM competition_raw.ticket AS raw
    CROSS JOIN LATERAL jsonb_array_elements(
        coalesce(raw.payload -> 'attachments', '[]'::jsonb)
    ) AS item(attachment)
    WHERE raw.dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.ticket_source_link (
        dataset_sha256,
        ticket_id,
        source_cell,
        target,
        resource_type,
        target_present_in_cell_text
    )
    SELECT
        p_dataset_sha256,
        raw.payload ->> 'ticket_id',
        link ->> 'source_cell',
        link ->> 'target',
        link ->> 'resource_type',
        coalesce((link ->> 'target_present_in_cell_text')::boolean, false)
    FROM competition_raw.ticket AS raw
    CROSS JOIN LATERAL jsonb_array_elements(
        coalesce(raw.payload -> 'source_links', '[]'::jsonb)
    ) AS item(link)
    WHERE raw.dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.order_header (
        dataset_sha256,
        order_ref,
        shipping_address,
        source_rows,
        data_classification
    )
    SELECT
        p_dataset_sha256,
        initcap(lower(payload ->> 'order_ref')),
        competition_etl.clean_text(payload ->> 'shipping_address'),
        coalesce(payload -> 'source_rows', '[]'::jsonb),
        coalesce(payload ->> 'data_classification', 'unknown')
    FROM competition_raw.order_record
    WHERE dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.order_line (
        dataset_sha256,
        line_id,
        order_ref,
        source_row,
        source_number,
        sku,
        product_description,
        quantity_raw,
        quantity,
        purchase_date_raw,
        purchase_date,
        warranty_end_date_raw,
        warranty_end_date,
        order_status,
        carrier,
        tracking_number,
        tracking_status,
        shipped_at_raw,
        shipped_at,
        amount_raw,
        amount,
        currency
    )
    SELECT
        p_dataset_sha256,
        line ->> 'line_id',
        initcap(lower(raw.payload ->> 'order_ref')),
        (line ->> 'source_row')::integer,
        competition_etl.clean_text(line ->> 'source_number'),
        competition_etl.normalized_code(line ->> 'sku'),
        competition_etl.clean_text(line ->> 'product_description'),
        competition_etl.clean_text(line ->> 'quantity'),
        CASE
            WHEN competition_etl.clean_text(line ->> 'quantity') ~ '^[0-9]+$'
                THEN (competition_etl.clean_text(line ->> 'quantity'))::integer
            ELSE NULL
        END,
        competition_etl.clean_text(line ->> 'purchase_date'),
        competition_etl.try_date(line ->> 'purchase_date'),
        competition_etl.clean_text(line ->> 'warranty_end_date'),
        competition_etl.try_date(line ->> 'warranty_end_date'),
        competition_etl.clean_text(line ->> 'order_status'),
        competition_etl.clean_text(line ->> 'carrier'),
        competition_etl.clean_text(line ->> 'tracking_number'),
        competition_etl.clean_text(line ->> 'tracking_status'),
        competition_etl.clean_text(line ->> 'shipped_at'),
        competition_etl.try_date(line ->> 'shipped_at'),
        competition_etl.clean_text(line ->> 'amount'),
        competition_etl.try_numeric(line ->> 'amount'),
        NULL
    FROM competition_raw.order_record AS raw
    CROSS JOIN LATERAL jsonb_array_elements(
        coalesce(raw.payload -> 'line_items', '[]'::jsonb)
    ) AS item(line)
    WHERE raw.dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.knowledge_item (
        dataset_sha256,
        knowledge_id,
        source_sheet,
        source_row,
        source_domain,
        normalized_domain,
        category_1,
        category_2,
        category_3,
        title,
        content,
        source_type,
        source_status,
        consumer_visibility,
        product_team,
        runtime_eligible,
        usage_scope,
        public_eligible
    )
    SELECT
        p_dataset_sha256,
        payload ->> 'knowledge_id',
        payload ->> 'source_sheet',
        (payload ->> 'source_row')::integer,
        competition_etl.clean_text(payload ->> 'domain'),
        competition_etl.knowledge_domain(
            payload #>> '{category_path,0}',
            payload ->> 'product_team',
            coalesce(payload -> 'product_numbers', '[]'::jsonb)
        ),
        competition_etl.clean_text(payload #>> '{category_path,0}'),
        competition_etl.clean_text(payload #>> '{category_path,1}'),
        competition_etl.clean_text(payload #>> '{category_path,2}'),
        coalesce(payload ->> 'title', ''),
        coalesce(payload ->> 'content', ''),
        coalesce(payload ->> 'source_type', ''),
        coalesce(payload ->> 'source_status', ''),
        coalesce(payload ->> 'consumer_visibility', ''),
        competition_etl.clean_text(payload ->> 'product_team'),
        coalesce((payload ->> 'runtime_eligible')::boolean, false),
        coalesce(payload ->> 'usage_scope', 'internal_only'),
        coalesce((payload ->> 'runtime_eligible')::boolean, false)
            AND lower(coalesce(payload ->> 'source_status', '')) = 'published'
            AND lower(coalesce(payload ->> 'consumer_visibility', '')) = 'visible'
    FROM competition_raw.knowledge_record
    WHERE dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.knowledge_item_pn (
        dataset_sha256,
        knowledge_id,
        product_number
    )
    SELECT DISTINCT
        p_dataset_sha256,
        raw.payload ->> 'knowledge_id',
        competition_etl.normalized_code(pn.value)
    FROM competition_raw.knowledge_record AS raw
    CROSS JOIN LATERAL jsonb_array_elements_text(
        coalesce(raw.payload -> 'product_numbers', '[]'::jsonb)
    ) AS pn(value)
    WHERE raw.dataset_sha256 = p_dataset_sha256
      AND competition_etl.normalized_code(pn.value) IS NOT NULL;

    INSERT INTO competition_curated.knowledge_source_link (
        dataset_sha256,
        knowledge_id,
        source_cell,
        target,
        resource_type,
        target_present_in_cell_text
    )
    SELECT
        p_dataset_sha256,
        raw.payload ->> 'knowledge_id',
        link ->> 'source_cell',
        link ->> 'target',
        link ->> 'resource_type',
        coalesce((link ->> 'target_present_in_cell_text')::boolean, false)
    FROM competition_raw.knowledge_record AS raw
    CROSS JOIN LATERAL jsonb_array_elements(
        coalesce(raw.payload -> 'source_links', '[]'::jsonb)
    ) AS item(link)
    WHERE raw.dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.authorized_dealer (
        dataset_sha256,
        dealer_id,
        country,
        canonical_name,
        casefold_name,
        normalized_name,
        aliases,
        source_rows,
        match_policy
    )
    SELECT
        p_dataset_sha256,
        payload ->> 'dealer_id',
        competition_etl.normalized_code(payload ->> 'country'),
        competition_etl.clean_text(payload ->> 'canonical_name'),
        competition_etl.normalized_name(payload ->> 'casefold_name'),
        coalesce(
            competition_etl.clean_text(payload ->> 'normalized_name'),
            competition_etl.normalized_name(payload ->> 'canonical_name')
        ),
        coalesce(payload -> 'aliases', '[]'::jsonb),
        coalesce(payload -> 'source_rows', '[]'::jsonb),
        coalesce(payload ->> 'match_policy', 'country_exact_then_casefold_name')
    FROM competition_raw.dealer_record
    WHERE dataset_sha256 = p_dataset_sha256;

    INSERT INTO competition_curated.ticket_order_link (
        dataset_sha256,
        ticket_id,
        order_ref,
        match_kind,
        score_bps
    )
    SELECT
        ticket.dataset_sha256,
        ticket.ticket_id,
        orders.order_ref,
        'exact_order_ref',
        10000
    FROM competition_curated.ticket AS ticket
    JOIN competition_curated.order_header AS orders
      ON orders.dataset_sha256 = ticket.dataset_sha256
     AND lower(orders.order_ref) = lower(ticket.order_ref)
    WHERE ticket.dataset_sha256 = p_dataset_sha256;

    WITH candidate AS (
        SELECT
            ticket.dataset_sha256,
            ticket.ticket_id,
            line.line_id,
            'order_and_sku'::text AS match_kind,
            10000 AS score_bps
        FROM competition_curated.ticket AS ticket
        JOIN competition_curated.order_line AS line
          ON line.dataset_sha256 = ticket.dataset_sha256
         AND lower(line.order_ref) = lower(ticket.order_ref)
         AND line.sku = ticket.sku
        WHERE ticket.dataset_sha256 = p_dataset_sha256

        UNION ALL

        SELECT
            ticket.dataset_sha256,
            ticket.ticket_id,
            line.line_id,
            'sku_only'::text AS match_kind,
            6000 AS score_bps
        FROM competition_curated.ticket AS ticket
        JOIN competition_curated.order_line AS line
          ON line.dataset_sha256 = ticket.dataset_sha256
         AND line.sku = ticket.sku
        WHERE ticket.dataset_sha256 = p_dataset_sha256
          AND ticket.order_ref IS NULL
    ),
    ranked AS (
        SELECT
            candidate.*,
            count(*) OVER (
                PARTITION BY dataset_sha256, ticket_id, match_kind
            )::integer AS candidate_count
        FROM candidate
    )
    INSERT INTO competition_curated.ticket_order_item_candidate (
        dataset_sha256,
        ticket_id,
        line_id,
        match_kind,
        score_bps,
        candidate_count,
        link_status
    )
    SELECT
        dataset_sha256,
        ticket_id,
        line_id,
        match_kind,
        score_bps,
        candidate_count,
        CASE
            WHEN match_kind = 'order_and_sku' THEN 'confirmed'
            WHEN candidate_count = 1 THEN 'candidate'
            ELSE 'ambiguous'
        END
    FROM ranked;

    INSERT INTO competition_curated.ticket_pn_link (
        dataset_sha256,
        ticket_id,
        product_number,
        match_kind,
        score_bps
    )
    SELECT
        ticket.dataset_sha256,
        ticket.ticket_id,
        inferred.product_number,
        'sku_longest_prefix',
        8000
    FROM competition_curated.ticket AS ticket
    JOIN LATERAL (
        SELECT pn.product_number
        FROM competition_curated.knowledge_item_pn AS pn
        WHERE pn.dataset_sha256 = ticket.dataset_sha256
          AND ticket.sku LIKE pn.product_number || '%'
        GROUP BY pn.product_number
        ORDER BY length(pn.product_number) DESC, pn.product_number
        LIMIT 1
    ) AS inferred ON true
    WHERE ticket.dataset_sha256 = p_dataset_sha256
      AND ticket.sku IS NOT NULL;

    IF (SELECT count(*) FROM competition_curated.order_line
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,order_lines}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Curated order-line count does not match manifest';
    END IF;

    IF (SELECT count(*) FROM competition_curated.ticket_attachment
         WHERE dataset_sha256 = p_dataset_sha256)
       <> coalesce((expected_manifest #>> '{counts,ticket_attachments}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Curated attachment count does not match manifest';
    END IF;

    IF (SELECT count(*) FROM competition_curated.knowledge_item
         WHERE dataset_sha256 = p_dataset_sha256
           AND public_eligible)
       <> coalesce((expected_manifest #>> '{counts,runtime_knowledge}')::integer, -1)
    THEN
        RAISE EXCEPTION 'Public knowledge count does not match manifest';
    END IF;
END;
$$;

CREATE OR REPLACE VIEW competition_curated.v_public_knowledge AS
SELECT
    item.dataset_sha256,
    item.knowledge_id,
    item.normalized_domain,
    item.category_1,
    item.category_2,
    item.category_3,
    item.title,
    item.content,
    item.product_team,
    array_agg(pn.product_number ORDER BY pn.product_number)
        FILTER (WHERE pn.product_number IS NOT NULL) AS product_numbers
FROM competition_curated.knowledge_item AS item
LEFT JOIN competition_curated.knowledge_item_pn AS pn
  ON pn.dataset_sha256 = item.dataset_sha256
 AND pn.knowledge_id = item.knowledge_id
WHERE item.public_eligible
GROUP BY
    item.dataset_sha256,
    item.knowledge_id,
    item.normalized_domain,
    item.category_1,
    item.category_2,
    item.category_3,
    item.title,
    item.content,
    item.product_team;

CREATE OR REPLACE VIEW competition_curated.v_ticket_knowledge_scope AS
SELECT
    link.dataset_sha256,
    link.ticket_id,
    link.product_number,
    knowledge.knowledge_id,
    knowledge.normalized_domain,
    knowledge.title,
    'pn_scope_only'::text AS relation_kind
FROM competition_curated.ticket_pn_link AS link
JOIN competition_curated.knowledge_item_pn AS pn
  ON pn.dataset_sha256 = link.dataset_sha256
 AND pn.product_number = link.product_number
JOIN competition_curated.knowledge_item AS knowledge
  ON knowledge.dataset_sha256 = pn.dataset_sha256
 AND knowledge.knowledge_id = pn.knowledge_id
WHERE knowledge.public_eligible;

CREATE OR REPLACE VIEW competition_curated.v_ticket_link_coverage AS
SELECT
    ticket.dataset_sha256,
    ticket.ticket_id,
    ticket.source_row,
    ticket.product_name,
    ticket.intent,
    ticket.order_reference_raw,
    ticket.order_ref,
    ticket.sku,
    (order_link.ticket_id IS NOT NULL) AS order_matched,
    coalesce(item_stats.confirmed_items, 0) AS confirmed_order_items,
    coalesce(item_stats.candidate_items, 0) AS candidate_order_items,
    pn.product_number,
    (pn.product_number IS NOT NULL) AS knowledge_pn_covered,
    coalesce(attachment_stats.attachments, 0) AS attachment_count
FROM competition_curated.ticket AS ticket
LEFT JOIN competition_curated.ticket_order_link AS order_link
  ON order_link.dataset_sha256 = ticket.dataset_sha256
 AND order_link.ticket_id = ticket.ticket_id
LEFT JOIN LATERAL (
    SELECT
        count(*) FILTER (WHERE link_status = 'confirmed') AS confirmed_items,
        count(*) FILTER (WHERE link_status <> 'confirmed') AS candidate_items
    FROM competition_curated.ticket_order_item_candidate AS candidate
    WHERE candidate.dataset_sha256 = ticket.dataset_sha256
      AND candidate.ticket_id = ticket.ticket_id
) AS item_stats ON true
LEFT JOIN competition_curated.ticket_pn_link AS pn
  ON pn.dataset_sha256 = ticket.dataset_sha256
 AND pn.ticket_id = ticket.ticket_id
LEFT JOIN LATERAL (
    SELECT count(*) AS attachments
    FROM competition_curated.ticket_attachment AS attachment
    WHERE attachment.dataset_sha256 = ticket.dataset_sha256
      AND attachment.ticket_id = ticket.ticket_id
) AS attachment_stats ON true;

CREATE OR REPLACE VIEW competition_curated.v_batch_link_summary AS
SELECT
    dataset_sha256,
    count(*) AS tickets,
    count(*) FILTER (WHERE order_matched) AS order_matched_tickets,
    count(*) FILTER (WHERE confirmed_order_items > 0) AS confirmed_item_tickets,
    count(*) FILTER (WHERE candidate_order_items > 0) AS candidate_item_tickets,
    count(*) FILTER (WHERE knowledge_pn_covered) AS pn_covered_tickets,
    count(*) FILTER (WHERE attachment_count > 0) AS attachment_tickets,
    round(
        100.0 * count(*) FILTER (WHERE order_matched)
        / nullif(count(*), 0),
        2
    ) AS order_match_pct,
    round(
        100.0 * count(*) FILTER (WHERE knowledge_pn_covered)
        / nullif(count(*), 0),
        2
    ) AS pn_coverage_pct
FROM competition_curated.v_ticket_link_coverage
GROUP BY dataset_sha256;

CREATE OR REPLACE VIEW competition_curated.v_batch_reconciliation AS
WITH actual AS (
    SELECT
        manifest.dataset_sha256,
        manifest.manifest,
        (SELECT count(*) FROM competition_curated.ticket AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS tickets,
        (SELECT count(*) FROM competition_curated.ticket_attachment AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS ticket_attachments,
        (SELECT count(*) FROM competition_curated.order_header AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS orders,
        (SELECT count(*) FROM competition_curated.order_line AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS order_lines,
        (SELECT count(*) FROM competition_curated.knowledge_item AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS knowledge,
        (SELECT count(*) FROM competition_curated.knowledge_item AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256
            AND value.public_eligible) AS runtime_knowledge,
        (SELECT count(*) FROM competition_curated.authorized_dealer AS value
          WHERE value.dataset_sha256 = manifest.dataset_sha256) AS dealers
    FROM competition_raw.dataset_manifest AS manifest
),
metric AS (
    SELECT
        actual.dataset_sha256,
        item.metric,
        item.expected,
        item.actual
    FROM actual
    CROSS JOIN LATERAL (
        VALUES
            ('tickets',
             (manifest #>> '{counts,tickets}')::bigint,
             tickets::bigint),
            ('ticket_attachments',
             (manifest #>> '{counts,ticket_attachments}')::bigint,
             ticket_attachments::bigint),
            ('orders',
             (manifest #>> '{counts,orders}')::bigint,
             orders::bigint),
            ('order_lines',
             (manifest #>> '{counts,order_lines}')::bigint,
             order_lines::bigint),
            ('knowledge',
             (manifest #>> '{counts,knowledge}')::bigint,
             knowledge::bigint),
            ('runtime_knowledge',
             (manifest #>> '{counts,runtime_knowledge}')::bigint,
             runtime_knowledge::bigint),
            ('dealers',
             (manifest #>> '{counts,dealers}')::bigint,
             dealers::bigint)
    ) AS item(metric, expected, actual)
)
SELECT
    dataset_sha256,
    metric,
    expected,
    actual,
    expected = actual AS reconciled
FROM metric;

CREATE OR REPLACE VIEW competition_curated.v_quality_issue AS
SELECT
    ticket.dataset_sha256,
    'ticket_order_label_not_parsed'::text AS issue_code,
    'medium'::text AS severity,
    ticket.ticket_id AS record_id,
    ticket.order_reference_raw AS evidence
FROM competition_curated.ticket AS ticket
WHERE ticket.order_reference_raw IS NOT NULL
  AND ticket.order_ref IS NULL

UNION ALL

SELECT
    ticket.dataset_sha256,
    'ticket_order_ref_unmatched',
    'high',
    ticket.ticket_id,
    ticket.order_ref
FROM competition_curated.ticket AS ticket
LEFT JOIN competition_curated.ticket_order_link AS link
  ON link.dataset_sha256 = ticket.dataset_sha256
 AND link.ticket_id = ticket.ticket_id
WHERE ticket.order_ref IS NOT NULL
  AND link.ticket_id IS NULL

UNION ALL

SELECT
    ticket.dataset_sha256,
    'ticket_sku_missing',
    'medium',
    ticket.ticket_id,
    ticket.product_name
FROM competition_curated.ticket AS ticket
WHERE ticket.sku IS NULL

UNION ALL

SELECT
    ticket.dataset_sha256,
    'ticket_pn_unmapped',
    'medium',
    ticket.ticket_id,
    coalesce(ticket.sku, ticket.product_name)
FROM competition_curated.ticket AS ticket
LEFT JOIN competition_curated.ticket_pn_link AS link
  ON link.dataset_sha256 = ticket.dataset_sha256
 AND link.ticket_id = ticket.ticket_id
WHERE link.ticket_id IS NULL

UNION ALL

SELECT
    item.dataset_sha256,
    'knowledge_not_public',
    'high',
    item.knowledge_id,
    concat(item.source_status, '/', item.consumer_visibility)
FROM competition_curated.knowledge_item AS item
WHERE NOT item.public_eligible

UNION ALL

SELECT
    item.dataset_sha256,
    'source_sheet_domain_mismatch',
    'high',
    item.knowledge_id,
    concat(item.source_sheet, ' -> ', item.normalized_domain)
FROM competition_curated.knowledge_item AS item
WHERE item.source_sheet = 'eufy Breast Pump Q&A'
  AND item.normalized_domain = 'security'

UNION ALL

SELECT
    dealer.dataset_sha256,
    'dealer_duplicate_source_rows',
    'medium',
    dealer.dealer_id,
    dealer.source_rows::text
FROM competition_curated.authorized_dealer AS dealer
WHERE jsonb_array_length(dealer.source_rows) > 1

UNION ALL

SELECT
    grouped.dataset_sha256,
    'knowledge_duplicate_title',
    'medium',
    min(grouped.knowledge_id),
    grouped.title
FROM competition_curated.knowledge_item AS grouped
GROUP BY grouped.dataset_sha256, lower(grouped.title), grouped.title
HAVING count(*) > 1;

COMMENT ON VIEW competition_curated.v_ticket_knowledge_scope IS
    'PN-level retrieval scope only; it is not an answer label or relevance gold set.';

COMMENT ON COLUMN competition_curated.order_line.currency IS
    'Always NULL for this dataset because the workbook does not provide currency.';

COMMENT ON COLUMN competition_curated.ticket_order_item_candidate.link_status IS
    'confirmed requires order+SKU; SKU-only matches remain candidate or ambiguous.';

-- Post-run verification:
--   SELECT * FROM competition_curated.v_batch_reconciliation
--   WHERE NOT reconciled;
--   SELECT * FROM competition_curated.v_batch_link_summary;
--   SELECT issue_code, count(*) FROM competition_curated.v_quality_issue
--   GROUP BY issue_code ORDER BY issue_code;

COMMIT;
