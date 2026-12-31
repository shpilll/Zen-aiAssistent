# LifeOS project state

LifeOS is a personal, single-owner, backend-first assistant. Development uses the original `AI-ass` checkout on `dev`. See [AGENTS.md](AGENTS.md) for the risk-based workflow.

## Current baseline

- Phase 8 technical baseline `83ef1d1` passed 430 tests on a fresh no-key Compose stand and 35 bot tests with mocked transport. PostgreSQL and Telegram state were restored to a fresh project. The legacy React interface is retired. See [release verification](docs/lifeos/phase8-verification.md).
- PostgreSQL head `0021_voice_settings`. Upgrade from 0020, recovery of the new snapshot and separate restoration on the pinned 0020 images passed with synthetic data. See the [local operations guide](docs/lifeos/local-operations.md).
- Phase 8 live acceptance passed on the owner's local Windows deployment and is the basis for `v1.0.0`. The seven-day pilot remains pending. See the [live acceptance record](docs/lifeos/phase8-verification.md#live-acceptance).
- Phase 8.1 adds conversational Telegram, task buttons, editable confirmation cards and short-lived clarification on `dev`. The fresh no-key regression passed 452 tests, with 53 focused Telegram tests and an isolated synthetic voice check. Live owner speech acceptance precedes the seven-day pilot. See [Phase 8.1 verification](docs/lifeos/phase8-1-verification.md).
- Phase 8.2 diagnostics and [final verification](docs/lifeos/phase8-2-verification.md#final-verification) are complete on dev. Code `f9c9aaf` passed 491 no-key regression tests and 112 focused bot checks. Of 24 isolated measurements, 6 produced correct previews and 18 measured provider unavailability. Keep earlier live observations separate from these results. Stop adding STT exceptions. Live acceptance and the pilot remain open.
- The Phase 8.5a Whisper build on local dev at `28a58f1` is the [historical comparison and rollback baseline](docs/lifeos/phase8-5a-verification.md). Code `6c38306` passed 504 no-key tests and 105 focused checks per image. All 32 synthetic transcripts per mode matched the baseline. This implementation was superseded before publication.
- On 27 December the owner selected Deepgram Nova-3 as the only speech service. The [replacement 8.5a plan](docs/superpowers/plans/2026-12-27-lifeos-phase8-5a-deepgram.md) is implemented locally in `1883001`. The [verification record](docs/lifeos/phase8-5a-deepgram-verification.md) covers 511 no-key tests, 108 focused bot checks, recovery and synthetic recognition. Voice requires fresh consent. Owner accepted Deepgram performance on 29 December at `e2a29a6`. Four voice turns averaged 17.45 s including 15.67 s in the model. UX follow-up is separate. Published to `origin/dev` at `d75f0bf`.
- Phase 8.5c-1 accepted by the owner at `3103a69`. Final isolated checks passed 544 no-key tests and 119 focused Telegram tests. [Verification and limitations](docs/lifeos/phase8-5c-1-verification.md) cover turn-local discovery, clarification and calendar corrections. Initial tool schemas fell to 5,496 bytes. Keep openrouter/free without fallback. Model latency remains variable. The owner approved 8.5b. See [order](docs/ROADMAP.md) and [dev backup policy](AGENTS.md).

- Phase 8.5b accepted on 31 December 2026. Runtime `8f3224a` passed 553 no-key tests and 128 Telegram checks. [Verification](docs/lifeos/phase8-5b-verification.md) · [Telegram contract](docs/lifeos/phase7.md#independent-reads-and-update-order). Publish to dev only. Master remains at `fa2a591`. Phase 8.5c-2 is awaiting plan approval. Track task menu clarification loss in Phase 8.3.

## Decisions and constraints

- The backend uses FastAPI, PostgreSQL with pgvector, and Docker Compose. Reuse these components where they meet the requirements.
- The owner authorizes writes. Model tools read data and prepare previews. Structured commands apply atomically and retain durable receipts. Existing autonomy policy and approvals govern scoped and sensitive operations.
- Core business endpoints work with an empty LLM key. Long-term memory and learning evidence require explicit owner input. A learning record can preserve the current assessment, and completing a task leaves its linked topic's assessment unchanged.
- The activity ledger stores measured or explicitly reported time. Unknown duration stays unknown, and the active timer survives API restarts. Local dates and UTC instants retain separate meanings.
- Development and release checks use disposable Compose projects and synthetic data. The owner's installation, PostgreSQL volume, and private settings stay outside development checks.
- Phase 6 uses a separate opt-in worker that shares PostgreSQL and the API image. Scheduled plan changes use the existing owner approval path. Reports are deterministic and score only with an owner-configured formula and sufficient recorded data.
- Phase 7 uses a single optional Telegram poller with exact owner and private-chat checks. The bot uses the owner API for business data and SQLite for adapter receipts and buttons. The [voice contract](docs/lifeos/phase7.md#optional-voice-input) requires a private bot key and an explicit owner setting. Telegram delivery defaults off.
- Phase 8 uses Windows Docker Desktop with loopback API access, project-owned volumes, rotating logs, and named-project recovery. The local launcher enforces free model IDs when OpenRouter is configured.

## Reference

- [Owner core API](docs/lifeos/core.md) and [policy and approvals](docs/lifeos/phase2.md)
- [Scheduling and planning](docs/lifeos/phase3.md) and [assistant and memory](docs/lifeos/phase4.md)
- [Activity and learning API](docs/lifeos/phase5.md), [upgrade and rollback](docs/lifeos/migration-phase5.md), and [release verification](docs/lifeos/phase5-verification.md)
- [Automation, analytics, and export API](docs/lifeos/phase6.md) and the [roadmap](docs/ROADMAP.md)
- [Telegram and local voice setup](docs/lifeos/phase7.md)
