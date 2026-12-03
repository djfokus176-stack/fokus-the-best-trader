-- Optional additive migration. Run only on the existing FOKU$ project.
-- No modification of the PAPER checkpoint, trades, or existing policies.
create table if not exists public.fokus_strategy_lab_control (
  id text primary key check (id = 'main'),
  version bigint not null default 0 check (version >= 0),
  enabled boolean not null default true,
  disabled jsonb not null default '[]'::jsonb check (jsonb_typeof(disabled) = 'array')
);
alter table public.fokus_strategy_lab_control enable row level security;
revoke all on table public.fokus_strategy_lab_control from anon, authenticated;
grant select, update, insert on table public.fokus_strategy_lab_control to service_role;
insert into public.fokus_strategy_lab_control(id) values ('main') on conflict (id) do nothing;
