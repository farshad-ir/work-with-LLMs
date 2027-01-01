# Seasonal Translation Service — Architecture and Command

## 1. Mission

The Translation Service is a seasonal, event-driven service.

It does not initiate debates and does not continuously translate arbitrary files. It waits for a completed MADS orchestration job to be handed over to it.

Its mission is to:

1. Receive a completed debate report from MADS Orchestrator.
2. Cook the raw report into the translator's Markdown representation.
3. Deliver the original cooked report to MetaTrader.
4. Translate the report into Persian.
5. Produce two separate Persian documents:
   - Debate Theory
   - Debate Room Log
6. Deliver both Persian documents to MetaTrader.
7. Report completion and delivery status to the central command.

## 2. Service Lifecycle

The intended lifecycle is:

`WAITING → RECEIVED → COOKING → COOKED → ORIGINAL_DELIVERY → TRANSLATING → SPLITTING → PERSIAN_DELIVERY → COMPLETED`

Failure states:

- `COOKING_FAILED`
- `ORIGINAL_DELIVERY_FAILED`
- `TRANSLATION_FAILED`
- `SPLITTING_FAILED`
- `PERSIAN_DELIVERY_FAILED`

Each stage must have a persistent status. Restarting the service must not lose completed work.

## 3. Handoff from MADS Orchestrator

The handoff occurs only after:

`run_mads_debate()` returns:

- `success = True`
- `status = FINISHED`
- `debate_report`

The orchestrator must submit this report to the Translation Service with a stable external job identifier.

The identifier must be derived from the originating debate or MT5 request, so that a repeated handoff cannot create duplicate translation jobs.

The Translation Service must acknowledge receipt and return its own `translation_job_id`.

The orchestrator must not wait for the entire translation process to finish.

## 4. Cooking and Original Delivery

The service uses the existing cooking logic:

- `source_to_markdown()`
- `extract_translation_segments()`
- `complete_job()`

The cooked Markdown is the canonical document for subsequent operations.

After cooking, the original document is delivered to MetaTrader.

Delivery must be independently tracked. A successful cooking operation does not imply successful delivery.

## 5. Persian Translation

The existing translation engine remains responsible for translating the cooked document.

The service calls:

`translate_job(job_id)`

The existing SQLite database remains the source of truth for translation progress.

Already translated segments must never be translated again merely because the service restarted.

Partial responses must be saved immediately. Only unfinished segments are submitted again.

## 6. Document Separation

The complete Persian translation is the source for producing two documents.

Both documents must preserve the document identity and the metadata preceding section 1.

### 6.1 Debate Theory

This document contains:

- The shared document identity and metadata.
- All BUYER MESSAGE texts.
- All SELLER MESSAGE texts.
- Their original sequence numbers.
- Their original record headers, including role and model identity.
- The CRITIC's final conclusion after FINISH.

The six BUYER messages and six SELLER messages in the current sample are all included.

### 6.2 Debate Room Log

This document contains:

- The shared document identity and metadata.
- SYSTEM events.
- CRITIC events.
- Tool requests and tool results.
- All other operational records.

For every BUYER or SELLER MESSAGE:

- Remove the message body.
- Preserve the original record header.
- Preserve the sequence number.
- Preserve the role and model identity.

The retained header acts as evidence that a message existed at that position, even though its content is absent from the log document.

### 6.3 FINISH Section

The two closing paragraphs associated with FINISH are copied into both documents, according to the agreed document-separation rule.

The final conclusion of the CRITIC belongs to the Debate Theory document.

The split operation must not renumber records or modify their original order.

## 7. Watchdog and Automatic Recovery

The Translation Service must be supervised by a Watchdog.

The Watchdog is responsible for detecting:

- Unhandled exceptions.
- Invalid or irrelevant model responses.
- Provider connection failures.
- Requests that exceed their allowed execution time.
- Unexpected worker termination.
- A job that remains in an active state without making progress.

Recovery procedure:

1. Detect that the current execution has failed or exceeded its timeout.
2. Read the existing job status from SQLite.
3. Preserve all successfully translated segments.
4. Re-run the same `translation_job_id`.
5. Continue only unfinished work.
6. Apply a bounded retry policy with increasing delays.
7. Mark the job as requiring intervention if the retry budget is exhausted.

The Watchdog must never create a new translation job merely to recover an existing one.

A process-level supervisor is required for failures that cannot return control to Python. In particular, a provider call that loops indefinitely must be bounded or executed in a separately supervised process.

## 8. Idempotency and Delivery Safety

Every stage must be safe to repeat.

- Repeated handoff must not create duplicate jobs.
- Repeated cooking must not destroy completed translations.
- Repeated translation must preserve completed segments.
- Repeated file generation must produce the same two documents.
- Repeated delivery must not create duplicate MT5 documents.

The service must track delivery acknowledgements separately from translation completion.

## 9. Central Command Responsibilities

Central Command is responsible for:

1. Receiving the completed MADS job.
2. Registering and dispatching the translation job.
3. Maintaining the relationship between the MADS job, MT5 request and translation job.
4. Monitoring service status.
5. Enforcing timeouts and retry limits.
6. Restarting failed workers.
7. Tracking original and Persian document delivery.
8. Reporting final completion or intervention requirements.

The Translation Service performs the work. Central Command supervises and coordinates it.

## 10. Completion Conditions

The complete workflow is successful only when:

- The original report has been cooked.
- The original report has been delivered.
- Persian translation is complete.
- Both Persian documents have been generated.
- Both Persian documents have been delivered.
- Their delivery acknowledgements have been recorded.

A translated file existing on disk alone does not mean the complete service job is finished.

## 11. Implementation Principle

Reuse the existing translation database and segment-level recovery mechanism.

Do not rewrite the translation engine merely to introduce orchestration.

Build the missing service worker, watchdog, handoff protocol, document splitter and delivery coordination around the proven translation core.
