-- Apply in the intended Supabase project before enabling live upserts.
create table if not exists public.up_2022_assembly_results (
    election_year integer not null check (election_year = 2022),
    ac_number integer not null check (ac_number between 1 and 403),
    ac_name text not null,
    winner_name text not null,
    runner_up_name text,
    party text not null,
    votes_secured integer check (votes_secured >= 0),
    margin integer check (margin >= 0),
    symbol text,
    pdf_page integer not null check (pdf_page >= 1),
    verification_status text not null check (verification_status = 'VERIFIED'),
    review_notes text,
    source_urls jsonb not null check (jsonb_typeof(source_urls) = 'array'),
    primary key (election_year, ac_name)
);

alter table public.up_2022_assembly_results enable row level security;

revoke all on table public.up_2022_assembly_results from public, anon, authenticated;
grant select, insert, update on table public.up_2022_assembly_results to service_role;
