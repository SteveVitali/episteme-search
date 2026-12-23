# RB-C6-1 Sign-up wave

Spec Part 09 §9.13 (the RB-C6-1 row); Part 08 §8.1 (the sign-up gates), §8.12 (the alerts and commands; S-97). M4c.6.

## Trigger

`signups-hour` (more than 50 accounts in an hour), the global sign-up limiter refusing, or a farm of new accounts the
operator sees.

## Steps

1. `es-admin signup pause`: no sign-up is accepted until `signup resume`.
2. Lower the global budget: `[service] signup_global_interval_s` up and `signup_global_burst` down in
   `config/quotas.toml`, as a change deployed with RB-1.
3. `sudo es-edge block <cidr> --for 24h --reason <text>` for the source /24s (RB-13).
4. If it persists: raise the GitHub account age gate (Part 08 §8.1's 30 days): `es-admin policy set
   signup_min_github_age_days <days> --reason <text>`.
5. Terminate the farm's accounts: `es-admin account terminate <login or acc_id> --reason <text>`, each (its keys are
   revoked and its identity banned for 12 months).
6. When the wave is over: `es-admin signup resume`.

## Verify

- The sign-up rate is back under its alert: `signups-hour` stays quiet for an hour after `signup resume`.

## Record

`incident` in the operations log (RB-3's record): the wave's size, the blocks by count, the accounts terminated by
count.
