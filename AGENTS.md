# AGENTS.md
## Review and Refined version  — Translation Monitor, Laravel Integration, and Minimum Necessary Changes

## 1. Objective

Carefully review the current `AGENTS.md` in the following repository and branch:

- Repository: `farshad-ir/work-with-LLMs`
- Branch: `test/debate-translator-1022c51`
- File: `AGENTS.md`

The objective is to refine the document so that it accurately describes the intended architecture, responsibilities, execution model, monitoring behavior, and implementation constraints for the Translation Monitor and its Laravel integration.

**This task is documentation-only. Do not modify application code, configuration files, database schemas, or deployment settings.**

Do not assume that previously discussed designs are already implemented. Distinguish clearly between:
- Verified existing behavior.
- Approved design decisions.
- Proposed implementation options.
- Technical details that still require investigation.

## 2. Fundamental Engineering Principle: Minimum Necessary Changes

The most important implementation principle for this project is:

**Choose the simplest reliable solution that satisfies the requirements, with the fewest necessary code changes.**

This principle must guide all investigation and future implementation.

Specifically:

1. Inspect the existing implementation before proposing new code.
2. Prefer existing scripts, services, endpoints, controllers, routes, process-management mechanisms, Gateway protocols, and frontend components.
3. Reuse existing functionality whenever it is technically appropriate.
4. Do not create additional services, background processes, workers, controllers, routes, APIs, database tables, communication protocols, or monitoring scripts unless there is a demonstrated technical necessity.
5. Do not duplicate functionality that already exists in either repository.
6. Do not introduce architectural complexity merely to make the design appear more sophisticated.
7. Avoid unnecessary abstractions, frameworks, wrappers, and infrastructure.
8. When multiple solutions are possible, compare their implementation complexity, operational reliability, and required changes.
9. Recommend the smallest solution that is sufficiently reliable.
10. Never sacrifice correctness, concurrency safety, error handling, or data integrity merely to reduce the number of lines of code.

The goal is not the shortest code at any cost. The goal is the **minimum necessary implementation without compromising correctness and reliability**.

Before implementing anything, explain why the selected solution is simpler than the alternatives and identify exactly which existing components it reuses.

## 3. Repository Boundaries

This project involves two independent repositories.

### Repository A — Python / LLM

`farshad-ir/work-with-LLMs`

Responsibilities include:
- Translation execution.
- Translation Job and Segment management.
- Translation database management.
- Translation Runner.
- Gateway communication.
- Python Cabin command handling.
- Resume execution.
- Delivery of command results to the Cabin.

### Repository B — Laravel Website

`farshad-ir/rezvan-international-website`

Responsibilities include:
- Providing the Translation Monitor web interface.
- Displaying the actual translation state.
- Displaying translation progress.
- Displaying model activity.
- Displaying inactivity warnings.
- Providing a suitable mechanism for obtaining updated monitoring information.

Do not confuse the Python desktop Cabin with the Laravel web frontend.

Do not assume that Laravel is responsible for executing translation or Resume operations.

Preserve the existing responsibility boundaries unless repository investigation demonstrates a necessary change.

## 4. The Translation Monitor Script: One Existing Script Only

There is only one known standalone Translation Monitor script:

`work-with-LLMs/scripts/translation_monitor.py`

This script belongs to the Python repository.

**There is no separate standalone Laravel Translation Monitor script.**

Do not describe the project as having two independent monitoring scripts.

The Python script is the existing behavioral reference for the monitoring logic.

Laravel has a web monitoring interface, not a second standalone monitoring script.

The distinction must remain explicit throughout the document:

- Python Translation Monitor: the standalone monitoring script.
- Laravel Translation Monitor: the web interface and its data-delivery implementation.

Do not invent another monitoring process or script.

## 5. Existing Python Translation Monitor Behavior

The following behavior has already been identified in `scripts/translation_monitor.py`.

Preserve it unless direct inspection of the current source proves that it has changed.

### 5.1 Timing

Default values:

- Refresh interval: 5 seconds.
- Stale threshold: 180 seconds.

The Python script accepts:

- `--interval`
- `--stale`

### 5.2 Job Selection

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

An inactive system must still display the latest available Job rather than an empty monitoring page.

### 5.3 Progress Calculation

The total number of Segments comes from the actual database:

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

Do not estimate progress using request counts, memory counters, or the apparent state of the Runner.

### 5.4 Model Activity

Model activity is grouped by `model_key`.

A NULL model key is represented as `UNKNOWN`.

Use actual stored data rather than estimating model activity from Segment counts.

### 5.5 Stale Detection

The Python implementation detects inactivity by observing changes in the number of translated Segments.

It does not rely solely on `updated_at`.

The logic is:

1. Record the initial progress state.
2. Read the translated Segment count on each monitoring cycle.
3. Reset the last-progress timestamp when the count changes.
4. Otherwise, calculate the duration of inactivity.
5. If the Job is `TRANSLATING` and inactivity reaches 180 seconds, issue the warning:

`TRANSLATION PROGRESS HAS STOPPED.`

The existing Python behavior applies this warning to `TRANSLATING`, not `PROCESSING`.

Do not silently change this behavior.

## 6. Laravel Integration: Investigate Before Choosing an Execution Model

An important issue remains to be investigated:

**How should the existing Python Translation Monitor script be executed and how should its information reach Laravel?**

Do not assume that Laravel must launch the Python script.

Do not assume that the Python script is already running as a permanent service.

Do not assume that Laravel needs another monitoring process.

Inspect the actual code, deployment configuration, and available mechanisms before making a recommendation.

Investigate the simplest viable options, including:

1. Whether the Python monitoring script is already executed independently.
2. Whether an existing service or process manager already manages it.
3. Whether Laravel can safely read the translation database directly and implement only the required web-facing queries.
4. Whether an existing Python process or Gateway endpoint already exposes the necessary information.
5. Whether the existing Laravel application already has a suitable mechanism for periodic data delivery, such as polling or SSE.

These are investigation possibilities, not instructions to implement all of them.

### 6.1 Minimum-Change Decision

Choose the simplest reliable option.

For example:

- If Laravel can safely read the existing translation database and provide the required information with a small amount of code, do not introduce a new Python service merely to transfer monitoring data.
- If the Python script is already managed by an existing process mechanism and exposes reusable information, prefer investigating that mechanism before building another one.
- If a new process or communication mechanism is genuinely necessary, explain why the existing mechanisms are insufficient.

Do not implement two independent copies of the same monitoring process.

Do not create a second standalone Translation Monitor script.

### 6.2 Important Distinction

The Python monitoring script and the Laravel monitoring page have different roles.

The fact that Python is the behavioral reference does not automatically mean that Laravel must execute that script.

Likewise, the existence of a Laravel page does not mean that a second Python monitoring process must be created.

Determine the simplest architecture based on the actual repository and deployment environment.

## 7. Laravel Existing Code: Verify the Current Branch

The following information was previously verified on the `master` branch of:

`farshad-ir/rezvan-international-website`

Verify it again before relying on it.

### 7.1 Existing Model Usage Log Routes

File:

`routes/web.php`

Previously identified routes:

```php
Route::get('/ModelUsageLog.php', [ModelUsageLogController::class, 'index'])
    ->name('model-usage-log');

Route::get('/ModelUsageLog.php/stream', [ModelUsageLogController::class, 'stream'])
    ->name('model-usage-log.stream');
```

These routes were inside authentication middleware.

### 7.2 Existing Controller

File:

`app/Http/Controllers/ModelUsageLogController.php`

Previously identified methods:

- `index()`
- `stream()`
- `flushOutput()`

The controller currently serves the Model Usage Log functionality.

The `stream()` method reads:

`/home/yhkcinki/apps/work-with-LLMs/logs/gateway.log`

and delivers log updates through SSE.

This controller is not automatically the Translation Monitor controller.

Do not repurpose it without inspecting the actual code and determining whether doing so is simpler and appropriate.

### 7.3 Existing View

File:

`resources/views/model-usage-log.blade.php`

This view uses EventSource and displays log snapshots and connection errors.

It is a Model Usage Log page, not necessarily the Translation Monitor page.

### 7.4 Translation Monitor Frontend

A previous development discussion mentioned:

`resources/views/translation-monitor.blade.php`

and:

```php
Route::get('/TranslationMonitor', function () {
    return view('translation-monitor');
})->name('translation-monitor');
```

However, earlier repository and branch inspections did not find these files in the branches examined.

Verify the actual target branch and working tree.

If the frontend exists, preserve and extend it.

If it does not exist, report that fact and recommend the smallest necessary addition.

Do not create duplicate monitoring pages.

## 8. Laravel Data Access and Monitoring

Before implementation, determine:

- The actual location of the translation database.
- The database type.
- Whether Laravel can access it.
- Whether Python and Laravel use the same SQLite file.
- The actual Job and Segment table names.
- Their relationship.
- Timestamp formats.
- The stored model activity fields.

If both applications access the same SQLite database, inspect concurrent access behavior and operational constraints.

Avoid introducing another database or unnecessary data-copying mechanism.

### 8.1 Data Required by the Web Interface

At minimum, the page should display:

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

### 8.2 Persistent Stale Tracking

The existing Python script maintains its last-progress timestamp in memory using a monotonic clock.

Laravel requests are independent, so simply resetting the timestamp on every request would produce incorrect inactivity information.

If Laravel independently calculates stale state, it must preserve the last observed progress-change time across requests.

The previously approved requirement is:

- Store the last observed translated-Segment count and last-progress timestamp in shared, persistent cache.
- Update the timestamp only when the translated count changes.
- Do not reset the timestamp when the page refreshes or a new request arrives.
- Define and handle cache expiration, cache loss, and service restart behavior.
- Do not report a false inactivity duration when the monitoring baseline is unknown.

Implement this with the simplest suitable mechanism already available in the Laravel application.

Do not introduce a new infrastructure dependency without necessity.

## 9. Monitoring Delivery: Polling or SSE

Inspect the existing frontend and backend before choosing a delivery mechanism.

Prefer existing working mechanisms.

If SSE already provides a suitable solution, consider extending it.

Otherwise, ordinary polling at the five-second default interval may be sufficient.

The chosen mechanism must ensure:

- Actual database or monitoring data is used.
- Browser disconnection does not stop translation.
- Connection errors are visible.
- Reconnection is possible.
- Responses have a predictable structure.
- The monitoring page does not falsely report successful data collection when the source is unavailable.

Do not introduce a complex real-time infrastructure when simple polling is sufficient.

## 10. Python Resume: Approved Worker-Drain Design

The previously discussed Stop-based design has been replaced.

**Do not kill, force-cancel, or terminate running translation worker threads.**

The approved design is a graceful worker-drain procedure.

When Resume is requested:

1. Close the admission gate so no new bot can acquire a new model or start another batch for the relevant translation Job.
2. Allow bots that have already started their current batch to finish normally.
3. After completing their current batch, they must not acquire another batch.
4. Wait until all workers currently executing work for that Job have become idle.
5. Only after confirmed idle state, change the previous Job status from `TRANSLATING` to `FAILED`.
6. Then execute:

```python
resume_translation_job(job_id)
```

Previously translated Segments must remain intact and must not be translated again.

### 10.1 Concurrency Safety

A simple Boolean gate followed by an independent worker count is not sufficient if it allows a race between worker admission and registration.

Investigate the existing worker lifecycle and implement a correct atomic admission-and-registration protocol using the simplest appropriate synchronization mechanism.

Requirements:

- Gate closure and worker admission must be race-safe.
- Active-worker accounting must cover the complete batch lifecycle.
- A worker completing its batch after gate closure must not acquire another batch.
- The gate must be scoped to the correct Job and must not block unrelated consumers.
- Concurrent Resume requests must not create overlapping execution.
- Worker exceptions and Job status changes during draining must be handled.
- Database state must not be changed before successful draining.

Do not assume that existing worker threads run indefinitely.

The intended behavior is that bots finish their current work and then become idle because they cannot acquire another batch.

## 11. Resume Drain Timeout

Use the approved bounded waiting policy:

- Maximum of five checks.
- Five seconds between checks.
- Every check must inspect actual worker activity.
- A command being sent or accepted is not proof of worker idleness.

If workers do not become idle within the allowed period:

1. Mark the Resume operation as failed.
2. Do not change the Job status.
3. Do not change Segment data.
4. Do not start a new translation execution.
5. Do not restart the Gateway or server automatically.
6. Return the failure to the Cabin.
7. Allow the user to investigate and retry manually.

A failed drain must leave the database state unchanged.

## 12. Resume Progress Reporting to the Python Cabin

The Cabin must be able to identify the current stage of a Resume operation.

The approved conceptual phases are:

- `RESUME_RECEIVED`
- `BLOCKING_NEW_WORK`
- `WAITING_FOR_WORKERS`
- `WORKERS_IDLE`
- `PREPARING_RESUME`
- `RESUME_STARTED`
- `RESUME_COMPLETED`
- `RESUME_FAILED`

These names are conceptual until checked against the existing Gateway protocol.

Do not introduce a new communication protocol merely to support these names.

Inspect the existing Gateway request, response, correlation, acknowledgement, and polling mechanisms.

The Cabin must receive meaningful intermediate status information, not only a final result.

Where useful and available, include actual worker counts, such as:

- Active workers.
- Workers still draining.
- Whether new work admission is blocked.

Never invent worker counts or report idle before actual confirmation.

## 13. MT5 Polling and Gateway Delivery

An important architectural requirement is that the MetaTrader component polls for information.

Do not assume that Python can directly push intermediate updates into the Cabin UI.

Investigate the actual MQL5/MT5 polling implementation and the existing Gateway protocol.

Determine:

1. Which component polls the Gateway.
2. Which files or endpoints it polls.
3. How command acknowledgements work.
4. Whether intermediate operation status can be delivered through the existing polling mechanism.
5. How the Cabin obtains the response.
6. Whether a long-running operation currently blocks polling.
7. How request correlation is preserved.
8. How stale or duplicate responses are prevented.

The desired flow is:

- The Cabin submits a Resume command through the existing mechanism.
- The backend begins the operation.
- Intermediate operation snapshots become available through the existing Gateway delivery mechanism.
- MT5 polls and retrieves the available information according to its existing protocol.
- The Cabin receives and displays the corresponding status.
- The final result is delivered and correlated with the original request.

**Do not assume this exact flow is already implemented. Verify it in the actual EA, Python Runner, Gateway, and command-handling code.**

If the existing protocol cannot deliver intermediate snapshots, investigate the smallest compatible extension.

Do not build a parallel push-notification system without proving it is necessary.

## 14. Resume Result JSON

The final Resume result must be saved in:

`Gateway/received/`

This requirement is mandatory.

Reuse the existing Gateway correlation and JSON response conventions.

The result must include, at minimum:

- `request_id`
- `operation`
- `job_id`
- `success`
- `status`
- `message`
- `error`, when applicable
- `created_at`

Important distinction:

- `status` represents the Resume operation status.
- `job_status`, if included, represents the actual Job status.
- Failure of the Resume operation does not automatically mean the Job itself has become `FAILED`.
- If draining fails, the Job status must remain unchanged.

The exact field names and file format must be aligned with the actual Gateway protocol.

Do not introduce a second JSON format or unrelated result directory.

The Cabin must identify the result belonging to its original request and open it using the existing JSON Viewer.

Do not create another JSON Viewer.

## 15. Script Execution and Laravel Process Monitoring

The project must also document how the existing Translation Monitor script is executed and, if necessary, how its execution is observed.

However, this must be investigated under the Minimum Necessary Changes principle.

Do not automatically introduce a Laravel process manager, supervisor, scheduler, daemon, or another background service.

First inspect the actual deployment environment and existing process-management facilities.

Determine the simplest reliable way to answer these questions:

- Who currently starts `scripts/translation_monitor.py`?
- Is it run manually, through a scheduler, through a service manager, or through another existing mechanism?
- Does it need to run continuously?
- Is it already managed by an existing service?
- Does Laravel need to start it, or is displaying its monitoring data sufficient?
- If Laravel is expected to start or manage it, what existing mechanism can do that with minimal changes?
- How can actual process state and errors be observed?
- What happens if the script exits unexpectedly?

If execution monitoring is required, use existing process-management and logging facilities wherever possible.

Do not add unnecessary PID files, status databases, duplicate health-check systems, or new APIs if existing mechanisms already provide the required information.

Separate these concerns:

1. Execution of the Python Translation Monitor.
2. Monitoring of translation Jobs.
3. Presentation of monitoring information in Laravel.

They are related, but they are not automatically the same process or responsibility.

Do not confuse the Translation Monitor with the translation execution Runner.

## 16. Required Investigation Before Implementation

Before proposing implementation changes, inspect the actual repositories and report findings.

### Python repository

Investigate:

- `scripts/translation_monitor.py`
- Translation database access.
- Translation Job and Segment models or queries.
- Translation Runner.
- Worker creation and batch acquisition.
- `resume_translation_job`.
- Existing Gateway command handling.
- Request correlation and response storage.
- Existing process-management mechanisms.
- Existing logs and operational scripts.

### Laravel repository

Investigate:

- Actual branch and working tree.
- Routes.
- Controllers.
- Views.
- Database configuration.
- Access to the Python translation database.
- Existing polling or SSE mechanisms.
- Existing scheduling and process-management facilities.
- Deployment environment, where accessible.

### MT5 repository or EA source

Investigate:

- Actual polling implementation.
- Command retrieval.
- Acknowledgement behavior.
- Intermediate result retrieval.
- Final result retrieval.
- Timeout and retry behavior.

Do not claim that a component exists merely because it was mentioned in an earlier discussion.

## 17. Required Design Report

Before changing application code, provide a concise but technically complete report containing:

1. What currently exists in each repository.
2. How the existing Python Translation Monitor is executed, if this can be verified.
3. Whether Laravel currently executes it or merely displays monitoring information.
4. How monitoring data currently reaches Laravel.
5. The simplest reliable architecture for the required behavior.
6. Existing components that can be reused.
7. Any genuinely missing functionality.
8. The minimum files that would need to change.
9. Alternatives considered and why they are less suitable.
10. Risks, especially database concurrency and worker-drain race conditions.
11. Items that cannot be verified without access to the actual deployment environment.

If something cannot be determined from source code, state that explicitly. Do not guess.

## 18. Documentation Requirements

Update `AGENTS.md` only after completing the investigation.

The revised document must:

- Be written entirely in English.
- Preserve all valid existing requirements.
- Correct outdated Stop-based Resume instructions.
- Clearly document the approved graceful worker-drain design.
- Explicitly state that only one standalone Python Translation Monitor script exists.
- Distinguish the Python script from the Laravel web interface.
- Document the execution-model investigation.
- Include the Minimum Necessary Changes principle.
- Distinguish verified facts from unresolved implementation questions.
- Avoid prescribing unnecessary new infrastructure.
- Retain the existing test and acceptance requirements.
- Avoid contradictions between different sections.

Do not remove useful existing requirements merely to shorten the document.

## 19. Strict Restrictions

For this task:

- Do not modify application code.
- Do not change database schemas.
- Do not alter deployment configuration.
- Do not create new services or scripts.
- Do not create duplicate monitoring functionality.
- Do not assume Laravel must execute the Python monitoring script.
- Do not assume the script is already running as a daemon.
- Do not assume MT5 supports intermediate snapshots until verified.
- Do not kill or force-cancel active worker threads.
- Do not change Job or Segment data before successful worker draining.
- Do not restart services automatically.
- Do not replace existing Gateway protocols without necessity.
- Do not push documentation changes to GitHub without explicit authorization.

If GitHub write access is unavailable, provide the complete revised `AGENTS.md` content for review instead of claiming that it was updated.

## 20. Final Acceptance Criteria

The documentation task is complete only when:

1. The document is entirely in English.
2. The single existing Python Translation Monitor script is correctly identified.
3. Laravel is clearly described as a web monitoring interface, not as a second standalone monitoring script.
4. The script execution model is either verified or explicitly marked for further investigation.
5. The Laravel data-delivery architecture follows the minimum-change principle.
6. The approved graceful worker-drain Resume design replaces the outdated Stop-based design.
7. Intermediate Resume status delivery through the actual MT5 polling mechanism is addressed.
8. Gateway request correlation and final JSON delivery are preserved.
9. Verified facts and unresolved questions are clearly distinguished.
10. No application code or deployment configuration has been changed.

**Final guiding principle: Inspect first. Reuse existing mechanisms. Choose the simplest reliable solution. Implement only what is demonstrably necessary.**
