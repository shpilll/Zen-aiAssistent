# Phase 8.5a · Deepgram Nova-3 verification

[Approved plan](../superpowers/plans/2026-12-27-lifeos-phase8-5a-deepgram.md) · [Telegram contract](phase7.md#optional-voice-input) · [Recovery](local-operations.md#voice-upgrade-and-recovery) · [Whisper comparison](phase8-5a-verification.md)

## Scope

Development on the original dev checkout. Performance acceptance, publication and the seven-day pilot are separate decisions. The timing runs use an isolated API and PostgreSQL, temporary SQLite and simulated Telegram. No personal recordings were used. No billing settings changed.

## Technical checks

- Code `1883001` on dev. Fresh project `lifeos85dg-reg2-2701` with both provider keys verified empty. All 511 tests passed in 360.666 s, zero skips. Two Telegram PostgreSQL tests passed separately in 3.926 s. The offline Telegram image passed 108 focused tests in 8.612 s including real PyAV decoding. Counts overlap. Backup validation passed with its own test port. The earlier harness inherited a port override and was corrected before the fresh run.
- Targeted checks cover conditional owner writes, missing credentials, private-chat admission, malformed and forwarded commands, old and superseded cards, cancellation, delivery loss, duplicate updates, restart, false durations, corrupt Ogg, HTTP failures and reflected credentials. The credential and transcript canaries were absent from the checked logs. Independent reviews identified a reflected-secret path and stale consent after restart. Regression tests reproduced both and the fixes passed re-review.
- The old pinned images restored the synthetic 0020 snapshot in a separate project. A second restore upgraded to 0021. A third recovered the new snapshot with the changed 41-second duration limit and disabled voice. All nine pre-existing PostgreSQL rows matched. The source contained no PostgreSQL approval rows. SQLite integrity, old duplicate recognition and one-use button redemption passed. No provider credentials appeared in either manifest or portable configuration. See the [recovery procedure](local-operations.md#voice-upgrade-and-recovery).
- The first synthetic probe verified original bytes on the outgoing request. The provider console showed HTTP 200 on /v1/listen with model=nova-3, language=ru, smart_format=true, numerals=true and mip_opt_out=true. This verifies the submitted option. Retention follows the [provider policy](https://developers.deepgram.com/trust-security/your-data).

## Measurement method

The 16 synthetic Russian Ogg/Opus files matched the previous run by SHA-256. The short and long requests use 5.07 s and 9.06 s clips for the same task and next-day 19:00 deadline. Text controls reuse the corresponding typed requests. The timezone is Asia/Novosibirsk with relative deadlines checked against the local test date. Each group has four cycles of one first request after API and bot restart and five repeats. First measures a fresh connection. The temperature of the remote model is unknown. Timing ends at simulated delivery and excludes real Telegram network and polling.

Milliseconds, median / nearest-rank p95. For four observations p95 is the maximum. Decode and provider HTTP are nested in STT. Total also includes authorization, settings lookup, assistant processing and reply. The main run uses a blank OpenRouter key. An adapter call ending in no_key makes no external LLM request and does not establish a successful response time.

## Timing

| Input | Result | n | Decode | HTTP | STT | Total | LLM calls | Tools |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| voice short first | no_key | 4 | 27.0/58.5 | 1437.4/1831.3 | 1483.7/1862.6 | 1785.3/1994.8 | 4 | 0 |
| voice short repeat | no_key | 20 | 10.7/19.1 | 447.0/532.2 | 488.3/550.5 | 594.1/641.2 | 20 | 0 |
| voice long first | no_key | 4 | 31.0/43.5 | 1597.6/1929.6 | 1662.5/1988.7 | 1862.6/2337.0 | 4 | 0 |
| voice long repeat | no_key | 20 | 30.7/48.7 | 453.9/871.9 | 540.4/910.8 | 700.6/1050.0 | 20 | 0 |
| text short first | preview | 4 | — | — | — | 217.3/238.3 | 0 | 0 |
| text short repeat | preview | 20 | — | — | — | 187.4/243.6 | 0 | 0 |
| text long first | no_key | 4 | — | — | — | 178.4/356.8 | 4 | 0 |
| text long repeat | no_key | 20 | — | — | — | 122.1/180.5 | 20 | 0 |
| quality | clarification | 4 | 8.6/19.4 | 399.6/673.7 | 419.6/701.4 | 468.9/747.0 | 0 | 0 |
| quality | no_key | 16 | 7.8/30.4 | 402.0/1500.5 | 422.0/1536.4 | 513.2/1708.4 | 16 | 0 |
| quality | preview | 12 | 9.2/13.3 | 393.8/444.2 | 410.6/471.6 | 522.5/690.5 | 0 | 0 |

### Paired differences

A is the original CPU run, A2 its repeat without overlapping builds, B the reusable CPU and C the reusable GPU. Differences pair the same file, cycle and position. Positive values mean Deepgram was faster. STT includes all recognized samples. Total differences require matching outcomes. A dash means no comparable pair.

| Input | Previous | Previous STT | Previous total | STT saved | Total saved |
| --- | --- | ---: | ---: | ---: | ---: |
| voice short first | A | 10689.0/13982.9 | 10950.9/14271.6 | 9159.1/12486.9 | 9269.5/12463.1 |
| voice short first | A2 | 9449.3/9480.4 | 9618.7/9679.4 | 7782.3/8283.1 | 7761.6/8268.9 |
| voice short first | B | 9511.9/9768.5 | 9655.4/9938.0 | 7951.8/8297.0 | 7847.4/8175.9 |
| voice short first | C | 6487.8/7054.2 | 6686.8/7196.0 | 5153.4/5191.6 | 5116.6/5211.6 |
| voice short repeat | A | 10167.5/17684.9 | 10274.1/17855.3 | 9658.1/17134.4 | 9673.8/17006.2 |
| voice short repeat | A2 | 9178.6/9812.4 | 9267.4/9919.9 | 8775.3/9305.9 | 8749.7/9296.6 |
| voice short repeat | B | 4024.0/4327.9 | 4136.3/4450.8 | 3546.2/3909.2 | 3529.1/3947.9 |
| voice short repeat | C | 378.2/425.5 | 460.4/502.9 | -88.5/89.8 | -116.8/85.2 |
| voice long first | A | 12206.7/14774.6 | 12386.4/15061.2 | 10365.2/13144.0 | 10296.6/13178.7 |
| voice long first | A2 | 9936.4/10574.9 | 10107.5/10804.3 | 8489.2/8586.2 | 8412.3/8514.4 |
| voice long first | B | 9755.3/10079.9 | 9889.9/10330.9 | 8289.7/8449.3 | 8255.3/8448.4 |
| voice long first | C | 5641.9/6766.5 | 5840.1/7020.6 | 4074.5/5072.2 | 4029.0/5177.9 |
| voice long repeat | A | 11179.6/15059.2 | 11272.7/15202.5 | 10605.5/14720.5 | 10572.2/14724.2 |
| voice long repeat | A2 | 9802.2/10466.8 | 9909.3/10598.0 | 9282.0/9799.8 | 9220.3/9832.8 |
| voice long repeat | B | 4373.4/4773.8 | 4476.3/4905.5 | 3765.3/4314.4 | 3734.1/4299.9 |
| voice long repeat | C | 655.4/767.5 | 780.0/896.7 | 132.5/373.5 | 81.1/460.5 |

## Recognition and dialogue

The run spanned 27–28 December 2026. After an interruption the empty third long-text group and remaining groups ran on the second day. All three completed voice cycles were retained. No STT call was repeated to recover data. The separate dry run used mock HTTP. A mock dialogue check overlapped the second text cycle, so text timings may include contention.

Including one probe, 48 timing requests and 32 quality requests, the client sent 81 original clips (471.16 s). All returned speech, with zero STT timeouts. All 48 timing transcripts kept the title, relative day and hour. All 24 short typed controls produced correct previews. The 48 voice and 24 long typed requests reached the no-key path. On repeats, Nova-3 cut median STT by about 88% versus reusable CPU. Against GPU the short median rose by 110 ms and the long median fell by 115 ms. Both repeat p95 values exceeded GPU.

A separate synthetic long **text** request with free OpenRouter and retries disabled produced a correct title, date and hour in 35.37 s. Two LLM calls accounted for 35.17 s and two tools for 15 ms. This single observation cannot predict live Telegram voice latency.

Two passes ran the 16 clips in opposite group order. The results below were identical per pass.

| Check | Historical Whisper | Deepgram |
| --- | ---: | ---: |
| Raw word edits, including numeral formatting | 32/204 | 28/204 |
| Normalized whole utterance | 12/16 | 13/16 |
| Required phrase markers | 14/16 | 15/16 |
| Task titles including similar names | 10/10 | 10/10 |
| Days | 10/10 | 10/10 |
| Time expressions | 10/11 | 11/11 |
| Correction cues | 3/3 | 3/3 |

The historical scorer replaces семь inside восемь. Retaining it above preserves comparability. Whole-word replacement gave 14/16 exact for Deepgram. There is no paired corrected score for Whisper. The cancellation phrase missed its exact marker in both engines. Deepgram retained the ambiguous hour, produced digits on 11/16 clips and punctuation from the set .!?, on only 1/16. The corpus lacked a proper name.

Across 32 turns, all 12 previews matched title, day and time or expected absence of time. Four clarifications requested the ambiguous hour or missing title. The other 16 reached no_key. Replaying four correction or cancellation utterances per pass against an existing preview also reached no_key, leaving the preview in place. Recognition alone does not ensure the requested edit. No historical paired clarification count is available. No benchmark tasks were written. A separate simulated slow timeout and replay check verified typing cleanup, clarification, cancellation, stale buttons, restart and exactly one approved write.

## Owner performance acceptance · 29 December 2026

The owner accepted Deepgram performance on local dev `e2a29a6`. Four successful post-activation voice turns, one model adapter call each. Times in seconds from handler entry through sending. The model interval is inside the API interval. Nearest-rank p95 is the maximum for this small sample.

| Outcome | STT | LLM | Total |
| --- | ---: | ---: | ---: |
| Answer | 1.228 | 4.900 | 6.678 |
| Answer | 1.137 | 22.124 | 23.793 |
| Preview | 1.395 | 24.963 | 27.062 |
| Answer | 1.030 | 10.688 | 12.283 |
| Median | 1.183 | 16.406 | 18.038 |
| p95 | 1.395 | 24.963 | 27.062 |

LLM time accounted for 89.8% of aggregate handler time. Manual commands and callbacks took 0.230–0.550 s. One earlier voice error had no STT attempt and is excluded from these four turns. No token or first-token measurements were available.

## Separate UX follow-up

The owner reported slow replies. Check cancellation wording, punctuation, proper names and corrections separately. Timing logs cannot establish semantic correctness. The synthetic findings above are not owner-reported defects. Published to origin/dev at `d75f0bf`. The pilot remains separate.
