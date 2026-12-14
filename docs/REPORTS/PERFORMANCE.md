# Local API performance and recovery

**13 December 2026 · Partial.** All 525 measured reads returned HTTP 200. At 100 concurrent requests the p95 latency reached 4.68 seconds, so the test stopped before the 250 request stage. The 1,000–1,500 concurrent user target remains unverified.

## Results on PostgreSQL 16.16

Three waves per stage, one request per task per wave. Latencies and the first successful health check after the stage are in milliseconds. The error rate counts transport errors and non-200 responses.

| Concurrent tasks | Requests | Seconds | Requests/s | Errors | p50 | p95 | p99 | Next health |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 25 | 75 | 4.41 | 17.0 | 0% | 1,089.5 | 1,520.6 | 1,542.3 | 13.3 |
| 50 | 150 | 5.90 | 25.4 | 0% | 1,394.9 | 2,086.0 | 2,181.5 | 19.2 |
| 100 | 300 | 11.89 | 25.2 | 0% | 2,344.5 | 4,679.9 | 4,986.3 | 18.1 |

| Tasks | CPU (% of one core) | Process peak RSS (MiB) | Peak checked-out DB connections | Pending deliveries after burst |
| ---: | ---: | ---: | ---: | ---: |
| 25 | 77.9 | 131.1 | 16 | 0 |
| 50 | 89.2 | 143.0 | 16 | 0 |
| 100 | 84.6 | 153.4 | 16 | 0 |

The 250, 500, 1,000, 1,250 and 1,500 stages did not run. External provider failures and outage recovery time are unmeasured. No provider calls or outages were simulated. The health column measures how quickly the API answered immediately after each burst. The delivery queue remained idle.

## Method and limits

- Windows, Python 3.13.2, one Uvicorn instance, Alembic through revision `e1ea541dc905` on a new temporary PostgreSQL cluster. The app and HTTPX driver share one process and event loop. CPU and peak resident memory include both and exclude PostgreSQL. Peak memory is the process high-water mark.
- One synthetic retailer, 40 products with offers, ten upcoming events and ten published articles. No real accounts or data. The runner warms each endpoint once and distributes requests evenly between `/api/v1/public/home`, `racing/events`, `news`, `pit-stop/products` and `sim-shepherds` under the same prefix. It does not render the website, exercise authenticated writes, or measure deployed infrastructure.
- Loopback only, no remote target option. The runner disables single-IP throttling, the embedded worker and dev authentication in the isolated process. It checks for non-200 results and a 15-second budget at wave boundaries. A stage p95 of at least 2,500 ms also stops the ramp. These are local safety limits. The runner caps open client connections at 200. Higher task counts would include client-side waiting and cannot certify equivalent site concurrency.

## Reproduce from the repository root

Use the API environment with its dependencies installed and a local PostgreSQL distribution containing `initdb`, `postgres` and `pg_ctl`. This run used the native binaries in `@embedded-postgres/windows-x64@16.16.0-beta.19`. Set `PG_BIN` to their directory.

```powershell
.\apps\api\.venv\Scripts\python.exe .\scripts\load_test_local.py --pg-bin "$env:PG_BIN" --max-users 1500 --rounds 3
```

The script creates an ephemeral database with random credentials, applies migrations, starts a local HTTP listener, prints JSON measurements and shuts down both services. Omit `--pg-bin` for disposable SQLite and use `--max-users 25 --rounds 1` for a small smoke test. SQLite results are a separate baseline.

## Findings and next checks

An initial run exhausted the portable server's 20 connections with a pool budget of 30. The runner now limits its pool to the smaller of 30 and the server's connection limit minus four. The measured run used ten pooled connections plus six overflow. Before deploying, budget all worker pools, administrative connections and other clients against the database limit. The benchmark leaves the application defaults unchanged.

Throughput flattened at about 25 reads/s while the pool reached its ceiling at every stage. Profile query counts and connection wait per route, including product and homepage queries, then repeat with the same fixtures. Use a separate generator and host monitoring on an isolated production-sized clone for sustained multi-user tests, including registration, chat, workers, provider failure recovery and the higher concurrency stages.

## Recovery evidence

A separate local PostgreSQL exercise on earlier revision `d1ea541dc904` used a custom-format dump without ownership or grants and restored it into a separate empty database with `pg_restore --exit-on-error`. The 52 application tables, one brand row and nine structural section rows matched. The dump SHA-256 was `7DB542E02F2705F491E8A43EEA2E8252604E7991C2A89B59F9DAEBA204854C39`. This benchmark applied the newer schema cleanly. A full production backup restore and timed failover remain unverified.
