# Webhooks

A monitor with a webhook channel sends its new matches to your HTTPS endpoint as `POST` requests:

```
POST /your/path HTTP/1.1
Content-Type: application/json
User-Agent: episteme-search-webhooks/1 (+{{ brand.public_base_url }}/docs/webhooks)
Episteme-Event: monitor.matches
Episteme-Delivery-Id: dlv_…
Episteme-Signature: t=1796142120,v1=<64 lowercase hex characters>
```

`monitor.matches` carries `type`, `delivery_id`, `monitor_id`, `created_at`, 1 to 25 `matches`, `resume_after` and
`notices`; `monitor.ping` carries no matches. A body never holds the monitor's query or name. The body is built at
each attempt, so a document removed in between drops out.

## Verifying a delivery {#verify}

The signature is `v1` = the lowercase hex HMAC-SHA256 of `"<t>.<raw body>"`, keyed with the UTF-8 bytes of the whole
webhook secret (`whs_…`, shown when the monitor is created or its secret rotated). A receiver:

1. computes the HMAC over the raw body exactly as received and compares it with each `v1=` entry **in constant
   time**: for 24 hours after a secret rotation the header carries two entries, the new one first;
2. rejects a delivery whose `t` is more than 300 seconds from its own clock;
3. deduplicates on `Episteme-Delivery-Id` and on each match's `match_id`: delivery is at least once;
4. drops a delivered match whose document later answers 404: no recall event is sent, and the terms require it.

## Delivery {#delivery}

Any 2xx within 10 seconds is success; a redirect is a failure and is never followed, and the response body is ignored.
A failure is retried with backoff, honouring `Retry-After`, for at most 6 attempts; one delivery is in flight per
monitor, oldest first. A monitor whose deliveries keep failing is suspended, and your account page says why. Nothing
is lost: the matches stay readable with `GET /v1/monitors/{monitor_id}/matches`, the system of record.
