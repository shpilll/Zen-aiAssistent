# Phase 8.5a local speech verification

The [approved plan](../superpowers/plans/2026-12-26-lifeos-phase8-5a.md) covers the change from `63bac5a` to code `6c38306`. CPU remains the default. The [CUDA overlay](phase7.md#optional-cuda-mode) is opt-in. The model, Russian decoding settings, sequential polling, timeouts, approval flow and database schema are unchanged.

## Procedure

On 26 December 2026 the isolated project `lifeos85a-ctrl-63bac5a` used the real API, PostgreSQL, a simulated Telegram transport and a blank model key. The same two locally synthesized Russian Ogg/Opus files and two corresponding text inputs were reused. Both speech inputs asked for the same task and next-day 19:00 deadline. The 8.2 fixtures were regenerated once. File and local multilingual small model hashes were checked across runs. No owner recordings were used.

Each row covers four API and bot restarts, each followed by five repeats. Cold means the first request after restart. Warm refers to the bot lifetime. The original implementation loaded Whisper even on repeats. Each attempt received a fresh update ID within a fresh group state, with previews cancelled and the task list checked empty. The same local timezone and relative date applied throughout. The test excluded Telegram transit, actual downloads and external model latency.

The order was original CPU (A), reusable CPU (B), original CPU again (A2) and reusable CUDA (C). All used faster-whisper 1.2.1, CTranslate2 4.9.5, PyAV 19.1.0, ONNX Runtime 1.32.0, two CPU threads, Russian, beam size 1, VAD and no timestamps. CUDA ran int8_float32 on a single 8 GiB GPU. The CPU image has no additional GPU runtime. A probe without cuBLAS failed, motivating the optional image dependency.

## Timing

Milliseconds, median / nearest-rank p95. The first-request p95 is the maximum of four. Repeat n is 20 per row. STT includes decoding, loading when needed and inference. Total includes the handler through simulated delivery. Components overlap.

| Series | Voice | First STT | Repeat STT | First total | Repeat total | Repeat load | Repeat inference |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | Short | 10689 / 13983 | 10168 / 17685 | 10951 / 14272 | 10274 / 17855 | 5283 / 9896 | 4532 / 6655 |
| A | Long | 12207 / 14775 | 11180 / 15059 | 12386 / 15061 | 11273 / 15203 | 4972 / 9447 | 5054 / 7228 |
| B | Short | 9512 / 9769 | 4024 / 4328 | 9655 / 9938 | 4136 / 4451 | 0 / 0 | 3992 / 4282 |
| B | Long | 9755 / 10080 | 4373 / 4774 | 9890 / 10331 | 4476 / 4906 | 0 / 0 | 4328 / 4720 |
| A2 | Short | 9449 / 9480 | 9179 / 9812 | 9619 / 9679 | 9267 / 9920 | 4348 / 5057 | 4182 / 4530 |
| A2 | Long | 9936 / 10575 | 9802 / 10467 | 10108 / 10804 | 9909 / 10598 | 5071 / 5814 | 4098 / 4504 |
| C | Short | 6488 / 7054 | 378 / 426 | 6687 / 7196 | 460 / 503 | 0 / 0 | 349 / 385 |
| C | Long | 5642 / 6767 | 655 / 768 | 5840 / 7021 | 780 / 897 | 0 / 0 | 591 / 699 |

Compared with A, B lowered median repeat STT by 60.4% and 60.9% and total by 59.7% and 60.3%. Median paired STT savings by cycle and repeat position were 6196 and 6612 ms. Initial A overlapped image builds. A2 measured lower baseline times. Against A2, B still saved 5183 and 5424 ms by paired median, with 56.2% and 55.4% lower STT medians and 55.4% and 54.8% lower total medians. CPU cold results were close to A2. Model reuse primarily benefits repeats. C lowered repeat STT medians another 90.6% and 85.0% relative to B.

Every series produced 24 correct short text previews. The 24 long texts and 48 voice attempts per series followed the assistant route and stopped with `no_key`, one adapter attempt each. No clarifications, tool calls or external model requests occurred in these groups. All voice attempts retained the expected task, day and hour markers. These totals measure the no-key response path. They cannot establish live preview accuracy or successful assistant latency. On CUDA 27 replies completed without a typing action, all within 743 ms. The timer starts inside handling and is cancelled before sending. No typing task survived a reply.

| Text total | Short first | Short repeat | Long first | Long repeat |
| --- | ---: | ---: | ---: | ---: |
| A | 160 / 291 | 81 / 101 | 161 / 497 | 89 / 169 |
| B | 306 / 416 | 227 / 305 | 184 / 524 | 97 / 291 |
| A2 | 280 / 289 | 200 / 207 | 173 / 186 | 93 / 120 |
| C | 254 / 299 | 191 / 230 | 160 / 188 | 106 / 189 |

The first B text run showed slower short previews, predominantly outside measured API time. A2 also slowed with the original code. An additional check alternated A/B then B/A twice per group against the same running API with disposable SQLite on tmpfs. For 20 repeats per input per build, short text measured 15.8 / 26.0 ms on A and 17.1 / 21.5 on B. Long text measured 53.0 / 68.8 and 50.9 / 74.6. No consistent direction emerged. This narrows the comparison to a low-I/O setup. The original variation remains unexplained. Text-only groups never start a Whisper child.

## Recognition quality

A separate 16-clip synthetic corpus ran in both dialogue orders, keeping follow-ups together. All 32 outputs after VoiceProcessor trimming matched the original CPU output byte for byte on both B and C. Each reusable model loaded once across 32 clips. The original loaded 32 times. Raw word edit distance was identical at 32 edits over 204 reference words for each mode, including numeral formatting. Scoring lowercased text, folded ё to е and tokenized words without punctuation.

With spoken numbers normalized, 12/16 distinct clips matched the entire normalized reference. Required phrase markers matched in 14/16. Both similar task names, the unqualified ambiguous hour, relative day correction, missing-title request and rename markers were retained. The marker checks covered 10/10 titles, 10/10 days, 10/11 time phrases and 3/3 correction cues (day, rename and hour). These categories overlap. Two short utterances missed their exact markers in every mode, an evening follow-up and cancellation. These are existing recognition limitations. No routing exceptions were added. The checks establish parity on these files only. Live owner speech remains unverified.

## Resource cost

Observed container memory peaks from Docker stats during the latency runs were 895 MiB (A), 947 MiB (B), 885 MiB (A2) and 734 MiB (C). Sampled CPU peaks were 262%, 276%, 273% and 336%, respectively, where 100% is one logical core. Monitoring began partway through A. Samples are observations, not enforced limits. GPU memory readings cover the whole device, including desktop use, peaking at 1683 MiB during C. Peak sampled GPU utilization was 83%.

The separate 32-clip run sampled cgroup memory after each request and after 60 seconds idle. A ended idle at 27 MiB, B at 667 MiB and C at 449 MiB plus device memory. B rose from 665 to 677 MiB before returning to 667 MiB, C from 447 to 459 before returning to 449 MiB. No OOM or continuing rise was observed in this bounded run. Keeping the CPU model costs about 640 MiB of idle memory on this test. Longer-term behaviour remains a pilot question.

## Recovery and regression

- A real child reused its PID for two clips. On both devices forced termination during idle caused a fresh load on the next clip. Stopping the process during a request triggered a test deadline, cleanup and successful recovery. Repeated shutdown left no child or temporary audio. Explicit CUDA without GPU access returned a safe unavailable error.
- Offline tests cover interrupted startup, writes and reads, duplicate cancellation, malformed frames, overflow, resource limits, disabled voice and shutdown. Independent review identified a pipe failure masking cancellation. Two failing cases reproduced it and passed after the cleanup fix. A follow-up review accepted the fix.
- Both rebuilt Telegram images passed 105 focused tests each under an external 120-second watchdog. A fresh no-key run on `lifeos85a-verify-6c38306` passed 504 tests in 284.753 s without skips. The PostgreSQL manual Telegram workflow passed separately. Counts overlap.
- A simulated Telegram replay against the isolated HTTP API and PostgreSQL covered timeout, typing cleanup, manual listing, clarification, text answer, cancellation, stale buttons, restart, duplicate updates and exactly one confirmed task. Captured logs passed synthetic marker and disposable token checks.

The owner test is separate. No live acceptance, pilot completion or authorization for 8.5b is implied.

## Additional timing details

Docker Desktop exposed 12 logical CPUs and 11.61 GiB RAM on a Xeon E5-1650 v4 host. No tighter per-container limits were set on the benchmark bot. GPU measurements used the optional overlay settings. For each stage the two pairs are first and repeat median/p95 in milliseconds, with the same sample sizes as above. Download and send measure simulated transport. A dash means no stage ran.

| Series | Group | Queue | Download | Decode | API | Render | Send |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | voice-short | 0.05/0.06 · 0.06/0.08 | 0.15/0.32 · 0.17/0.26 | 30.81/31.62 · 37.52/88.60 | 191.31/259.88 · 58.35/130.27 | 0.35/0.66 · 0.16/0.63 | 0.09/0.11 · 0.07/0.17 |
| A | voice-long | 0.05/0.07 · 0.06/0.10 | 0.17/0.22 · 0.21/0.30 | 47.58/68.48 · 73.38/99.25 | 141.94/253.79 · 64.64/125.62 | 0.44/0.59 · 0.19/0.43 | 0.10/0.12 · 0.06/0.11 |
| A | text-short | 0.05/0.07 · 0.04/0.06 | — | — | 74.05/93.33 · 13.36/19.89 | 0.32/0.39 · 0.22/0.30 | 0.12/0.14 · 0.06/0.09 |
| A | text-long | 0.07/0.11 · 0.05/0.08 | — | — | 123.41/208.10 · 52.53/124.77 | 0.22/0.30 · 0.12/0.22 | 0.06/0.15 · 0.05/0.10 |
| B | voice-short | 0.06/0.07 · 0.06/0.12 | 0.26/0.30 · 0.19/0.56 | 183.79/208.55 · 26.61/44.85 | 99.98/122.12 · 47.10/77.02 | 0.20/0.79 · 0.15/0.34 | 0.06/0.13 · 0.07/0.12 |
| B | voice-long | 0.05/0.08 · 0.06/0.11 | 0.20/0.38 · 0.22/0.37 | 184.81/201.27 · 57.73/114.68 | 104.18/158.16 · 57.34/79.36 | 0.20/0.21 · 0.16/0.26 | 0.06/0.17 · 0.05/0.09 |
| B | text-short | 0.05/0.07 · 0.05/0.08 | — | — | 85.87/108.72 · 16.23/22.63 | 0.28/0.30 · 0.23/0.40 | 0.09/0.17 · 0.07/0.13 |
| B | text-long | 0.05/0.13 · 0.06/0.08 | — | — | 124.82/158.90 · 68.72/83.26 | 0.21/0.27 · 0.13/0.22 | 0.07/0.07 · 0.07/0.10 |
| A2 | voice-short | 0.05/0.06 · 0.05/0.10 | 0.13/0.16 · 0.12/0.22 | 29.89/48.03 · 27.24/44.59 | 132.14/205.35 · 57.89/86.73 | 0.29/0.36 · 0.13/0.25 | 0.08/0.11 · 0.06/0.11 |
| A2 | voice-long | 0.06/0.07 · 0.06/0.10 | 0.22/0.25 · 0.17/0.40 | 61.19/72.63 · 59.08/72.41 | 134.54/180.99 · 54.50/89.59 | 0.23/1.52 · 0.18/0.41 | 0.07/0.11 · 0.07/0.12 |
| A2 | text-short | 0.05/0.06 · 0.05/0.08 | — | — | 82.87/94.21 · 19.41/23.78 | 0.42/0.53 · 0.24/0.36 | 0.10/0.14 · 0.08/0.12 |
| A2 | text-long | 0.05/0.06 · 0.04/0.07 | — | — | 124.89/129.60 · 51.38/69.70 | 0.19/0.32 · 0.12/0.24 | 0.10/0.21 · 0.06/0.12 |
| C | voice-short | 0.05/0.08 · 0.04/0.10 | 0.17/0.24 · 0.13/0.33 | 174.07/235.04 · 27.60/55.23 | 154.58/206.77 · 45.71/55.39 | 0.28/0.49 · 0.13/0.21 | 0.08/0.12 · 0.05/0.08 |
| C | voice-long | 0.05/0.08 · 0.05/0.08 | 0.22/0.27 · 0.23/0.42 | 192.29/204.52 · 60.68/91.38 | 152.78/215.41 · 51.98/122.86 | 0.34/0.71 · 0.16/0.27 | 0.08/0.71 · 0.05/0.08 |
| C | text-short | 0.05/0.07 · 0.05/0.08 | — | — | 81.49/101.23 · 15.89/24.23 | 0.26/0.31 · 0.24/0.31 | 0.08/0.10 · 0.08/0.13 |
| C | text-long | 0.08/0.09 · 0.05/0.07 | — | — | 123.24/149.10 · 62.27/138.94 | 0.22/0.23 · 0.16/0.22 | 0.07/0.11 · 0.07/0.11 |
