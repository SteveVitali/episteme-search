# Coverage

The corpus is US English-language news from **Common Crawl's CC-NEWS**, credited here as the seed corpus
([commoncrawl.org](https://commoncrawl.org)). This service has no crawler of its own: nothing is fetched from a
publisher. The [coverage page](/coverage) lists the outlets in the corpus, their document counts over the window, and
the outlets that are not in it.

## Lag {#lag}

CC-NEWS coverage is roughly **3 hours behind publication at the median, and up to a day at the 95th percentile**: a
page is captured about 1.5 hours after it is published, and its file is published 1 to 1.5 hours later. Every
response's `freshness.ingested_through` says how far ingest is complete.

## Exclusions {#exclusions}

The corpus **excludes publishers who block Common Crawl's crawler, CCBot**: a page appears only if CCBot was allowed
to fetch it. Many national outlets block it, so they are absent until Episteme's own corpus arrives. Aggregators and
non-English outlets are excluded by policy, and wire copy and paywalled pages carry metadata and a teaser only.

## How a publisher blocks CCBot {#ccbot}

Common Crawl's crawler identifies itself as `CCBot` and honours robots.txt. A publisher who does not want its pages in
CC-NEWS, and therefore not in this service's future captures, adds to its robots.txt:

```
User-agent: CCBot
Disallow: /
```

The outlet registry is frozen and nothing here re-reads robots.txt; to ask for removal of what is already indexed, see
the legal pages linked from every page's footer.
