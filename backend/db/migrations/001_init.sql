-- 001: baseline schema for pgvector mode.
-- Idempotent (IF NOT EXISTS) so it is a no-op on a database that already has these objects.
-- The vector size must equal EMBEDDING_DIM; changing it needs a separate, explicitly destructive migration.

create extension if not exists vector;

create table if not exists documents (
    document_id  text primary key,
    filename     text not null,
    jurisdiction text,
    storage_path text,
    created_at   timestamptz not null default now()
);

create table if not exists chunks (
    id          bigint generated always as identity primary key,
    document_id text not null references documents (document_id) on delete cascade,
    clause_id   text not null,
    section     text,
    text        text not null,
    metadata    jsonb not null default '{}'::jsonb,
    embedding   vector(1536) not null,
    created_at  timestamptz not null default now()
);

create index if not exists chunks_document_id_idx on chunks (document_id);
create index if not exists chunks_embedding_hnsw_idx on chunks using hnsw (embedding vector_cosine_ops);

-- Single row recording which embedding model/dimension produced the stored vectors.
create table if not exists index_meta (
    id              smallint primary key default 1 check (id = 1),
    embedding_model text not null,
    embedding_dim   integer not null,
    updated_at      timestamptz not null default now()
);
