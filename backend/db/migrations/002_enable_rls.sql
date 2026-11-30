-- 002: deny the public API roles. On Supabase, tables in `public` are reachable through the REST API
-- by anyone holding the anon key unless row-level security is on. With no policies, RLS denies those
-- roles everything; the backend connects as the table owner and is unaffected. M1 adds real policies.
alter table documents enable row level security;
alter table chunks enable row level security;
alter table index_meta enable row level security;
alter table if exists schema_migrations enable row level security;
