-- 003: default embeddings are now local BAAI/bge-small-en-v1.5 (384-dim).
-- Vectors cannot be converted between models, so this refuses to run while chunks hold data:
-- back up, empty chunks, migrate, then re-ingest. Also normalises a pre-migration (legacy) schema.
lock table chunks in access exclusive mode;

do $$
begin
    if exists (select 1 from chunks) then
        raise exception 'chunks is not empty: back up, then clear and re-ingest before changing the dimension';
    end if;
end $$;

drop index if exists chunks_embedding_hnsw_idx;
drop index if exists idx_chunks_embedding_ivfflat;  -- legacy: ivfflat(lists=100) recalls poorly on a tiny corpus
drop index if exists idx_chunks_document_id;        -- legacy duplicate of chunks_document_id_idx
alter table chunks alter column embedding type vector(384);
create index chunks_embedding_hnsw_idx on chunks using hnsw (embedding vector_cosine_ops);
alter table documents alter column storage_path drop not null;  -- sample corpus has no uploaded original
delete from index_meta;  -- describes vectors that no longer exist
