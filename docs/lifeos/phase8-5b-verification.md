# Phase 8.5b · Telegram responsiveness

[Approved plan](../superpowers/plans/2026-12-30-lifeos-phase8-5b.md) · [Telegram contract](phase7.md#independent-reads-and-update-order)

## Timing comparison

The Telegram baseline was the deployed `3103a69` image, whose bot code matches the published `fa2a591`. The candidate used the same image with the updated backend mounted read-only. Tests exercised the poller, ingress, actual SQLite receipt store in temporary directories, task list rendering and asynchronous send stub. No external API or owner data. Both runs injected a 10 s wait and measured a single `/tasks` response. Each scenario ran 20 times in sequence per version with isolated pollers. The two scenario series ran concurrently. Median and nearest-rank p95 are in milliseconds.

| Scenario | Before, arrival to send | After, arrival to send | Before, local queue | After, local queue |
| --- | ---: | ---: | ---: | ---: |
| Voice recognition and read in the same batch | 10053 / 10108 | 46 / 84 | 10041 / 10073 | 31 / 58 |
| Read arrives 100 ms after a slow model turn starts | 9970 / 10043 | 320 / 338 | 0.07 / 0.09 | 0.16 / 0.23 |

Every trial produced exactly one task-list reply. The original poller does not fetch a later batch while busy. Queue time starts at receipt by the poller, so it misses that wait. Arrival-to-send includes it. This benchmark excludes Telegram network delivery and real inference time.

A separate stress check ran 20 isolated bot instances simultaneously per scenario. Same-batch p95 arrival to send fell from 10431 to 2125 ms and local queue p95 from 10309 to 2105 ms, exceeding the one-second queue goal under this artificial load. Later-batch p95 arrival to send fell from 10835 to 770 ms. This setup models contention between many installations on one host. The single-owner schedule above met the queue target.

## Safety and verification

Review covered sender and private chat validation, concurrent duplicate claims, ordering around writes and cleanup on cancellation. Tests exercise delayed reads, nonconsecutive IDs, full storage, the 100-update window, redelivery after partial completion, restart with the same SQLite database, preserved draft state and duplicate confirmations. No new data store, persisted messages or credentials. Existing limits on voice replay and in-memory state remain in force.

## Owner retest

1. Ask a long voice question and immediately send `/tasks` and `/stats week`. Reads can finish while the answer is pending.
2. While the bot is asking about an ambiguous hour, send `/tasks`, then answer the time question. Verify the same task and date.
3. Confirm a card, then request `/tasks`. Verify a single saved item. A repeated button must not create another record.

## Technical result

Code `8f3224a` passed 553 no-key tests with PostgreSQL on fresh Compose project `lifeos-85b-speed-3012` and 128 focused Telegram image tests. The synthetic project was taken down. The local deployment uses the tested images, unchanged database container and Telegram volume, and one poller. Readiness, authenticated task listing and voice settings passed. Owner accepted the phase.

## Owner acceptance

On 31 December 2026 an isolated replay on the checked Telegram image reproduced the distinction. Start a voice task for tomorrow at seven, then send `/tasks` and reply «Вечера». The preview preserved the title and day at 19:00 without a model call or write. Repeating the same initial request and pressing «Задачи» replaced the pending deadline with navigation and cleared both the day and the proposed hour. Track restoration after browsing in Phase 8.3. Until then use `/tasks` during a clarification.
