-- FrameLab-only metadata registry.
-- Run with a privileged database role. The application accesses this table
-- using a server-side Supabase secret key; browser roles receive no grants.
create table if not exists public.framelab_jobs (
  job_id uuid primary key,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  total integer not null check (total >= 0),
  successful integer not null check (successful >= 0),
  skipped integer not null check (skipped >= 0),
  failed integer not null check (failed >= 0),
  elapsed_seconds double precision not null check (elapsed_seconds >= 0),
  storage_path text not null unique
);

create index if not exists framelab_jobs_expires_at_idx
  on public.framelab_jobs (expires_at);

alter table public.framelab_jobs enable row level security;
revoke all on table public.framelab_jobs from anon, authenticated;
grant all on table public.framelab_jobs to service_role;
