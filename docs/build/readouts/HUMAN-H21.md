# HUMAN-H21 readout
Status: SIGNED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
All three items ticked with `date -u +%F` and an evidence pointer, and the readout names the pinned commit. M0.4, M0.6, M0.7, M0.9 and M3.5 then port at that commit.

## Evidence (per item: source, `date -u` of the read, layer reached)
- Read access: given by the operator in chat (below). The repository is private on GitHub, and the build machine's GitHub login can read it. Read 2026-12-03T04:53:26Z. Layer: live.
- Commit: 7f69402d120c8fddb40e2c7ac20112b30aee2550, pushed to the remote (4 remote branches contain it). Read 2026-12-03T04:53:26Z. Layer: live.
- Paths: 13 of 13 named files and 11 dedup files found at the pin with git ls-tree; identical at e1a536ed. Read 2026-12-03T04:53:26Z. Layer: engineered.

<!-- agent-drafted:begin sha256=3ea7d2676cbf0a2936af9380b2aad2386e89c908649729e1d3d1dc99ec90c771 -->
Access: build sessions read Episteme from a fresh clone of SteveVitali/Episteme or a fresh worktree, never the operator's live checkout of the in-progress Episteme build. Pinned commit: 7f69402d120c8fddb40e2c7ac20112b30aee2550 (2026-12-01), the commit spec §11.12 cites. The research's e1a536ed is its ancestor, and the ported files are byte-identical at both. Ported paths, all present at the pin: rights/RightsSignalParser.scala; extraction/{AccessRouting,ContentQualityGuard,MetadataExtractor,NearDup,QuoteExtractor,ExtractionConfig}.scala; pipeline/frontier/UrlCanonicalizer.scala and its spec; pipeline/dedup/ (11 files); sidecar/extraction/{extractor.py,benchmark_gate.py,configs.json,gate.json}. M0.9's GoldenExample source and M3.5's cue-list source are checked by those tickets at the pin.
<!-- agent-drafted:end -->

## Signature
Operator decision (verbatim, received 2026-12-03 via chat): "You can set up the private repo and that build agents have access to episteme (they can either look at the in-progress build at ~/Episteme-r2 or clone SteveVitali/Episteme or create fresh worktrees of it locally themselves)."
Operator decision (verbatim, received 2026-12-03T04:53:26Z via chat), answering the recommendation to pin 7f69402d and keep Voyage: "I think we should stick with your recs."
Signed by: the operator. Recorded by Claude Opus 5.5, which does not sign.
