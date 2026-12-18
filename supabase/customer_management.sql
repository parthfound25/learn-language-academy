-- Manual customer accounts and subscription management.
-- Run this migration in Supabase SQL Editor before deploying the matching app.
-- All tables are accessed only by the trusted Streamlit server with service_role.
create extension if not exists pgcrypto;

create table if not exists public.academy_accounts (
  id uuid primary key default gen_random_uuid(),
  username text not null,
  full_name text not null,
  password_hash text not null,
  role text not null default 'learner' check (role in ('admin','learner')),
  account_type text not null default 'customer' check (account_type in ('internal','legacy','customer')),
  is_special_client boolean not null default false,
  country text not null default 'Other' check (country in ('India','Canada','Other')),
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists academy_accounts_username_lower_uq
  on public.academy_accounts (lower(username));
create index if not exists academy_accounts_name_idx
  on public.academy_accounts (lower(full_name));

create table if not exists public.academy_subscriptions (
  id uuid primary key default gen_random_uuid(),
  customer_id uuid not null unique references public.academy_accounts(id) on delete restrict,
  plan text not null default 'Monthly',
  start_date date not null,
  expiry_date date not null,
  amount_paid numeric(12,2) not null default 0 check (amount_paid >= 0),
  payment_status text not null default 'Pending' check (payment_status in ('Received','Pending','Overdue')),
  payment_method text not null default 'Other',
  transaction_reference text not null default '',
  course_access text[] not null default array['Canadian French']::text[],
  account_status text not null default 'Pending Payment'
    check (account_status in ('Active','Pending Payment','Expired','Suspended','Cancelled')),
  admin_notes text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (expiry_date >= start_date)
);

create table if not exists public.academy_payments (
  id bigint generated always as identity primary key,
  customer_id uuid not null references public.academy_accounts(id) on delete restrict,
  amount numeric(12,2) not null check (amount > 0),
  paid_on date not null,
  payment_method text not null,
  transaction_reference text not null default '',
  notes text not null default '',
  confirmed_by text not null,
  created_at timestamptz not null default now()
);
create index if not exists academy_payments_customer_date_idx
  on public.academy_payments(customer_id, paid_on desc);

create table if not exists public.academy_admin_audit (
  id bigint generated always as identity primary key,
  customer_id uuid references public.academy_accounts(id) on delete set null,
  actor_username text not null,
  action text not null,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists academy_admin_audit_customer_date_idx
  on public.academy_admin_audit(customer_id, created_at desc);

-- Deny all direct browser/client access. The app's server-side service role is
-- the only principal allowed to read/write these records.
alter table public.academy_accounts enable row level security;
alter table public.academy_subscriptions enable row level security;
alter table public.academy_payments enable row level security;
alter table public.academy_admin_audit enable row level security;
revoke all on public.academy_accounts from anon, authenticated;
revoke all on public.academy_subscriptions from anon, authenticated;
revoke all on public.academy_payments from anon, authenticated;
revoke all on public.academy_admin_audit from anon, authenticated;
grant all on public.academy_accounts to service_role;
grant all on public.academy_subscriptions to service_role;
grant all on public.academy_payments to service_role;
grant all on public.academy_admin_audit to service_role;
grant usage, select on sequence public.academy_payments_id_seq to service_role;
grant usage, select on sequence public.academy_admin_audit_id_seq to service_role;


-- Safe for projects where the base migration was already applied.
alter table public.academy_accounts
  add column if not exists is_special_client boolean not null default false;
