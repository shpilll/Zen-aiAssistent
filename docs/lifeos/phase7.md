# Telegram bot and voice

The optional bot calls the existing authenticated LifeOS API. It uses long polling and has no public port. Manual commands work with an empty LLM key. The [owner API contract](core.md) and [approval flow](phase4.md) apply to Telegram actions.

## Set up the bot

1. Open the official `@BotFather` chat, run `/newbot`, and save the token in the deployment environment. Leave group invitations disabled for this personal bot. [Telegram bot setup](https://core.telegram.org/bots/features#botfather)
2. With the polling process stopped, send the bot a message in a private chat. Inspect the bot's `getUpdates` response and take `message.from.id` and `message.chat.id` from that message. Use decimal IDs and keep the Bot API request private because its URL contains the token. Use a single poller for the token. If the bot used a webhook before, remove it without dropping pending updates. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates) · [aiogram polling](https://docs.aiogram.dev/en/latest/dispatcher/long_polling.html)
3. Configure `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `TELEGRAM_CHAT_ID`, and the same `LIFEOS_OWNER_TOKEN` used by the API in the deployment env file. Run `docker compose --profile telegram up --build -d telegram` from the intended Compose project. Open the private bot chat and send `/start`.

The bot verifies the numeric sender and private chat on messages and button presses. The named `telegram_state` volume retains bounded update receipts and short-lived button state across restarts. Keep it with the deployment. Confirmation buttons belong to their original bot message, use the reviewed action or proposal version, and expire after ten minutes. Manual plan activation and other sensitive operations use the existing owner decision workflow. An action with an unconfirmed result can be retried up to three attempts across restarts. After that, the bot asks the owner to check current data and continues with subsequent updates.

## Independent reads and update order

Send exactly `/tasks`, `/stats`, `/stats day`, `/stats week` or `/stats month` as a standalone text message. One of these reads can finish during voice recognition or a model response. It reads committed data without changing a draft or consuming a clarification. An earlier potential write blocks later reads. Buttons, forwarded commands, dialogue and edits stay on the ordered path. Even `/help` and `/menu` reset interaction state.

One poller holds up to 100 updates in memory. At most one ordered handler and one independent read run at once. While waiting on an assistant turn with room in the window, the poller checks for later arrivals after 400 ms. A full window or a pending write can delay later commands. The [Telegram offset](https://core.telegram.org/bots/api#getupdates) advances only over the completed prefix, including when IDs have gaps. Pending worker tasks are cancelled and awaited on shutdown. A full receipt store blocks acknowledgement until capacity returns.

The existing SQLite receipts suppress replay of completed updates. A recorded write uses its original request ID on retry. Telegram may redeliver unacknowledged updates. This does not guarantee delivery of a reply interrupted in transit. An in-memory clarification can expire or be lost on restart. The existing voice replay limit still applies. Ordinary message bodies are not added to durable storage.

## Use LifeOS from Telegram

The persistent Russian menu opens **Сегодня**, **Задачи**, **Добавить задачу**, and **Календарь**. **Разделы** contains approvals, timers, analytics, learning, reports and notifications. Use the task list to open, edit or complete a task. The task wizard accepts a title followed by a date and optional time, or **Без срока**. These paths work without a model key.

Speak or type a request naturally. For example, say «Добавь задачу подготовить резюме на вторник к 8 утра» and check the title and exact local deadline on the card. Before approving, «Перенеси её на 10» replaces the deadline and retires the earlier card. Use **Изменить** to correct a task preview or **Отменить** to close it. Model-assisted event requests and other actions remain subject to the existing typed command and approval policy. A clarification is temporary.

Slash commands remain available as shortcuts. Commands accept exact task or report IDs from the corresponding list.

| Action | Command |
| --- | --- |
| Add a task or edit status | `/add <title>` · `/status <id> done` |
| Open a draft or an inbox report | `/plan <id>` · `/report <id>` |
| Browse recent inbox notifications | `/inbox` |
| Start, inspect, or stop the timer | `/timer start <task_id>` · `/timer` · `/timer stop` |
| Read a period or export a file | `/stats week` · `/export activity 2026-12-01 2026-12-07 csv` |
| Ask the assistant | Plain text uses `auto`. `/ai query <text>`, `/ai command <text>`, and `/ai conversation <text>` select an explicit mode. |

Exports follow the [Phase 6 data and date rules](phase6.md#export). The bot sends files from memory and supplies the next page command when available. Model previews display the concrete typed actions before asking for review. A confirmed preview may create a separate proposal for an owner decision. Use an explicit memory action to save information to LifeOS memory.

For proactive delivery, set the timezone in `/api/schedule/settings` and run the [Phase 6 automation worker](phase6.md#run-the-worker). `/schedule` displays the current automation settings. For example, `/schedule morning_time 08:30` sets the morning time and `/schedule enabled on` enables the automation. `/notify on` enables Telegram delivery and `/notify off` pauses new delivery claims. A send already in flight can finish. Delivery uses lease-fenced acknowledgments and can repeat a Telegram message after a lost acknowledgment. The original task, plan, or report remains the same.

<a id="optional-cuda-mode"></a>

## Optional voice input

Voice is off on both new and upgraded installations. Text commands work without a Deepgram key. The only speech service is Deepgram Nova-3. Check credit, applicable rates, payment limits and auto-reload in the provider console before enabling it. LifeOS never configures billing. A request can consume credit even if its response is lost.

1. Restrict the deployment file outside Git to your account. Set `DEEPGRAM_API_KEY` there and recreate the Telegram service with the same project and profiles. Only the bot receives this secret. Keep it out of chat, API requests to LifeOS, screenshots and command lines. Rotate a disclosed key in the provider console and replace it in this file.
2. In your authorized private chat, send `/voice` to inspect settings. Read the disclosure and confirm `/voice enabled on` with the button. Use `/voice enabled off` and confirm to stop subsequent uploads. Disabling does not recall a request already sent.
3. Use a typed command for each change and review the new settings before confirming. Reopen settings after a conflicting edit. A spoken command cannot opt in.

| Field | Default | Allowed values | Example |
| --- | --- | --- | --- |
| enabled | false | boolean | `/voice enabled on` |
| model | nova-3 | nova-3, nova-3-general | `/voice model nova-3` |
| language | ru | ru, en, uk | `/voice language ru` |
| timeout_seconds | 30 | integer 1–90 | `/voice timeout_seconds 30` |
| max_seconds | 90 | integer 1–90 | `/voice max_seconds 60` |

The authenticated owner can also GET `/api/voice/settings` and PUT all five fields with that exact strong ETag in `If-Match`. Omit the read-only version. Missing and stale preconditions return 428 and 412 respectively. Unknown fields are rejected. PUT applies directly, including consent to external processing when enabled. The API neither stores nor reveals the key. An enabled setting alone does not establish key availability.

### Data and failure handling

The bot checks the sender and chat, configuration and declared size before downloading. It limits the download to 2 MiB and 25 seconds, checks the single Ogg/Opus stream and counts decoded samples locally. It POSTs the original bytes to the [global pre-recorded endpoint](https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded) with Smart Format, numerals and `mip_opt_out=true`. No regional processing guarantee is assumed. See [Deepgram data use](https://developers.deepgram.com/trust-security/your-data) and [model improvement terms](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program). Usage metadata remains with the provider. Check the flag in Console → Usage → Logs and monitor actual credit there.

LifeOS keeps audio in memory and does not archive ordinary transcripts. Telegram retains messages according to its own policy. Recognized text (up to 4,000 characters) follows the usual assistant path, which can include an external LLM. Temporary clarifications, proposed task fields, confirmation records and explicitly approved writes follow their normal retention rules. Verify names, day, time and title before approval.

Use the inline cancel button or the reply keyboard’s Отмена to discard a consent card. After a restart, /start, /menu and /help also invalidate it.

The bot records a durable attempt immediately before sending. Within the 48-hour receipt window, replay of the same update cannot resubmit the audio. A crash between the mark and the POST may require a new message. Existing write intents retain their request IDs. After an uncertain response check pending actions before sending again. For silence or an invalid clip, send a shorter recording or type. For timeout, rate limit or unavailable service use text or try later. Check credentials and credit for authorization or balance errors. There is no automatic retry or alternative speech service.

Use `LIFEOS_LATENCY` to distinguish download, validation, provider HTTP and total latency. Nested intervals overlap. Usage estimates from audio duration cannot replace billing data. See [upgrade and recovery](local-operations.md#voice-upgrade-and-recovery).
