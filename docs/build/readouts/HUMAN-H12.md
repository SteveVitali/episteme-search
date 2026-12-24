# HUMAN-H12 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H12: "the alert role address and the Cloud Monitoring app" — HP-11; Q-47; blocks H18; M4c.
Spec §9.13, launch checklist row HP-11: "alert role address, Cloud Monitoring app" — H12 — first deploy.
Spec §9.11, last paragraph: "Notifications go to an e-mail role address (Q-47; held in configuration outside the repository) and the Cloud Monitoring mobile app."
Spec Q-47: "Owner of the repository and OAuth app; alert address" — "the operator's own account; a role address kept outside the repository".
Spec §11.1, M4c entry: "H11, H12 and H15 before H18, the first deploy".
Marker `docs/tickets/69_HUMAN-H12__alert-address-and-monitoring-app.md`, exit criterion: "Both items ticked."
- The alert role address (Part 09 §9.11, §9.13 HP-11).
- The Cloud Monitoring app (Part 09 §9.11).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("during M4c, after HUMAN-H8 and before HUMAN-H18"): HUMAN-H8 answered (GATE DECISIONS 2026-12-22T22:13:24Z); HUMAN-H11 answered on the schedule, "Go on to H12, H15; H11 later (Recommended)" (GATE DECISIONS 2026-12-24T02:30:35Z), next → HUMAN-H12. Read 2026-12-24T02:33:12Z. Layer: live (trigger met).
- Both items: GATE DECISIONS and RETURN PASS hold no H12 words or row. In DEFERRALS, only D-M4c.3b-2 (V, OPEN, M4c.10's live alert path) names H12, as the source of "the configured address". The marker's two boxes are unticked. Read 2026-12-24T02:33:12Z. Layer: none (pending).
- Where item 1 goes: `ops/infra/es_infra/settings.py` lines 14–16, 37, 67, 87, 91 (`es-infra:alertEmail` is a required stack key, checked as an e-mail address; "is not set" refuses the program) and `ops/infra/es_infra/alerts.py` lines 1–5, 58–66, 84 (one e-mail notification channel `es-alert-email` from that key; A1 to A6 each notify every channel); `.gitignore` line 23 ignores `ops/infra/Pulumi.*.yaml`; ADR-075 decision 8. Read 2026-12-24T02:33:12Z. Layer: engineered (Pulumi mocks, `tests/unit/test_infra_alerts.py`).
- Where item 2 goes: `ops/infra/es_infra/settings.py` lines 15–16, 48, 103–105 (optional `es-infra:alertMobileChannel`, `projects/<id>/notificationChannels/<n>`, refused if malformed); `alerts.py` line 67 (added to every policy's channels when set). Read 2026-12-24T02:33:12Z. Layer: engineered.
- The Monitoring API: `ops/infra/es_infra/base.py` lines 14–19 (`APIS` includes `monitoring`; enabled by the program at H18's `pulumi up`). Whether it is already on in the H20 project was not read. Read 2026-12-24T02:33:12Z. Layer: engineered.
- Launch checklist: `ops/launch-checklist.md` line 27, HP-11 "open", unticked. Read 2026-12-24T02:33:12Z. Layer: n-a.
- No vendor or cloud probe: this session made no `gcloud`, `pulumi` or Monitoring call, read no stack file and learned no address. Read 2026-12-24T02:33:12Z. Layer: n-a.
- CI at the chain tip: `ci-boundary.sh --ticket M4c.9 --stack` read pass #80@ef95564 (images 51488500490; eval-replay 51488500533; test 51488500465). Read 2026-12-24T02:32:42Z. Layer: live.

<!-- agent-drafted:begin sha256=8d84932fb653572ec3f88d72d1f1028c0948d733bce5cf5067aeb0d6dc54a0bc -->
What the operator does to pass this row (marker HUMAN-H12; spec §11.8 H12, §9.11, §9.13 HP-11; Q-47).
(1) Item 1, the alert role address. Choose an e-mail role address under your own control, not a personal inbox (Q-47: "a role address kept outside the repository"), and make sure mail to it reaches you. §9.11 sends every notification of A1 to A6 there. It goes only into the stack configuration that the repository ignores (`ops/infra/Pulumi.<stack>.yaml`, gitignored), under your own login: `pulumi config set es-infra:alertEmail <address>`. Never in a committed file, CI or a log (I-8). The key is required: without it, H18's `pulumi up` refuses with "es-infra:alertEmail is not set". It also refuses an address that is not well formed. The program makes it the one e-mail channel, `es-alert-email`, and every policy notifies it (`ops/infra/es_infra/alerts.py`). Report it as done, provided: yes/no, never the address.
(2) Item 2, the Cloud Monitoring app. Install Google's Cloud Monitoring mobile app (§9.11) on your phone and sign in under the login that holds the project, so it can be a notification channel of that project. The program takes that channel as the optional stack key `es-infra:alertMobileChannel`, in the form `projects/<id>/notificationChannels/<n>` (`ops/infra/es_infra/settings.py`). When it is set, every policy notifies it too. When it is unset, only the e-mail channel is wired. Report it as done, provided: yes/no, never the channel number.
An ordering fact. The app's channel belongs to the project's Cloud Monitoring, and M4c.1's program turns on the Monitoring API at H18's `pulumi up` (`ops/infra/es_infra/base.py`, `APIS`). This session did not read whether the API is already on in the H20 project. Two ways fit the spec, and you choose: (i) item 1 now; install the app now; after H18's `pulumi up`, set `es-infra:alertMobileChannel` to the app's channel and run `pulumi up` again, so the six policies notify it. Item 2's box is ticked then. That is after H18 has started, and H18 itself is not held. (ii) Do both before H18: turn the Monitoring API on first, under your own login, then let the app register its channel and set both keys before the first `pulumi up`. Item 1 is needed before H18 either way. Live delivery is first seen at M4c.10 (D-M4c.3b-2: a planted breach's `ops.alert` sends one e-mail to the configured address).
The question at this boundary: (a) report the items now, in your words, and tick the marker's boxes as each is done (with (i) or (ii) for item 2); or (b) go on to HUMAN-H15 with H12 on RETURN PASS. HUMAN-H15 does not depend on H12, and H12 stays owed before H18 (its trigger), so (b) is not a deferral. Or (c) hold the chain here until H12 is done.
After the answer, the recorder copies your words to GATE DECISIONS, appends the Signature here (changing only the `Status:` line) and moves `nextTicket`. This draft proposes no answer and ticks no box. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->

- 2026-12-24T02:40:20Z: schedule answer only — "Go on to H15; H12 later (Recommended)" (operator, received 2026-12-24T02:40:05Z, chat). Not a signature: no item is reported or ticked; Status stays PENDING; H12 stays owed before HUMAN-H18.
