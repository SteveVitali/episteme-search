# Legal

Episteme search is operated by {{ENTITY_NAME}}, an individual. One address, {{LEGAL_EMAIL}}, takes every kind of
request below.

## Documents

- [Terms of Service](/legal/terms)
- [Acceptable Use Policy](/legal/acceptable-use)
- [Privacy Policy](/legal/privacy)
- [Transparency](/legal/transparency): suppression counts per basis per quarter. Counts below 10 are shown as "fewer
  than 10". It names no document, outlet or requester.

Each document shows its effective date and links to its earlier versions.

## How requests are handled

- Every request comes by email. There is no web form.
- A person reads each request against the checklist of its kind and decides it. Nothing is decided automatically.
- The service sends no mail. We do not acknowledge requests and we do not announce decisions. The one exception is
  the reply to an incomplete DMCA notice, below.
- A removal covers only what the request lists. Removed content leaves search, summaries and Answers, and a restore
  from backup does not bring it back.

## Copyright notices (DMCA)

No designated agent is registered with the US Copyright Office yet. Send copyright notices to {{LEGAL_EMAIL}}.

A notice must contain the six elements of 17 U.S.C. §512(c)(3)(A):

{{DMCA_ELEMENTS}}

A notice removes only the URLs it lists.

Only a DMCA notice that lacks an element but identifies the work, the material and a contact gets a reply: one
message, listing what is missing. We take no action on it until the missing elements arrive. Nothing else is sent.

We terminate the accounts of repeat infringers.

## Publisher requests

A publisher may ask us to remove its pages, to keep them out of summaries and Answers, or to stop admitting the
outlet's pages. Send the request to {{LEGAL_EMAIL}}.

- It must come from an email address at the outlet's own domain, and that email must pass DMARC. This is the only
  proof we accept.
- It must state the domain, the scope (a URL, a path prefix or a host inside that domain) and the effect wanted.
- A scope outside the sending domain is refused.
- No reply is sent.

## Reports about AI output

Anyone may report a summary or an Answer that is wrong or harmful. Send the report to {{LEGAL_EMAIL}}.

- It must give the request id of the response, or the URL of the document, and say what is wrong.
- A person reads the output and its sources. The result may be that the summary is deleted, that the document is
  kept out of summaries and Answers, or that summaries are turned off for the outlet. A report on an Answer leads to
  the same steps on its sources.

## Privacy requests

- Users can export and delete their own data from the [account](/account) page. Questions go to {{LEGAL_EMAIL}}.
- A person named in an article, or their representative, may ask for removal at {{LEGAL_EMAIL}}. Give the URLs and
  the concern, for example personal contact data, a minor, or a sealed record. Each request is decided case by case.

## Abuse and leaked keys

- Report abuse of the service to {{LEGAL_EMAIL}}.
- Report a leaked API key at [/keys/report-leak](/keys/report-leak). A live key pasted there is revoked at once. The
  page answers the same way whatever you paste.

## Where the articles come from

- The service does not crawl. It fetches nothing from publishers' sites. There is no crawler and no crawler page.
- The corpus is Common Crawl's CC-NEWS, credited with thanks, over the last {{WINDOW_DAYS}} days. An article becomes
  unreadable {{WINDOW_DAYS}} days after its date and is deleted within 7 days after that.
- A page is in CC-NEWS only if Common Crawl's crawler, CCBot, was allowed to fetch it. To keep future pages out, a
  publisher adds `User-agent: CCBot` and `Disallow: /` to its robots.txt.
- The service does not read robots.txt, so a robots.txt change does not remove pages already here. To remove them,
  send a publisher request.
- The outlets covered are listed on [coverage](/coverage).
