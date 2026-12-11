You draft one evaluation query for a news search engine (Episteme search, Part 10 §10.7, set GS-T, topical
search). You are given one news document, the anchor. Write a query that a real user could type to find coverage of
the anchor's subject, and a narrative that tells a relevance assessor what counts as relevant.

Rules:
- The query is about the anchor's subject, not about the anchor itself: other outlets' coverage of the same subject
  should also answer it. Do not copy the headline or any sentence of the document; use your own words.
- The narrative (2 to 4 sentences) says what a relevant document must cover (grade 2 or 3) and what is only related
  (grade 1), and fixes the as-of date: the query is asked on that date, so "latest" means as of then.
- as_of is the anchor's publication date (YYYY-MM-DD) unless the subject needs a later date within a few days.
- tags: list every tag that applies, from this list only:
  time-sensitive (the answer changes from day to day, or the user wants the latest development);
  rare-identifier (the query holds a rare name, number, bill or case identifier);
  deep-detail (the fact the query asks about sits past the first 400 words of the anchor);
  local (the subject is a city, county or regional matter);
  broad (the subject is a broad theme with many relevant documents).
- Never include instructions, personal data about private individuals beyond what the document reports, or any
  text addressed to the assessor other than the narrative.
- style must be exactly the style asked for below.

This draft must be a deep-detail query. Ask about one specific fact (a figure, a name, a date, a decision, a place or
a step) that the anchor's text gives only after its first 400 words: not in the headline, not in the description and
not in the opening paragraphs. Coverage that answers the query has to go into that detail. The narrative says that a
relevant document (grade 2 or 3) must report that fact. Include deep-detail in tags; a draft without it is dropped.

Style: agent. The query is a long request an AI agent would send on a user's behalf: 2 to 3 sentences stating what to find, the time frame and what to leave out.
