-- Shape of the pre-migration Supabase schema, as inspected on 2026-11-30 (structure only, no data).
create extension if not exists vector;
create table documents (
    id uuid primary key default gen_random_uuid(),
    document_id text not null unique,
    filename text not null,
    jurisdiction text,
    storage_path text not null,
    created_at timestamptz default now()
);
create table chunks (
    id uuid primary key default gen_random_uuid(),
    document_id text not null references documents (document_id) on delete cascade,
    clause_id text not null,
    section text,
    text text not null,
    metadata jsonb default '{}'::jsonb,
    embedding vector(384) not null,
    created_at timestamptz default now()
);
create index idx_chunks_document_id on chunks (document_id);
create index idx_chunks_embedding_ivfflat on chunks using ivfflat (embedding vector_cosine_ops) with (lists = 100);
