# Network tests

The only place a test marked `network` may live (spec §11.4.3; ADR-002). The default selection excludes the mark;
each subdirectory belongs to the one job of spec §11.6 that selects it:

| Directory | Job |
|---|---|
| `extraction_gate/` | `extraction-gate` |
| `eval_replay/` | `eval-replay` |
| `nightly/` | `nightly` |

The marker audit (`tests/support/netguard.py`) fails the session when a `network` test sits anywhere else. No
third-party article text, HTML or headline is committed here or anywhere (I-6).
