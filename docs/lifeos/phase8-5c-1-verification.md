# Phase 8.5c-1 · LLM evaluation

[Plan](../superpowers/plans/2026-12-29-lifeos-phase8-5c-1-llm.md) · [8.5a owner baseline](phase8-5a-deepgram-verification.md#owner-performance-acceptance) · [Offline scoring](../../backend/tests/llm_benchmark.py)

## Screening on 29 December 2026

A fresh synthetic PostgreSQL installation had no tasks and used Asia/Novosibirsk. The advanced AUTO path used the same prompts, tool definitions and frozen clock per scenario. The first request body excluding model was checked for equality. Follow-up data naturally varies by model. No real owner input, Telegram delivery, embeddings or business writes. A 25 s turn budget, two model calls at most, zero retries and 1,800 output tokens maximum were used for screening. The live default budget is 45 s. Each turn used a fresh provider. A wrapper buffered the response for HTTP status collection. These are elapsed times through the agent, excluding Telegram and STT.

Candidates were the current free router and all five distinct pinned :free IDs in the [catalog](https://openrouter.ai/api/v1/models) advertising tools, structured outputs and zero pricing. Moving aliases were excluded. The router can change its underlying model. The [free request allowance](https://openrouter.ai/docs/api/reference/limits) had 46 of 50 available before testing. The run stopped individual candidates on 429 and preserved a reserve for personal use. No paid routes or new keys.

| Route | Passed / scored | Median / p95 successful, s | Reported input / output tokens | Usage coverage, POSTs | Failures |
| --- | ---: | ---: | ---: | ---: | --- |
| openrouter/free | 3/6 | 10.41 / 14.68 | 147082 / 2748 | 7/9 | 2 timeouts, unstructured response to ambiguity |
| particle-ai/particle-1:free | 5/7 | 5.33 / 13.69 | 140874 / 1399 | 7/8 | unnecessary clarification on list, calendar 429 |
| nvidia/nemotron-3.5-super-vl:free | 5/7 | 8.26 / 21.32 | 198688 / 2851 | 9/9 | unstructured response to ambiguity, failed midnight preview check |
| liquid/lfm-3-1.7b:free | 1/2 | 4.44 / 4.44 | 19662 / 468 | 1/2 | task 429 |
| prime-intellect/intellect-4:free | 0/1 | — | — | 0/1 | 429 |
| z-ai/glm-5.3:free | 0/1 | — | — | 0/1 | 429 |

Token counts sum all reported usage, including unsuccessful turns and tool follow-ups. Missing usage is unknown. All samples are small, nearest-rank p95 equals the maximum. No statistical ranking or repeat stability claim. The first four matched cases ran in rotating order. Entries show seconds and outcome. A dash means not run.

| Route | Russian explanation | Exact preview | Ambiguous hour | Task list | Negation | Midnight | Calendar |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Router | timeout | timeout | 15.19 miss | 14.68 pass | 5.29 pass | excluded | 10.41 pass |
| Particle | 4.74 pass | 5.33 pass | 4.34 pass | 2.51 miss | 6.12 pass | 13.69 pass | 429 |
| NVIDIA | 3.26 pass | 13.15 pass | 4.08 miss | 7.94 pass | 21.32 pass | 14.97 miss | 8.26 pass |
| Liquid | 4.44 pass | 429 | — | — | — | — | — |
| GLM and Intellect | 429 each | — | — | — | — | — | — |

The router selected knowledge retrieval on the midnight case. The harness lacked an embedding adapter and stopped. This extra failed attempt has no complete timing or usage. Counting it as a failure gives 3/7. Subsequent runs used an explicitly disabled embedding adapter. On the common six completed scenarios the router passed 3/6 and Particle and NVIDIA each passed 4/6. A calendar rate limit counts as failure. Scoring checks Russian lexical markers, response type, tool name, title and instant where applicable. It cannot certify fluency or replace blind human review. The long advice, active correction and document-instruction cases remain outside this live sample. All ten fixtures are specified in the scoring utility.

## Decision and streaming

Keep the existing openrouter/free selection pending stronger evidence. No pinned candidate reliably handled all tool paths. Manual selection is documented in [README](../../README.md). A synthetic standby responding after one second could use only three remaining seconds of a four-second budget. No evidence justified production fallback. Default retries are zero. The same turn deadline includes tools and any explicitly enabled eligible retry.

On the same short Russian question AUTO sent 59,252 bytes, including 57,266 bytes of tools and 1,747 system bytes. Particle used 20,117 input tokens. Explicit CONVERSATION sent 834 bytes with 213 input tokens and 160 output tokens in 3.62 s. Its stream returned 429. NVIDIA used 145/120 tokens in 2.61 s without streaming. Its stream produced first nonblank text at 3.20 s and failed frame validation at 3.71 s (145/216 tokens). No valid streaming speedup. Telegram continues to send one finished reply, with typing feedback. No first-visible Telegram streaming time is claimed. Do not silently classify open-ended AUTO requests as tool-free conversation.

## Matched follow-up

Removing display labels reduced 22 AUTO tool schemas from 57,266 to 48,208 UTF-8 bytes (15.8%). Required title fields and validation stay intact. Instructions and tool results stayed unchanged. NVIDIA was the available contender for a paired retest. Particle returned 429 on its first retest. Each cell represents one run.

| NVIDIA scenario | Input before → after | Output before → after | Seconds before → after | Result |
| --- | ---: | ---: | ---: | --- |
| Exact deadline | 22071 → 19054 | 935 → 532 | 13.145 → 12.632 | Correct preview both times |
| Ambiguous hour | 22064 → 19047 | 209 → 287 | 4.084 → 5.466 | Free text miss → valid clarification |

The payload shrank consistently. Generation latency varied in both directions. No evidence supports a general LLM speedup or a full quality equivalence claim.

## Voice path through Telegram handling

Two synthetic Ogg inputs, real Nova-3 with opt-out and isolated PostgreSQL, simulated Telegram transport. No LLM key on this path. Before the change both recordings reached the model adapter once and failed without a key (1.213 and 1.761 s). These failures cannot serve as successful latency baselines. The four previous owner turns had different inputs and a median of 18.038 s.

| Audio | First requests, ms | Warm repeats, ms | Median / p95, ms | Correct previews within 5 s |
| --- | --- | --- | --- | --- |
| 5.07 s | 1632, 1623 | 989, 678, 665 | 989 / 1632 | 5/5 |
| 9.06 s | 1741, 1829 | 619, 597, 868 | 868 / 1829 | 5/5 |

Two fresh bot sessions per clip including the initial pilot. The second session included three warm repeats. All ten previews matched title, date and time without clarification, generation or business writes. Combined median 928.5 ms, p95 1829 ms. The 12 STT request cap includes the two baseline errors. Later guard refinements were checked offline. These timings exclude real Telegram transport and do not generalize to arbitrary voice prompts.

## Personal acceptance

Try short and polite long voice task requests with an explicit hour, inspect the preview, edit or cancel it. Check an ambiguous hour, a negated date, a list request and open conversation separately. Record whether the fields, confirmations and naturalness are correct alongside perceived latency. No change to Telegram concurrency, memory or retrieval.

## Technical verification

Code `3fdee17` on dev passed 530 no-key tests on fresh Compose project `lifeos-c1-full-2912` with PostgreSQL and 114 focused tests in the Telegram image. Independent review caught conflicting clocks, negation, competing days and a second imperative. Regression tests and focused re-review passed after fixes. Streaming tests cover truncated arguments, late tool frames, cancellation before execution and a credential split across deltas. Both synthetic projects were taken down.

The tested images started on lifeos-local with the same database container and Telegram state volume. Ready and authenticated task reads passed. Voice enabled, one poller, no restart or startup error markers. Active settings are openrouter/free, 45 seconds and zero retries. No backup, schema change or publication of 8.5c-1. Awaiting personal Telegram acceptance.

## 30 December follow-up · local discovery

Five owner voice turns on the previous build took 3.29–34.60 s. The LLM stage accounted for about 88% of combined processing time. No transcripts were retained. Owner feedback confirmed natural speech understanding but identified unstable response times.

On the isolated benchmark database we replayed the same Russian explanation, exact task, ambiguous time and empty task list (cases 0–3). These are text inputs after speech recognition. Each run used the same frozen clock, tool definitions within each variant, 25 s deadline, up to three generations and zero retries. The runner compared first request bodies excluding model. The real OpenRouter requests used synthetic inputs only. Scores require the expected outcome and Russian markers. A correct-looking free-text reply instead of a required structured clarification does not pass.

### Isolating prepare_command

The complete typed union advertises 36 operations in 36,419 bytes. Using only the original create_task type initially took 1,907 bytes. With all read tools unchanged this cut the catalog from 48,208 to 13,696 bytes. The intermediate variant was benchmarked without discovery on cases 0 and 1 only.

| Route and case | First POST input tokens before → restricted | Full turn seconds before → restricted | Outcome |
| --- | ---: | ---: | --- |
| Router explanation | 19,064 → 4,992 | 2.770 → 8.731 | Both passed |
| Router task | 19,077 → 6,346 | 3.574 → 6.581 | Both passed |
| Particle explanation | 17,090 → 4,992 | 4.075 → 12.095 | Passed → unnecessary clarification |
| Particle task | 17,095 → unknown | 6.571 → 0.700 | Passed → HTTP 429 |

The reduction in prompt size is reproducible. These single observations do not establish a latency gain. Router model identity may change between calls.

### Local discovery and free-model comparison

The first AUTO catalog is 5,496 bytes (−88.6%). Exact names load just the selected original action types or read tools. This avoids shipping a whole category when only one action is needed. No classification request, external search service, change to execution permissions or new dependency. See the [API contract](phase4.md#assistant-modes-and-streams).

| Route | Passes | Median / p95 of passing agent turns, s | Reported input / output tokens | Usage coverage | Failures |
| --- | ---: | ---: | ---: | ---: | --- |
| openrouter/free | 4/4 | 7.915 / 14.557 | 13,979 / 2,263 | 6/6 | None |
| nvidia/nemotron-3.5-lightning:free | 3/4 | 4.835 / 15.875 | 7,942 / 854 | 3/4 | Task list timeout |
| recursive/flint-v1.1:free | 0/4 | — | Unknown | 0/4 | Four timeouts |
| particle-ai/particle-1:free | 0/1 | — | Unknown | 0/1 | 429 |
| google/gemma-4-26b-a4b-it:free | 0/1 | — | Unknown | 0/1 | 429 |

All five were listed with tools and zero input/output rates. Candidates stopped on rate limit. Timings include tool execution and any follow-up POSTs. Non-streaming TTFT unavailable. The 25 s timeout applies to the benchmark only. No paid calls. No fixed model met all four criteria. Keep the existing router for personal testing.

| Router scenario | Seconds before → after | First POST input before → after | POSTs before → after | Outcome before → after |
| --- | ---: | ---: | ---: | --- |
| Explanation | 2.770 → 2.149 | 19,064 → 2,647 | 1 → 1 | Pass → pass |
| Task preview | 3.574 → 9.493 | 19,077 → 2,104 | 1 → 1 | Pass → pass |
| Ambiguous time | 8.643 → 6.336 | 19,061 → 2,418 | 1 → 1 | Plain answer → clarification |
| Empty list | 14.308 → 14.557 | 15,931 → 2,634 | 2 → 3 | Clarification → answer |

Across all four router turns, including misses, median was 6.109 → 7.915 s and nearest-rank p95 was 14.308 → 14.557 s. Correct-only median/p95 before was 3.172/3.574 s for just two cases. Total reported input fell 89,801 → 13,979 tokens (−84.4%) while output rose 1,642 → 2,263. The task preview alone used 1,575 output tokens on Liquid. The list traversed NVIDIA and Recursive across three POSTs. No proven tail latency or request count improvement. No paired Telegram or voice timing claim. This small screen cannot establish general quality or stability.

The metadata check accepted known names only. Some routed identities are missing. A synthetic no-key request against the isolated API emitted one cycle and zero POSTs without logging the probe text. No private requests were replayed.

### Follow-up checks

Runtime `df201b9` passed independent review and 114 Telegram checks. In a fresh no-key Compose project 537 of 538 tests passed initially. The Phase 5 fixture requested a hidden read directly. After adding the discovery step, all five tests of that module passed on the same isolated PostgreSQL, including unchanged retrieval and no-write assertions. Only the test fixture changed after the build. The final run below supersedes this intermediate result. Test containers removed. Local dev started with the same database and Telegram state, one poller, voice enabled, readiness and task reads verified. Owner testing followed on the updated builds.

## Final acceptance · 30 December 2026

The owner accepted 8.5c-1 after the task default and clarification fixes in `e731745` and the contextual deadline corrections in `3103a69`. Tests cover day-only deadlines, short replies to ambiguous hours, preserving minutes, switching intent and December–January revisions. Provider response time remains variable.

The final code at `3103a69` passed all 544 tests via `python -m unittest discover -s tests -q` in the fresh `lifeos-c1-publish-3012` Compose project with PostgreSQL and empty OpenRouter and Deepgram keys. The Telegram image passed 119 focused tests with networking disabled. Temporary containers were taken down. No working database changes, backups or restore drills. The separate seven-day pilot remains pending.
