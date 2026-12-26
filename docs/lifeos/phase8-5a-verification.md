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

With spoken numbers normalized, 12/16 distinct clips matched the entire normalized reference. Required phrase markers matched in 14/16. Both similar task names, the unqualified ambiguous hour, relative day correction, missing-title request and rename markers were retained. Two short utterances missed their exact markers in every mode, an evening follow-up and cancellation. These are existing recognition limitations. No routing exceptions were added. The checks establish parity on these files only. Live owner speech remains unverified.

## Resource cost

Observed container memory peaks from Docker stats during the latency runs were 895 MiB (A), 947 MiB (B), 885 MiB (A2) and 734 MiB (C). Sampled CPU peaks were 262%, 276%, 273% and 336%, respectively, where 100% is one logical core. Monitoring began partway through A. Samples are observations, not enforced limits. GPU memory readings cover the whole device, including desktop use, peaking at 1683 MiB during C. Peak sampled GPU utilization was 83%.

The separate 32-clip run sampled cgroup memory after each request and after 60 seconds idle. A ended idle at 27 MiB, B at 667 MiB and C at 449 MiB plus device memory. B rose from 665 to 677 MiB before returning to 667 MiB, C from 447 to 459 before returning to 449 MiB. No OOM or continuing rise was observed in this bounded run. Keeping the CPU model costs about 640 MiB of idle memory on this test. Longer-term behaviour remains a pilot question.

## Recovery and regression

- A real child reused its PID for two clips. On both devices forced termination during idle caused a fresh load on the next clip. Stopping the process during a request triggered a test deadline, cleanup and successful recovery. Repeated shutdown left no child or temporary audio. Explicit CUDA without GPU access returned a safe unavailable error.
- Offline tests cover interrupted startup, writes and reads, duplicate cancellation, malformed frames, overflow, resource limits, disabled voice and shutdown. Independent review identified a pipe failure masking cancellation. Two failing cases reproduced it and passed after the cleanup fix. A follow-up review accepted the fix.
- Both rebuilt Telegram images passed 105 focused tests each under an external 120-second watchdog. A fresh no-key run on `lifeos85a-verify-6c38306` passed 504 tests in 284.753 s without skips. The PostgreSQL manual Telegram workflow passed separately. Counts overlap.
- A simulated Telegram replay against the isolated HTTP API and PostgreSQL covered timeout, typing cleanup, manual listing, clarification, text answer, cancellation, stale buttons, restart, duplicate updates and exactly one confirmed task. Captured logs passed synthetic marker and disposable token checks.

The owner test is separate. No live acceptance, pilot completion or authorization for 8.5b is implied.
