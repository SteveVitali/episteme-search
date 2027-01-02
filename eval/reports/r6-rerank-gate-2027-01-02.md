# R6: row 9 again, the reserve included (§10.9)

Spread rule, read 2026-12-21T17:43:21Z before any Δ̂: sd(Δ_Opus - Δ_Luna) over the first 40 reference queries = 0.0943 (limit 0.06); m = 96 (grows). It is not read again: m stays as read, whatever the reserve shows.

Gate queries N = 265 (GS-T dev + test + reserve), reference queries m = 96; Δ̂ read 2027-01-02T01:29:22Z.

| reading | labels | Δ | lower bound (Δ - 1.645 sqrt Var) | worst slice holds | ships |
|---|---|---|---|---|---|
| uncorrected | Luna | +0.0583 | +0.0401 | | |
| corrected (the formula) | Luna, corrected by Opus on the slice | +0.0618 | +0.0384 | False | False |
| **deciding** (§10.8 'Luna fails') | Opus | **+0.0716** | **+0.0529** | True | **True** |

The gate: Δ̂ ≥ 0.03 and its lower bound > 0.0, and no tag slice of n ≥ 15 lowered by more than 0.03.

Worst slice (Opus): `deep-detail` n 31 mean Δ -0.0195.

| slice | n | mean Δ (Opus) |
|---|---|---|
| `broad` | 48 | +0.0797 |
| `deep-detail` | 31 | -0.0195 |
| `local` | 102 | +0.0637 |
| `rare-identifier` | 92 | +0.0270 |
| `style:agent` | 45 | +0.1637 |
| `style:entity` | 78 | +0.0447 |
| `style:keyword` | 76 | +0.0305 |
| `style:question` | 66 | +0.0879 |
| `time-sensitive` | 203 | +0.0971 |
| `topic:alaska-state-news` | 1 | +0.0282 |
| `topic:arts-and-entertainment` | 1 | +0.0043 |
| `topic:arts-culture` | 2 | +0.0000 |
| `topic:as-heard-on-npr` | 2 | -0.0522 |
| `topic:atlanta` | 1 | +0.0250 |
| `topic:baltimore` | 1 | +1.0000 |
| `topic:betting` | 3 | -0.0519 |
| `topic:business` | 1 | -0.1605 |
| `topic:business-and-economy` | 1 | +0.0419 |
| `topic:business-finance-and-tech` | 1 | +0.0000 |
| `topic:business-news` | 1 | +0.5490 |
| `topic:bwwtv` | 1 | +0.2681 |
| `topic:cabaret` | 1 | +0.2211 |
| `topic:chicago` | 2 | +0.2452 |
| `topic:cincinnati` | 1 | +0.2138 |
| `topic:clips` | 1 | +0.0000 |
| `topic:collectibles` | 1 | -0.0234 |
| `topic:college` | 6 | +0.1061 |
| `topic:college-football` | 2 | -0.0026 |
| `topic:colorado` | 1 | -0.0092 |
| `topic:comics` | 1 | -0.6309 |
| `topic:community-calendar` | 3 | +0.0250 |
| `topic:culture-npr` | 2 | -0.0503 |
| `topic:david-strom` | 1 | +0.3757 |
| `topic:detroit` | 2 | +0.0181 |
| `topic:entertainment` | 1 | +0.1868 |
| `topic:environment` | 1 | +0.0407 |
| `topic:environment-agriculture` | 1 | +0.0099 |
| `topic:europe` | 1 | +0.0427 |
| `topic:fantasy` | 8 | +0.1451 |
| `topic:football` | 2 | +0.0530 |
| `topic:gaming` | 2 | -0.5000 |
| `topic:government-politics` | 1 | +0.0385 |
| `topic:hppr-news` | 1 | -0.0557 |
| `topic:jazz` | 1 | +0.0507 |
| `topic:jenniferoo` | 1 | +0.1310 |
| `topic:kyle-becker` | 1 | +0.0340 |
| `topic:losangeles` | 1 | +0.0109 |
| `topic:maine` | 1 | +0.0871 |
| `topic:missouri-news` | 1 | -0.3869 |
| `topic:mlb` | 3 | +0.0489 |
| `topic:music` | 1 | +0.0000 |
| `topic:national-and-global` | 1 | +0.0505 |
| `topic:national-international` | 1 | +0.0047 |
| `topic:national-news` | 1 | +0.1417 |
| `topic:national-world-news` | 4 | +0.0073 |
| `topic:nba` | 3 | +0.2396 |
| `topic:new-jersey` | 1 | -0.0670 |
| `topic:news` | 43 | +0.0490 |
| `topic:news-from-npr` | 6 | -0.0141 |
| `topic:nfl` | 6 | +0.2070 |
| `topic:nhl` | 1 | +0.5338 |
| `topic:none` | 38 | +0.0847 |
| `topic:npr-breaking-news` | 2 | +0.0011 |
| `topic:npr-food` | 1 | +0.0181 |
| `topic:npr-headlines` | 1 | +0.2384 |
| `topic:npr-national-news` | 4 | +0.0871 |
| `topic:npr-news` | 29 | +0.1199 |
| `topic:npr-top-news` | 1 | +0.0000 |
| `topic:npr-top-stories` | 2 | -0.0285 |
| `topic:onsi` | 1 | +0.5067 |
| `topic:outdoors-leisure-and-sports` | 1 | +0.3600 |
| `topic:philadelphia` | 1 | -0.1514 |
| `topic:pismo-beach` | 1 | -0.0206 |
| `topic:player-news` | 11 | +0.0976 |
| `topic:podcast` | 1 | -0.0051 |
| `topic:politics` | 1 | +0.1353 |
| `topic:politics-npr-news` | 1 | -0.1243 |
| `topic:prediction` | 2 | -0.1025 |
| `topic:santa-barbara-south-coast` | 1 | +0.4912 |
| `topic:science-health` | 1 | +0.0207 |
| `topic:show` | 1 | -0.0064 |
| `topic:sports` | 21 | +0.0590 |
| `topic:television` | 1 | -0.0150 |
| `topic:the-conversation` | 1 | +0.1975 |
| `topic:the-show` | 2 | -0.0067 |
| `topic:uncategorized` | 1 | +0.0000 |
| `topic:weather` | 2 | +0.1087 |
| `topic:westend` | 1 | -0.0296 |

Rerank default: `rerank_enabled = true`. The two readings disagree; the Opus reading decides (Luna labels no gate input).
