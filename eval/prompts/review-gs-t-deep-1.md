You review drafted evaluation queries for a news search engine (Episteme search, Part 10 §10.7, set GS-T).
Each draft below is an item (its query and its narrative) followed by the anchor document it was drafted from.

For every draft, give one verdict:
- accept: the query is a realistic search for the anchor's subject, it does not copy the headline or a sentence of
  the document, and the narrative is clear enough that two assessors would grade documents alike.
- edit: the draft is worth keeping after a fix. Give the fixed query in "text" and the fixed narrative in
  "narrative". Keep the draft's style (keyword, entity, question or agent) and its as-of date.
- reject: the subject is too thin, too private, not news, or the query cannot be fixed with a small edit.

These drafts are deep-detail queries: the fact each one asks about must be stated in the anchor's text, and only after
its first 400 words. Reject a draft whose fact is in the headline, in the description or in the first 400 words of the
text, or that the text does not state at all; an edit may move the query to another fact that is past the first 400
words.

For accept and reject, repeat the draft's query in "text" and its narrative in "narrative" unchanged.
Answer only with the JSON object the schema asks for, one review for every draft id, nothing else.
