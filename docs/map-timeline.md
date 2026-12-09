# Map timeline: `/stations/historic/`

Proof of concept to explore the idea and start a conversation (Dec 2026, branch `poc/map-timeline` here and in
winds-mobi-client-web). The web map gets a
timeline: slide back through the last days and watch every station's arrow change. Station details can't be
opened while it's on.

## Why a new endpoint

`/stations/` only returns each station's latest measure, and `/stations/{id}/historic/` is one station at a time.
Replaying the map needs the history of every station on screen (500+) at once. Measures live in one Mongo collection
per station (written by winds-mobi-providers, deleted after 10 days), so the endpoint runs one aggregation per
station, concurrently. The API serves at most the last 7 days.

## Format

`GET /stations/historic/?ids=…&before=<unix ts>&duration=<s>&interval=600`

```json
{"start": 1796793600, "interval": 600, "keys": ["w-dir", "w-avg", "w-max"],
 "stations": {"holfuy-1293": [[null, 283, 285], [null, 4, 9], [null, 9, 15]]}}
```

- Measures are grouped into steps of `interval` seconds (each ending on a multiple of `interval`; the last measure
  in a step wins), so every station shares one time axis and no timestamps are sent: value `i` is at
  `start + i * interval`, `null` where the station had no measure.
- Column-wise, keys named once. Only what a map arrow needs: direction (°), average and max wind (km/h, rounded).
- The client finds a station's value at time `t` by index (`(t - start) / interval`), walking back over `null`s.

## Size

One day of the Switzerland map (519 stations, 10-minute steps):

| Raw | gzip |
|---|---|
| 778 KB | 162 KB |

For comparison, production (Caddy compresses with zstd/gzip): the normal map is ~12 KB, opening a station
(its info plus ~5 days of history) ~10–12 KB.

## Later: make it smaller (decided, not done yet)

Measured on the same day:

| Change | gzip | Gain |
|---|---|---|
| Round direction to 10° (36 directions): invisible on an arrow | 125 KB | −23% |
| Send `w-max` only when asked (`include-gusts`): the client needs gusts only for its "gusts outline" setting, off by default | 119 KB | −27% |
| Both | ~90 KB (estimated) | ~−45% |

Not worth it:

- Trimming leading/trailing `null`s (with an offset): 160 KB. gzip already handles runs of `null` (27% of steps are
  empty).
- Binary, one byte per value, base64: 138 KB, but needs custom decoding. JSON arrays plus the server's compression
  are the better trade.
