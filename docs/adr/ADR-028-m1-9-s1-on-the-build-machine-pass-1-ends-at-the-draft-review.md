# ADR-028: M1.9: S1 on the build machine, its anchors, and pass 1 ending at the GS-T draft review

- **Status:** Accepted
- **Date:** 2026-12-08
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-01, REQ-D3-03 (GS-T clause), REQ-D3-15, REQ-F3-09, REQ-F3-19 (served); REQ-C2-09,
  REQ-D3-10, REQ-D3-14, REQ-F3-10, REQ-F3-11 (pass 2's)
- **Spec:** Part 10 §10.6, §10.7, §10.8, §10.14; Part 11 §11.2 ("Two passes"), §11.4.6; Part 04 §4.3, §4.6

## Context
M1.9 runs the first search evaluation on real data. M1.8b shipped the tools offline and assumed a Linux build
machine where the extract service's socket sits at `/run/extract/extract.sock`. The build machine is the operator's
macOS workstation: the extract service can only run in its container (the sandbox's first line, Part 04 §4.6), and a
Unix socket inside a container's volume is not reachable from the host. The disk has about 12 GB free. The contract
orders pass 1 as S1, golden-set drafting with GS-T review and GS-U confirmation packets, then pools judged by Luna and
the reference slice and retest exported; but §10.8 draws the reference slice as "a seeded sample of the 96
non-reserve queries" of GS-T, and GS-T exists only after the Opus draft review of the drafts, which is one of the
operator's sessions (HUMAN-H5). The spec also leaves three inputs of the drawing open: the day of an anchor, the topic
that the 25% topic cap reads (S1 stores none), and which labeler a label made by construction carries (GS-K).

## Decision
1. **Topology.** The evaluation database runs in its own container from the product's `es-db` image, with its own
   volume and a loopback port. The extract service runs in its own container from the app image built at the pinned
   commit, exactly as the product runs it (no network, read-only root, every capability dropped, its own uid, a tmpfs
   socket volume). A relay container shares only that socket volume and exposes it on a loopback port; a relay on the
   host presents it as a Unix socket. `es-eval s1 build` and `s1 rematerialize` take `--extract-socket` (default: the
   product's path). The relays carry bytes only; they are operating scripts outside the repository.
2. **S1's days.** M1 started on 2026-12-03 (M1.1a, `BUILD_INDEX.md`), so the latest 21 complete days at least 3 days
   old are 2026-11-10 to 2026-11-30, and W = 2026-12-01T00:00:00Z. A CC-NEWS file belongs to the UTC day of its
   file-name timestamp (A1's convention): 245 files. The 7 days after S1, which GS-U draws from, exist.
3. **Pins and resume.** S1 is built at the commit that carries the tool fix (6a4b746), `trafilatura-2.0.0/default-v1`,
   registry version 2 and space 1, from a detached worktree at that commit, so this ticket's later commits never stop
   a resume (`s1 build` refuses any other commit). `ingest_file` jobs run one at a time, as the product's ingest slot
   runs them (`es.worker.kinds`: slot size 1); a parallel build would make S1 a corpus the product never makes.
4. **Re-materialization reads a seeded sample** (`s1 rematerialize --sample N --seed S`): re-reading every record
   would copy the whole snapshot into the 97-day store, more than the build machine's free disk.
5. **Anchors.** An anchor's S1 day is the UTC date of its `published_at`; an eligible document published outside the
   21 days is no anchor. Anchors come from local, state and national outlets only (§10.7's scope classes; wire and
   government outlets anchor nothing). The topic is the first worded section of the URL path (`/sports/…` →
   `topic:sports`; dates, numbers and the slug skipped; `topic:none` otherwise).
6. **Pass 1 ends at the GS-T draft review.** Pass 1 builds S1, its manifest, the re-materialization check and the
   determinism check, drafts GS-T with Luna, commits the drafts as a golden file at stage `draft`, and exports the 10
   draft-review packets. The operator's first sitting reviews them. The next pass imports the reviews, freezes GS-T,
   draws GS-K, GS-M and GS-U, pools and judges with Luna, and exports the reference slice and the GS-U confirmation
   packets; the retest follows at least a day later (§10.8). Pass 2 is therefore itself split by a sitting, which the
   contract's Notes allow ("that is still pass 2, with its own deferral if the sittings are not done").
7. **GS-K's labeler is the operator's question.** §10.7's `labeler` vocabulary (`judge`, `reference`, `consensus`,
   `operator` with a settlement) has no kind for labels made by construction (GS-K: the anchor and its syndication
   group). GS-K is not committed until the operator rules (a deferral names it); no label is recorded as an operator's.
8. **Drafting.** The drafter sees the 2,000-word judge view (§10.8's deep-detail length; the 600-word view cannot show
   whether a fact sits past the first 400 words, and GS-T needs 20 deep-detail items). A draft whose query or narrative
   holds its anchor's headline, or 8 consecutive words of its headline, description or body, is dropped before it is
   written (§10.6 "No headline is committed"; `text` and `narrative` are exempt from the prose lint). The draft file
   and the run report are written after every paid call; a rerun drafts only what is missing, on the same manifest.
9. **Authored prompts** are committed under `eval/prompts/`: one GS-T drafting prompt a style
   (`draft-gs-t-<style>-1`, "one drafting session per style asks for it") and the Opus review prompt `review-gs-t-1`.
10. **The determinism check** (REQ-D3-01, "two runs give identical ranked ids") runs a seeded sample of S1 headlines,
    read at run time and never stored, through the product's pipeline twice in `lexical`, `hybrid` and `hybrid` with
    rerank; the first two must be identical, the third is reported (rerank scores come from Voyage at call time). The
    sample holds LLM-eligible headlines only (a denied document's headline is never sent to Voyage), each run builds
    its own pipeline (so both embed the query), and a run counts only when served in the mode asked for at S1's
    watermark.

## Consequences
- S1 is the product's own pipeline at the pin, on the build machine, as §10.6 and §11.4.6 require; the extract
  sandbox keeps its container. A resume after a crash or a later commit is safe.
- The operator gives three sittings instead of two (review; slice and GS-U confirmation; retest a day later). No Opus
  label is spent on a query that the review rejects or edits, and the reference slice is a sample of the frozen set, so
  the corrected rerank estimator of §10.9 keeps its meaning.
- The topic tag is coarse: sites that put everything under `/news/` give one large topic, which the cap then limits.
- GS-K waits on a ruling; ρ and the known-item MRR are pass 2's anyway.

## Alternatives considered
- **Run the extract service on the host:** no container, so no first line of the sandbox, and macOS resource limits
  differ from the product's; refused.
- **Run the build inside a container:** the build checks its commit with `git`, which the product image lacks, and
  `eval/` is not in the image; the relay is smaller.
- **Parallel `ingest_file` drains:** about four times faster, but races between files that the product never runs.
- **Export the reference slice from the drafts in pass 1:** about 4 in 10 drafts do not reach the frozen set (1.6
  drafts a kept item, then the selection), so those Opus labels would be lost and redone, and edited queries would
  carry labels for text they no longer have.
- **Label GS-K with `operator` and a settlement:** it would record an agent-made label as the operator's.

## Revisit trigger
The build machine moves to Linux or to a VM (the socket default then serves); the spec names a labeler for
constructed labels or a topic source; or a pass finds S1 short of §10.6's derived size by more than its range.

Superseded in part by ADR-031 (2026-12-09): decisions 3 and 6.

Superseded in part by ADR-032 (2026-12-09): decision 7.
