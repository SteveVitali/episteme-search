# HUMAN-H6 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H6: "an evaluation Anthropic key in a workspace separate from the product's, local environment file only" — Q-27; blocks M3.9; GATE-G2; M4c.7 (R6).
Marker `docs/tickets/41_HUMAN-H6__evaluation-anthropic-key.md`, exit criterion: "Both items ticked."
- An evaluation Anthropic key in a workspace separate from the product's (Q-27).
- The key in the local environment file only, outside the repository (I-8; §11.4.6).
Added by the marker's Q-104 amendment: "confirm Astra's recorded price read and give its verdict (DEFERRALS D-M1.8c-1)".

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("before M3.9") — chain: M3.8 done (PR #48), `nextTicket` HUMAN-H6 — read 2026-12-15T23:46:51Z — layer: none (trigger met)
- Items 1 and 2 (the key, its workspace, its place; provided: yes/no) — no operator record in GATE DECISIONS or chat; the Anthropic account was not probed and the local environment file was not opened — read 2026-12-15T23:48:43Z — layer: none (pending)
- Item 2, the name the tooling reads — `eval/es_eval/keys.py`: `ES_EVAL_ANTHROPIC_API_KEY` from the operator's file, never the process environment — read 2026-12-15T23:48:43Z — layer: engineered
- Added item (Astra's verdict) and Anthropic's verdict — `eval/vendor_passes.toml`: both `pending`; run locally, `require_pass` refuses `gpt-6.2-astra` and `claude-opus-5-5`, and `spend.read_prices` gives neither a price, so no paid call to them is possible — read 2026-12-15T23:48:43Z — layer: engineered
- Vendor pages re-read — developers.openai.com (pricing; the `gpt-6.2-astra` model page; the reasoning and your-data guides), platform.claude.com (pricing; batch processing; workspaces), privacy.claude.com (articles 7996868, 7996866, 15425996), support.claude.com (9796807, 15425695) — read 2026-12-15 between 23:46:51Z and 23:48:43Z through a page-reading sub-agent — layer: agent-drafted
- CI at the chain tip — `ci-boundary.sh --ticket M3.8 --stack`: pass #48@9ab6b31 (test 49675921407; eval-replay 49675921323) — read 2026-12-15T23:47:36Z — layer: live

<!-- agent-drafted:begin sha256=c7dee068a4c8eae6b337803cb286f9227c17d963030a04883da5eafb9d69f888 -->
What the operator does to pass this row (marker HUMAN-H6; spec §11.8 H6, Q-27; DEFERRALS D-M1.8c-1). There are three parts, and one chat message can answer all of them.
(1) The key (marker items 1 and 2). In the Claude Console, create a workspace for evaluation only, not the default one and not the one the product's key will use (HUMAN-H11). Create an API key scoped to that workspace. Anthropic's docs now say a key can be scoped to one workspace or to the whole organization. Choose the workspace scope: an organization-wide key would not give the separation this row asks for, and it needs a workspace header on each request, which our client does not send. Add the key to the local environment file that already holds the OpenAI evaluation key, as one line named `ES_EVAL_ANTHROPIC_API_KEY`. Never paste the key in chat or in the repository. Keep the standard name `ANTHROPIC_API_KEY` unset, so no Claude Code session picks up a key (HUMAN-H5, REQ-F3-19). A monthly limit on the workspace is optional: the spec sets none for evaluation, and the tool's own stop figure is $22.52 over all evaluation vendors (§10.14).
(2) Two vendor verdicts. Both read `pending` in `eval/vendor_passes.toml`, and the tooling refuses both models until they read `pass`. The pages below were re-read on 2026-12-15 between 23:46:51Z and 23:48:43Z; paraphrased, not quoted.
Astra (OpenAI `gpt-6.2-astra`, the second answer labeler and the GA/GA-N reviewer). Price, per million input/output tokens up to 272K input tokens: $8 / $40, Batch $4 / $20, equal to the record. Above 272K it is $16 / $60; an answer label is assumed at about 5,500 input tokens, far below that. Capabilities: Responses, Batch and structured outputs are listed as supported; no deprecation notice on the model page. Effort: no page lists Astra's levels. They say only that `none` is rejected, and the reasoning guide names `xhigh` and `max` for GPT-6.3 Astra alone. So `xhigh`, the level our code sends, is still unproven for this model, and M3.9's first live call will show it. Data terms: unchanged from the pass confirmed at HUMAN-H4 (no training without opt-in; abuse logs up to 30 days; Batch and Files data kept until deleted). Not re-read today: the structured-outputs guide (last read by M1.8c). Verdict proposed: pass, on OpenAI's recorded conditions (`store: false` on every request; Batch files deleted after download).
Not in M1.8c's record: the reasoning guide now recommends `gpt-6.3-astra`, at the same token prices. This draft keeps `gpt-6.2-astra`, the operator's recorded choice (Q-104). Changing it would be a spec amendment before M3.9.
Anthropic (`claude-opus-5-5`, the product's model, called by evaluation with this key). Price: $4 / $20, Batch $2 / $10, equal to the record. Data terms: commercial API inputs and outputs are not used for training by default; sending feedback or opting in is the exception. They are deleted within 30 days, or kept up to 2 years if flagged for a usage-policy violation, as the record says; the page adds that safety classification scores are kept up to 7 years. Batch requests and results are stored up to 29 days and can be deleted earlier; our client has a delete step. Opus 5.5 is not on Anthropic's list of Covered Models, which carry extra retention rules. Verdict proposed: pass for the vendor and the model, on the recorded conditions (a separate evaluation key, never the product workspace's; LLM-eligible documents only).
(3) The next row. HUMAN-H7 (settling about 40 answer-label disagreements) comes next in the chain, but its work only exists after M3.9 pass 1 has run the pilot and exported the packets. The operator is asked for words to run M3.9 pass 1 next, with H7 kept under RETURN PASS, as was done for H5 and M1.9. M3.9 pass 1 makes the first paid Claude and Astra calls.
After the answer, the recorder copies the words to GATE DECISIONS, sets the two verdicts with their dates, closes D-M1.8c-1 and appends the Signature here. The marker's boxes are the operator's. Nothing in this block was confirmed by anyone when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
