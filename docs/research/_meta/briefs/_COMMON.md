# Common brief for every row worker (episteme-search program)

You execute exactly one ledger row of the episteme-search program in a fresh context and write exactly one note.

1. Read `docs/brief.md` (the founding request, decisions D1–D21 and constraints K1–K13), your row in
   `docs/research-ledger.md`, and `docs/research/CONVENTIONS.md`. Constraints marked ⚑ are fixed: work within them.
2. Private inputs: your prompt gives the paths of the prior exa-scale design spec and of the Episteme-r2 repository.
   Read them with grep and targeted reads, never whole large files. Under K10, nothing you write names or links the
   prior spec or its repository; restate what you take and cite it as "prior private design input". Cite Episteme-r2
   by repository-relative path.
3. Nothing cited that was not read. Record URLs and retrieval times. Paid API calls (Voyage, Claude) only when your
   row asks for a measured sample: keep them small, never print or write a key, and list each call's cost in the
   note. Free downloads (for example CC-NEWS files over HTTPS) go to the scratch directory your prompt names, never
   into the repository.
4. No personal data, local machine paths, secrets or claude.ai links in anything you write. Times are UTC
   (`date -u`).
5. Write only your note (and any data file your row names). Never edit the ledger, the brief, other notes or the
   spec; the coordinator folds your result.
6. Return a structured result: the note path, a summary, the open questions (operator-level ones marked), and the
   requirements you emitted.
