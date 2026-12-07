# Outline trace

The brief's obligations (from the request and decisions D1–D21) and where the spec discharges each. Seeded at plan
time; O1 fills the "discharged by" column and O4 confirms it. Section numbers are those of
[episteme-search-spec.md](episteme-search-spec.md); its Appendix F says how each is met.

| id | obligation (from the brief) | discharged by | status |
|---|---|---|---|
| OL-1 | A much simpler, maximally cheap, micro-scale **live production** service, not a large-scale system (request) | §3.1, §3.13 (one VM, one Postgres); §9.1; §10.2, §10.5; §11.10 (out of scope) | discharged; O4 confirms |
| OL-2 | Core functionality: search, document contents, similar documents, Answer, Monitors, MCP (D6) | §1.2, §1.10 to §1.14; Part 05; Part 06; Part 07 | discharged; O4 confirms |
| OL-3 | Costs under about $100 a month, enforced, with tight LLM quotas (request; D7, D19) | §10.4, §10.5; §6.9, §6.10; §5.11; §9.2, §9.7 | discharged, with the residual §10.5 states (Q-46, Q-66); O4 confirms |
| OL-4 | Without boiling the ocean on implementation complexity (request) | §11.1, §11.2, §11.10, §11.11 | discharged; O4 confirms |
| OL-5 | Decomposable by `decompose-spec` and buildable by `orchestrate-build` (request) | §0.2; §11.2, §11.8 to §11.10; Appendix A | discharged; O4 confirms |
| OL-6 | A public free tier with GitHub sign-up (D1, D15) | §8.1 to §8.3, §8.6; §10.5 | discharged; O4 confirms |
| OL-7 | US news, 90-day window, CC-NEWS seed, Episteme corpus swappable later (D2, D8, D12, D14) | §2.4; Part 04; §3.5 (`window_days`, default 90), §3.12; §10.2 (Q-43); §11.12 | discharged; O4 confirms |
| OL-8 | Match Episteme's content posture: no verbatim article text in outputs (D9, D13) | §2.1 to §2.3, §2.5, §2.6; §1.9; §6.5; §10.11; §11.5 | discharged; O4 confirms |
| OL-9 | Episteme-native API at search.episteme.live, unlinked from any private input (D18, D20, D21) | §1.4 to §1.7, §1.15; §8.13; §9.3 | discharged; O4 confirms |
| OL-10 | Production-grade: tests, CI, observability, backups, security, runbook (D17) | §11.4 to §11.9; §9.4 to §9.13; §3.11; §8.4, §8.5, §8.12; §7.6; §10.6 to §10.15 | discharged; O4 confirms |
