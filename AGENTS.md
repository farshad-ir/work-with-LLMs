# AGENTS.md
# Translation System, Translation Monitor, Orchestrator, and Cabin Resume

## 1. Purpose

This document defines the architecture, verified existing behavior, approved requirements, investigation tasks, and implementation constraints for the translation system.

Primary repository:

- `farshad-ir/work-with-LLMs`
- Branch: `test/debate-translator-1022c51`

Related repository:

- `farshad-ir/rezvan-international-website`

The system includes:

- Orchestrator-driven debate and translation.
- Translation Jobs and Segments.
- Python translation workers.
- Gateway communication.
- MetaTrader 5 (MT5) Cabin command handling.
- Translation Monitor.
- Laravel monitoring interface.
- Resuming incomplete translation Jobs.

Always distinguish between:

1. Verified existing behavior.
2. Approved design decisions.
3. Proposed implementation options.
4. Unresolved investigation items.

Never describe a proposed feature as already implemented.

---

## 2. Fundamental Engineering Principle

**Make the minimum necessary changes while preserving correctness, reliability, concurrency safety, and data integrity.**

Requirements:

1. Inspect the existing implementation before changing it.
2. Reuse existing functions, endpoints, protocols, scripts, controllers, and UI components whenever appropriate.
3. Do not introduce unnecessary services, workers, processes, endpoints, database tables, communication protocols, or monitoring scripts.
4. Do not duplicate existing functionality.
5. Do not redesign working components without a demonstrated technical reason.
6. Compare alternatives when multiple implementation approaches exist.
7. Select the simplest reliable implementation.
8. Explain why the selected implementation is preferable before making substantial changes.

The objective is not merely to write less code. It is to make only the changes that are genuinely required.

---

## 3. Repository Responsibilities

### 3.1 Python Repository

`farshad-ir/work-with-LLMs`

Responsibilities include:

- Orchestrator and debate processing.
- Translation pipeline.
- Translation Job and Segment management.
- Translation database.
- Translation workers.
- Translation Runner.
- Gateway request processing.
- MT5 command handling.
- Resume execution.
- Gateway result delivery.
- Standalone Python Translation Monitor.

### 3.2 Laravel Repository

`farshad-ir/rezvan-international-website`

Expected responsibilities include:

- Translation Monitor web interface.
- Displaying Job and Segment information.
- Displaying translation progress.
- Displaying model activity.
- Displaying inactivity warnings.
- Obtaining and presenting updated monitoring data.

Laravel is not automatically responsible for executing translation or Resume operations.

### 3.3 MT5 Cabin

The Cabin is the user-facing interface for sending commands and displaying their results.

Its responsibilities include:

- Sending supported commands through the existing Gateway mechanism.
- Receiving correlated responses.
- Displaying intermediate operation messages.
- Displaying final results through the existing JSON Viewer.

Do not create a second JSON Viewer.

---

## 4. Translation Workflow: Two Separate Operations

There are two distinct workflows. They must never be confused.

### 4.1 New Translation: Orchestrator-Driven

A new translation starts only through the Orchestrator workflow.

The approved sequence is:

1. The Cabin starts a Simulation using its two configured dates.
2. The system processes the requested period candle by candle.
3. The debate is conducted during the Simulation.
4. The Orchestrator reaches its actual `FINISH` state.
5. The debate table is converted into a Markdown report.
6. The resulting Markdown is initially a raw report containing embedded JSON structures.
7. The existing translation preparation mechanism converts the raw report into a cooked representation by opening the embedded JSON structures.
8. Translation starts from the cooked report.
9. Five translation bots/workers are used concurrently, according to the existing translation implementation.

The Orchestrator's actual `FINISH` state is the trigger for the new translation workflow.

The Cabin must not independently start a new translation by selecting an arbitrary file or submitting JSON Viewer content.

Do not duplicate the existing raw-to-cooked preparation mechanism.

### 4.2 Resume: Cabin-Driven

Resume is a separate operation.

The Cabin command is:

`RESUME-TRANSLATE`

Its exclusive purpose is to continue an existing incomplete Translation Job.

It must not:

- Create a new Translation Job.
- Select an arbitrary source file.
- Submit JSON Viewer content as a new translation.
- Start a new debate translation independently of the Orchestrator.

The Cabin requests continuation of the existing Job through the approved Resume procedure.

---

## 5. Cabin Command: RESUME-TRANSLATE

### 5.1 Rename the Legacy Command

The existing dropdown command:

`TRANSLATE`

must be replaced with:

`RESUME-TRANSLATE`

Review all relevant command references consistently:

- Dropdown label.
- Command dispatch.
- Payload construction.
- Gateway validation.
- Request processing.
- Response handling.
- Legacy command references.

Do not leave the old file-selection translation behavior as an alternative way to start a new translation.

### 5.2 Which Job Is Resumed?

The Cabin does not ask the user to enter or select a Job ID.

The approved behavior is to resume the latest existing/current Translation Job.

The user will clear the Translation table when necessary, so the implementation does not need to introduce an old-Job selection interface.

The implementation must inspect the actual database and existing Job-selection mechanisms before deciding how to identify the relevant Job.

Do not invent a new Job-selection system.

### 5.3 No Job Available

If there is no Job to resume, this is a normal operational result.

Return:

`NO_JOB_TO_RESUME`

Do not treat the absence of a Job as an unexpected system exception.

The Cabin must display the corresponding message.

---

## 6. Approved Cabin Messages

The following message codes and Persian texts are approved.

They are user-facing messages, not merely internal log labels.

| Code | Persian message |
|---|---|
| `RESUME_RECEIVED` | درخواست ادامه ترجمه دریافت شد. |
| `BLOCKING_NEW_WORK` | از دریافت کار جدید توسط Workerها جلوگیری می‌شود. |
| `WAITING_FOR_WORKERS` | منتظر اتمام کار Workerهای مشغول هستیم. |
| `WORKERS_IDLE` | همه Workerها بیکار شدند. |
| `PREPARING_RESUME` | در حال آماده‌سازی برای ادامه ترجمه هستیم. |
| `RESUME_STARTED` | ادامه ترجمه آغاز شد. |
| `RESUME_COMPLETED` | عملیات Resume با موفقیت انجام شد و ترجمه Job به پایان رسید. |
| `RESUME_FAILED` | عملیات Resume ناموفق بود. |
| `NO_JOB_TO_RESUME` | هیچ Jobای برای ادامه ترجمه وجود ندارد. |

### 6.1 Important Message Rules

- `RESUME_FAILED` means only that the Resume operation was unsuccessful.
- Do not replace its approved wording with a message that assumes the translation itself encountered a permanent failure.
- Do not tell the user automatically to retry after a delay.
- Do not prescribe an action that has not been established by the actual error condition.
- `RESUME_COMPLETED` means the Resume operation and the corresponding translation Job completed successfully.
- `NO_JOB_TO_RESUME` is a normal result, not a failure.

Do not change these message texts without agreement.

---

## 7. Cabin Message JSON Protocol

The approved reporting model is:

**Each Cabin update is one independent JSON message representing one of the approved message codes.**

Do not send a large JSON containing all stages as an array when the Cabin is expected to receive and display the stages individually.

Each update must be correlated with the original Cabin request.

The exact envelope must reuse the existing Gateway protocol wherever possible.

At minimum, investigate and preserve these concepts:

- `request_id`: identifies the original Cabin request.
- `operation`: `RESUME-TRANSLATE`.
- `job_id`: the relevant Job, when known.
- `status`: current Resume stage.
- `message`: the approved Persian user-facing text.
- `created_at`: time of the update.

A representative conceptual message is:

```json
{
  "request_id": "original-request-id",
  "operation": "RESUME-TRANSLATE",
  "job_id": "translation-job-id",
  "status": "WAITING_FOR_WORKERS",
  "message": "منتظر اتمام کار Workerهای مشغول هستیم.",
  "created_at": "ISO-8601 timestamp"
}
```

This example illustrates the message content. It does not authorize replacing the existing Gateway envelope or inventing a second communication protocol.

### 7.1 One Message at a Time

The backend must make the current stage available to the Cabin as the operation progresses.

The Cabin must not have to wait until the entire Resume operation finishes to learn what is happening.

Each update represents the current stage.

The implementation must determine how the existing MT5 polling mechanism retrieves these updates.

### 7.2 Final Result

The final result must be saved in:

`Gateway/received/`

Reuse the existing response-storage and request-correlation conventions.

The final result must contain, at minimum:

- `request_id`
- `operation`
- `job_id`, when available
- `success`
- `status`
- `message`
- `error`, when applicable
- `created_at`

Keep these three concepts separate:

1. Resume operation status.
2. Translation Job status.
3. Gateway request/envelope status.

A failed Resume operation does not automatically mean that the Translation Job has become `FAILED`.

The Cabin must identify the result belonging to its original request and open it through the existing JSON Viewer.

Do not create another viewer or another unrelated result directory.

---

## 8. Approved Resume Execution Sequence

The Resume operation must follow this sequence:

1. Cabin sends `RESUME-TRANSLATE`.
2. Backend acknowledges the request with `RESUME_RECEIVED`.
3. Backend identifies the latest relevant existing Translation Job.
4. If no Job exists, return `NO_JOB_TO_RESUME`.
5. Close the admission gate for new translation batches belonging to that Job.
6. Report `BLOCKING_NEW_WORK`.
7. Allow workers that already acquired a batch to finish that batch normally.
8. Prevent those workers from acquiring another batch after completing their current batch.
9. Report `WAITING_FOR_WORKERS` while active workers are still finishing.
10. Wait until all workers for the relevant Job are confirmed idle.
11. Report `WORKERS_IDLE`.
12. Change the previous Job status from `TRANSLATING` to `FAILED`, but only after successful draining and only if the transition is still valid for the actual Job state.
13. Report `PREPARING_RESUME`.
14. Call the existing function:

```python
resume_translation_job(job_id)
```

15. Report `RESUME_STARTED`.
16. Wait for the Resume operation and translation Job to finish.
17. If the operation and translation Job complete successfully, report `RESUME_COMPLETED`.
18. Otherwise, report `RESUME_FAILED` and preserve the actual error information in the result.

Do not change the order without a demonstrated technical reason and agreement.

---

## 9. Graceful Worker Drain

The approved design is a graceful drain.

**Never kill, force-cancel, or terminate active translation worker threads to implement Resume.**

### 9.1 Admission Gate

When Resume begins:

- New batch acquisition for the relevant Job must be blocked.
- Workers already executing a batch must be allowed to finish it.
- After finishing, they must not acquire another batch.
- The gate must be scoped to the relevant Job.
- Unrelated Jobs and consumers must not be blocked.

### 9.2 Worker Registration and Concurrency Safety

A simple Boolean gate and an independently maintained worker counter are insufficient if they allow a race between admission and registration.

Inspect the existing worker lifecycle.

Implement an atomic admission-and-registration protocol using the simplest suitable synchronization mechanism.

Requirements:

- Gate closure and worker admission must be race-safe.
- Active-worker accounting must cover the complete batch lifecycle.
- A worker completing its batch after gate closure must not obtain another batch.
- Worker registration and release must be reliable even when exceptions occur.
- Concurrent Resume requests must not create overlapping execution.
- Job status changes during draining must be handled safely.
- Database state must not be changed before successful draining.

Do not assume that a global worker tracker or a new process is necessary.

Investigate the actual execution context and reuse existing synchronization where possible.

### 9.3 Drain Completion

`WORKERS_IDLE` may be reported only after actual confirmation that all relevant workers are idle.

A request being accepted is not evidence that workers are idle.

A worker count must come from actual worker activity, not an estimate.

---

## 10. Resume Timeout Policy

The approved bounded waiting policy is:

- Maximum of five checks.
- Five seconds between checks.
- Each check must inspect actual worker activity.
- No sixth check is permitted.

The exact timing of the first check must be implemented consistently with this maximum.

If workers do not become idle within the allowed period:

1. Resume operation fails.
2. Return `RESUME_FAILED`.
3. Do not change the Job status.
4. Do not change Segment data.
5. Do not start a new translation execution.
6. Do not restart the Gateway or server automatically.
7. Preserve the actual error information for diagnosis.

A failed drain must leave Job and Segment database state unchanged.

Do not automatically retry the drain or start translation after a timeout.

The user may investigate and initiate another attempt.

---

## 11. Existing Translation Resume Mechanism

The following behavior was previously identified by inspecting the Python source in the target branch. Recheck the source before implementation because code may have changed.

### 11.1 Existing Components

File:

`app/debate_translator.py`

Previously identified functions:

- `resume_translation_job(job_id)`
- `claim_translation_job(job_id)`
- `get_pending_translation_segments(job_id)`
- `_translate_worker`
- `_finalize_translation_job`
- `save_translated_segment`

Previously observed behavior:

- `resume_translation_job(job_id)` already exists.
- It accepts Jobs in `COOKED` or `FAILED` states.
- It uses `claim_translation_job(job_id)`.
- It retrieves pending translation Segments.
- It uses a `ThreadPoolExecutor` with a maximum of five workers in the inspected implementation.
- Workers obtain translation batches.
- The function waits for submitted futures.
- Successful completion finalizes the Job.
- Exceptions are handled through the existing failure path.

### 11.2 Preserve Existing Segment Results

Previously translated Segments must remain intact.

The existing pending-Segment mechanism must be reused.

Do not translate already completed Segments again.

Do not rewrite the pending-Segment selection algorithm without proving that it is incorrect.

The objective is to coordinate the previous worker execution safely and then invoke the existing Resume function.

### 11.3 Existing Gateway Call Path

Previously identified components:

| Responsibility | File / function |
|---|---|
| Resume implementation | `app/debate_translator.py: resume_translation_job` |
| Job claim | `app/debate_translator.py: claim_translation_job` |
| Pending Segment retrieval | `app/debate_translator.py: get_pending_translation_segments` |
| Translation worker | `app/debate_translator.py: _translate_worker` |
| Job finalization | `app/debate_translator.py: _finalize_translation_job` |
| Local translation invocation | `app/mt5_delivery.py: _run_local_debate_translation` |
| MT5 request processing | `app/mt5_delivery.py: process_mt5_request` |
| MT5 ingest dispatch | `app/main.py: mt5_ingest` |

The inspected implementation runs translation workers through a `ThreadPoolExecutor` in the Gateway process.

It is not established that translation runs in a separate process.

The existing MT5 CANCEL path is not a translation-worker drain mechanism.

Do not reuse it as if it already implements the approved drain.

---

## 12. MT5 Polling and Gateway Integration

The Cabin communicates through the existing MT5/Gateway mechanism.

Do not assume that Python can directly push updates into the Cabin UI.

Inspect the actual MQL5 implementation and existing Gateway protocol.

Previously identified endpoint paths:

- `/v1/mt5/ingest` — POST.
- `/v1/mt5/poll` — GET.
- `/v1/mt5/sqlite/command` — POST.

These paths must be verified against the current source.

Investigate:

1. Which component polls the Gateway.
2. Which endpoint or file is polled.
3. How commands are acknowledged.
4. How intermediate updates can be delivered.
5. How the Cabin receives and displays those updates.
6. Whether a long-running request blocks further polling.
7. How request correlation is preserved.
8. How duplicate and stale responses are prevented.
9. How final results are retrieved.
10. Whether retries and timeouts already exist.

The desired behavior is:

- Cabin sends a Resume request.
- Backend begins the operation.
- Backend makes each intermediate stage available.
- MT5 retrieves the available update through the existing polling mechanism.
- Cabin displays the message.
- The final result is delivered and correlated with the original request.

If the current protocol cannot deliver intermediate updates, investigate the smallest compatible extension.

Do not introduce a parallel push-notification system without proving it is necessary.

---

## 13. Translation Monitor: One Python Script

There is one known standalone Python Translation Monitor:

`scripts/translation_monitor.py`

Do not create a second standalone monitoring script.

Distinguish between:

- Python Translation Monitor: standalone monitoring script.
- Laravel Translation Monitor: web interface.

The monitor is not the translation Runner and does not execute translation Jobs.

### 13.1 Previously Identified Python Monitor Behavior

The following behavior was previously observed and must be rechecked before modification.

Default settings:

- Refresh interval: 5 seconds.
- Stale threshold: 180 seconds.

Configurable arguments:

- `--interval`
- `--stale`

Job selection:

First, select the latest active Job:

```sql
WHERE status IN ('TRANSLATING', 'PROCESSING')
ORDER BY updated_at DESC
LIMIT 1
```

If no active Job exists, select the latest created Job:

```sql
ORDER BY created_at DESC
LIMIT 1
```

Progress calculation:

```sql
COUNT(*)
```

A Segment counts as translated only when:

```sql
status = 'TRANSLATED'
AND translated_text IS NOT NULL
```

Progress:

```text
progress = translated_segments / total_segments * 100
```

If there are no Segments, progress is zero.

The latest translated Segment is identified using the maximum `sequence` among translated Segments.

Model activity is grouped by `model_key`.

A NULL model key is represented as `UNKNOWN`.

Stale detection is based on changes in the translated Segment count, not solely on `updated_at`.

Previously observed warning:

`TRANSLATION PROGRESS HAS STOPPED.`

The warning applies to a `TRANSLATING` Job when the translated count has not changed for the configured stale threshold.

Do not silently change these behaviors.

---

## 14. Laravel Translation Monitor

The Laravel application is responsible for the web monitoring interface, not translation execution.

Previously identified Laravel files and routes were found on the `master` branch and must be reverified on the actual target branch:

- `routes/web.php`
- `app/Http/Controllers/ModelUsageLogController.php`
- `resources/views/model-usage-log.blade.php`
- `/ModelUsageLog.php`
- `/ModelUsageLog.php/stream`

These are Model Usage Log components, not automatically Translation Monitor components.

A previously discussed Translation Monitor view was:

`resources/views/translation-monitor.blade.php`

However, its existence was not established in the branches previously examined.

Inspect the actual branch before deciding whether it exists.

Do not create a duplicate monitoring page.

### 14.1 Data Required

At minimum, the web interface should be able to display:

- Job ID.
- Job status.
- Total Segment count.
- Translated Segment count.
- Progress percentage.
- Latest translated Segment.
- Last progress timestamp.
- Inactivity duration.
- Model activity.
- Data-source connection status.
- Stale warning, when applicable.

Use actual database values.

Do not estimate progress from request counts or process memory.

### 14.2 Database Access

The previously identified Python database path is:

`app/translation.db`

The inspected Python implementation uses SQLite WAL mode.

This does not prove that a separate Laravel process can safely access the database in the deployment environment.

Before relying on direct Laravel access, verify:

- Exact database paths.
- Filesystem permissions.
- WAL and SHM sidecar access.
- SQLite driver and version.
- Read-only connection behavior.
- Concurrent access during Python writes.
- Whether both applications share the same filesystem.

Do not assume that a read-only connection alone guarantees safe concurrent access.

### 14.3 Persistent Stale Tracking

The Python monitor previously maintained its last-progress timestamp in memory.

If Laravel independently calculates stale state, it must preserve the last observed progress-change time across requests.

Requirements:

- Store the last observed translated-Segment count and last-progress timestamp in suitable shared persistent cache.
- Update the timestamp only when the translated count changes.
- Do not reset the timestamp on every page refresh.
- Handle cache loss, expiration, and service restart.
- Do not report a false inactivity duration when the monitoring baseline is unknown.

Reuse existing Laravel facilities whenever possible.

---

## 15. Monitoring Delivery: Polling or SSE

Inspect the existing frontend and backend before choosing a delivery mechanism.

Prefer existing working mechanisms.

Possible approaches include:

- Existing SSE.
- Existing polling.
- Another already implemented data-delivery mechanism.

Use the simplest reliable approach.

Requirements:

- Use actual monitoring data.
- Browser disconnection must not stop translation.
- Connection errors must be visible.
- Reconnection must be possible.
- Responses must have a predictable structure.
- The page must not report successful data collection when the data source is unavailable.

Do not introduce complex real-time infrastructure when simple polling is sufficient.

---

## 16. Translation Monitor Process Execution

The execution model of:

`scripts/translation_monitor.py`

must be investigated.

Do not assume that Laravel starts it.

Do not assume that it runs as a permanent daemon.

Determine:

- Who currently starts it.
- Whether it is started manually, by a scheduler, service manager, or another mechanism.
- Whether it needs continuous execution.
- Whether it is already managed.
- Whether Laravel needs to start it or only display monitoring information.
- How actual process state and errors can be observed.
- What happens if the script exits unexpectedly.

Reuse existing process-management and logging facilities.

Do not add unnecessary PID files, status databases, duplicate health-check systems, or new APIs.

Keep these responsibilities separate:

1. Execution of the Python Translation Monitor.
2. Monitoring of translation Jobs.
3. Presentation of monitoring information in Laravel.
4. Translation execution itself.

---

## 17. Required Investigation Before Implementation

### 17.1 Python

Inspect:

- `scripts/translation_monitor.py`
- Translation database access.
- Job and Segment queries.
- Translation Runner.
- Worker creation and batch acquisition.
- `resume_translation_job`.
- Existing Gateway command handling.
- Request correlation.
- Response storage.
- Existing logging and process management.

### 17.2 Laravel

Inspect:

- Actual branch and working tree.
- Routes.
- Controllers.
- Views.
- Database configuration.
- Access to the Python translation database.
- Existing polling or SSE.
- Scheduling and process-management facilities.
- Deployment environment, where accessible.

### 17.3 MT5 / MQL5

Inspect:

- Actual polling implementation.
- Command retrieval.
- Acknowledgement behavior.
- Intermediate update retrieval.
- Final result retrieval.
- Timeout and retry behavior.
- JSON Viewer integration.
- Dropdown command handling.

Do not claim that a component exists merely because it was mentioned in an earlier discussion.

---

## 18. Implementation Plan

The following is the approved implementation plan for `RESUME-TRANSLATE`.

Complete the work incrementally, inspecting the actual source before each change.

### Task 1 — Inspect the Existing Cabin Path

Identify how dropdown commands are created, sent, acknowledged, and displayed.

Verify the current MT5 polling and JSON Viewer flow.

### Task 2 — Rename the Command

Replace `TRANSLATE` with `RESUME-TRANSLATE`.

Remove the legacy file-selection/new-translation behavior from this command.

### Task 3 — Connect the Command to Resume

Connect the command to the existing Resume mechanism.

Use the latest relevant existing Translation Job.

Do not create a new Job.

### Task 4 — Implement the Admission Gate

Prevent new translation batches from being acquired for the relevant Job.

The implementation must be race-safe.

### Task 5 — Drain Active Workers

Allow workers that already acquired batches to finish their current batches.

Prevent them from acquiring additional batches after the gate closes.

### Task 6 — Confirm Worker Idleness

Verify that all relevant workers are actually idle.

Only then may the previous Job status be changed from `TRANSLATING` to `FAILED`, if that transition is valid.

### Task 7 — Execute the Existing Resume Function

Invoke:

```python
resume_translation_job(job_id)
```

Preserve translated Segments and continue only the remaining work.

### Task 8 — Deliver Intermediate Cabin Messages

Deliver one JSON update at a time using the existing Gateway and MT5 polling mechanism.

Use the approved message codes and Persian texts in Section 6.

### Task 9 — Implement the Timeout Policy

Use a maximum of five actual worker-activity checks, with five seconds between checks.

On timeout, report `RESUME_FAILED`.

Do not change Job or Segment data and do not start a new translation execution.

### Task 10 — Deliver the Final Result

Save the final correlated JSON result in:

`Gateway/received/`

Use the existing response conventions.

### Task 11 — Display the Result in Cabin

Use the existing JSON Viewer.

Do not create another viewer.

### Task 12 — Perform a Real End-to-End Test

Test the operation using the actual Cabin command.

Verify:

- Command dispatch.
- Request correlation.
- Intermediate messages.
- Admission gate behavior.
- Worker drain.
- Timeout behavior.
- Job status transitions.
- Segment preservation.
- Resume execution.
- Final result delivery.
- JSON Viewer display.

Do not declare success based only on simulated messages or isolated unit tests.

---

## 19. Required Design Report Before Major Changes

Before changing application code, provide a concise report containing:

1. What currently exists in each repository.
2. The actual Cabin command path.
3. How the MT5 polling mechanism works.
4. How intermediate updates can reach the Cabin.
5. How the final JSON result is delivered.
6. How translation workers acquire batches.
7. How the drain can be implemented safely.
8. Which existing components can be reused.
9. The minimum files that need to change.
10. Risks and unresolved deployment questions.

If something cannot be verified from source code, state that explicitly.

Do not guess.

---

## 20. Documentation Rules

Keep this document accurate as implementation progresses.

When new findings are established:

- Separate verified facts from approved decisions.
- Update outdated findings.
- Remove contradictions.
- Preserve relevant existing requirements.
- Do not turn proposed options into mandatory implementation instructions without justification.
- Do not claim that an unimplemented feature already exists.
- Keep the document entirely in English.

The approved Persian Cabin messages must remain exactly as specified in Section 6.

---

## 21. Strict Restrictions

Unless explicitly authorized:

- Do not modify application code.
- Do not change database schemas.
- Do not alter deployment configuration.
- Do not create unnecessary services or scripts.
- Do not duplicate monitoring functionality.
- Do not make the Cabin start a new translation from an arbitrary file.
- Do not create a new Translation Job through `RESUME-TRANSLATE`.
- Do not introduce manual Job ID selection in the Cabin.
- Do not kill or force-cancel active worker threads.
- Do not change Job or Segment data before successful draining.
- Do not restart services automatically.
- Do not assume intermediate MT5 updates already work.
- Do not replace existing Gateway protocols without necessity.
- Do not create another JSON Viewer.
- Do not invent worker counts or claim idle status without confirmation.
- Do not automatically retry after a drain timeout.
- Do not introduce a global worker tracker or new endpoint before proving existing mechanisms insufficient.

---

## 22. Final Acceptance Criteria

The design and implementation are acceptable only when:

1. New translation starts through the Orchestrator after its actual `FINISH` state.
2. Raw-to-cooked preparation is reused.
3. The Cabin command is `RESUME-TRANSLATE`, not the legacy `TRANSLATE`.
4. Resume operates on the latest relevant existing Job.
5. No new Job is created by Resume.
6. No arbitrary file or JSON Viewer content is submitted for new translation through this command.
7. New batch admission is blocked safely.
8. Active workers finish their current batches normally.
9. All relevant workers are confirmed idle before the Job status is changed.
10. A failed drain leaves Job and Segment data unchanged.
11. The existing `resume_translation_job(job_id)` function is reused.
12. Previously translated Segments are preserved.
13. Only remaining Segments are translated.
14. The timeout policy is limited to five checks, with five seconds between checks.
15. Each Cabin update is one independent JSON message.
16. Approved message codes and Persian texts are preserved.
17. Intermediate updates are delivered through the verified MT5/Gateway mechanism.
18. The final result is correlated with the original request and saved in `Gateway/received/`.
19. Resume operation status is distinguished from Translation Job status.
20. The existing JSON Viewer is reused.
21. Translation Monitor responsibilities remain separate from translation execution.
22. Laravel monitoring changes follow the Minimum Necessary Changes principle.
23. All unverified assumptions are explicitly identified.
24. A real Cabin-to-Gateway-to-translation end-to-end test succeeds.

---

## 23. Final Guiding Principle

**Inspect first. Understand the actual execution flow. Preserve working mechanisms. Make the smallest reliable changes. Report each operation truthfully. Never claim success before the actual result confirms it.**
