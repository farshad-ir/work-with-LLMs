# AGENTS.md
# Translation Lifecycle, Monitoring, and Resume Architecture

## 1. Mission

This document defines the engineering requirements and investigation plan for the translation lifecycle, progress monitoring, and safe resumption of translation jobs.

The objective is to make it possible to resume an interrupted or stalled translation job without retranslating segments that have already been successfully translated.

The architecture covered by this document is:

**Laravel Translation Monitor → HTTP Request → Python Translation Engine → Translation Workers**

The Laravel application provides the web interface and the Resume button. The Python application owns the translation process, job state transitions, worker execution, and translation recovery.

The Cabin, MT5 interface, and Gateway command flow are not part of this Resume mechanism and must not be modified or treated as dependencies.

---

## 2. Core Engineering Principles

All implementation work must follow these principles:

1. **Inspect Before Changing:** Always inspect the actual source code and execution flow before proposing or implementing a change.
2. **Minimum Necessary Changes:** Make the smallest reliable changes that solve the problem. Avoid unnecessary architectural complexity.
3. **Preserve Existing Behavior:** Do not modify unrelated translation, monitoring, or application functionality.
4. **No Assumptions:** Distinguish verified facts from proposed designs and unresolved technical questions.
5. **Avoid Duplicate Translation:** Successfully translated segments must never be translated again during Resume.
6. **Safe Worker Shutdown:** Workers must be allowed to finish their current batch before stopping.
7. **Independent Monitoring:** The monitoring interface must not be responsible for executing the translation itself.
8. **Browser Independence:** Closing or refreshing the browser must not interrupt an already-running translation operation.
9. **Shared State:** Any state that must be observed by different processes must be stored in a shared and reliable location, not only in process memory.

---

## 3. Current Architecture and Responsibilities

### 3.1 Laravel

Laravel is responsible for:

- Displaying translation jobs and their progress.
- Showing the current status of each job.
- Providing the Resume button.
- Sending the Resume request to the Python application.
- Receiving the initial response from Python.
- Displaying updated job status and progress.

Laravel is the web interface and request initiator. It must not independently execute translation batches.

### 3.2 Python Translation Engine

Python is responsible for:

- Managing translation job execution.
- Retrieving untranslated segments.
- Dividing pending segments into batches.
- Creating and managing translation workers.
- Saving translated segments.
- Handling worker failures.
- Resuming interrupted translation jobs.
- Managing the Gate and worker shutdown process, if implemented.

The existing `resume_translation_job(job_id)` function is the central Python entry point for resuming a translation job. Its implementation must be inspected before any changes are made.

### 3.3 Python Translation Monitor

The existing monitoring script is:

`scripts/translation_monitor.py`

Do not create a second monitoring script.

The monitoring system must distinguish between:

- A job that is actively making progress.
- A job that is still marked as translating but has stopped making progress.
- A completed job.
- A failed job that can be resumed.

Progress must be based on successfully translated segments, not merely on the number of HTTP requests, worker activity, or process memory.

---

## 4. Mandatory Investigation: Resume Button to Python

Before implementing or modifying Resume functionality, investigate the complete execution path initiated by clicking the Resume button on the Laravel web page.

The investigation must answer the following question:

**When the user clicks the Resume button on the web page, through which exact frontend action, Laravel route, controller, and HTTP request does the operation reach the Python application?**

Trace the entire chain:

1. Identify the Resume button in the Laravel web interface.
2. Identify the exact frontend action triggered by clicking it.
   - JavaScript function
   - Form submission
   - AJAX request
   - Fetch request
   - Or another mechanism
3. Identify the Laravel route receiving the request.
4. Identify the Laravel controller or service handling that route.
5. Identify the HTTP request Laravel sends to Python.
6. Identify the exact Python endpoint receiving that request.
7. Identify how `job_id` is passed to Python.
8. Identify the exact Python function called after the request is received.
9. Confirm whether the endpoint invokes `resume_translation_job(job_id)` directly or uses another execution mechanism.

Document the actual file paths, route definitions, function names, HTTP method, and execution sequence.

Do not assume that any of these components exist in a particular form. Verify them in the source code.

### 4.1 HTTP GET Execution Semantics

The Resume operation is initiated through an HTTP GET request from Laravel to Python.

However, **GET only describes the HTTP request method. It does not determine whether translation runs synchronously or in the background.**

Inspect the actual Python endpoint and its complete call chain to determine which behavior is implemented:

**Option A — Synchronous Execution**

The endpoint calls `resume_translation_job(job_id)` directly and the HTTP request remains open until the function returns.

**Option B — Background Execution**

The endpoint starts the translation operation in a background process or worker and returns an HTTP response without waiting for translation to finish.

Do not assume either behavior.

Document:

- The verified execution model.
- What response Laravel receives.
- Whether the HTTP request remains open during translation.
- How Laravel obtains subsequent job status and progress.
- What happens if the browser disconnects or the HTTP request times out.

Do not change the execution model until the existing implementation has been understood.

---

## 5. Verified Python Translation Behavior

The following existing implementation details have been identified and must be rechecked against the current source before modifying them.

### 5.1 Resume Entry Point

The Python function:

`resume_translation_job(job_id)`

is responsible for starting or resuming translation.

Its current behavior includes:

- Claiming the translation job.
- Retrieving untranslated segments.
- Partitioning pending segments into batches.
- Starting translation workers.
- Waiting for worker completion.
- Finalizing the job.
- Handling exceptions and reporting failures.

### 5.2 Avoiding Duplicate Translation

The function retrieves pending segments through:

`get_pending_translation_segments(job_id)`

This is important because successfully translated segments are excluded from the pending work.

The Resume mechanism must preserve this behavior.

Never rebuild the Resume process in a way that causes completed segments to be translated again.

### 5.3 Worker Architecture

The current implementation uses:

- `ThreadPoolExecutor`
- `Queue`
- `_translate_worker()`
- `translate_batch()`

The worker function processes one batch at a time and then attempts to retrieve another batch from the shared queue.

The current implementation can use up to five workers for a job.

Worker identifiers such as `bot1`, `bot2`, and so on must be preserved unless a separate, justified change is approved.

### 5.4 Job Claiming

The current `claim_translation_job(job_id)` implementation accepts jobs in the `COOKED` or `FAILED` states and changes their status to `TRANSLATING`.

This existing behavior is important for Resume.

Before implementing a new handoff mechanism, inspect the claim function and determine how a job that is already marked `TRANSLATING` can be safely handed over to a new execution.

Do not bypass the existing claim mechanism without understanding its purpose.

---

## 6. Gate and Drain Mechanism

A simple and reliable mechanism is required to stop existing workers safely before another execution takes ownership of the same job.

Avoid complicated distributed locking, lease systems, or unnecessary layers of synchronization.

### 6.1 Gate

The Gate controls whether workers may continue taking new batches.

The intended behavior is:

- A newly created translation job starts with its Gate open.
- When a controlled shutdown or Resume handoff is requested, the Gate is closed.
- Workers that are already translating a batch are allowed to finish that batch.
- Before taking another batch, each worker checks the Gate.
- If the Gate is closed, the worker must not continue with another batch.

The Gate state must be stored somewhere accessible to the relevant execution processes.

Do not rely exclusively on a Python variable in process memory if the request handler and workers may run in different processes.

A shared SQLite-backed state is a candidate, but inspect the current database structure before deciding how to implement it.

### 6.2 Drain

Drain means waiting until all currently active workers have finished their current batches and stopped taking new work.

The intended sequence is:

1. Close the Gate.
2. Allow active workers to finish their current batches.
3. Prevent workers from taking additional batches.
4. Wait until the old execution has fully drained.
5. Confirm that the old execution no longer owns active workers for this job.
6. Allow the new execution to take ownership and resume the pending segments.

A worker must not be terminated in the middle of saving a translated batch.

### 6.3 Acceptable Race Behavior

The implementation does not need to solve every possible race with a complicated synchronization system.

If a worker happens to take another batch at nearly the same time that the Gate is closed, it may finish that batch. It must then observe the closed Gate before taking further work.

The important requirement is that the old execution eventually drains completely before another execution takes ownership.

### 6.4 Gate Reopening

The implementation must define precisely when the Gate is reopened.

The intended lifecycle is:

- Close the Gate to stop the previous workers.
- Complete the Drain.
- Transfer execution ownership.
- Ensure the resumed workers are permitted to process pending batches.
- Restore the Gate to its appropriate final state when the job terminates.

The Gate must never remain closed in a way that prevents the resumed workers from making progress.

The exact transition points must be documented alongside the implementation.

---

## 7. Job Status Lifecycle

The job status transitions must be explicit and consistent.

The existing Python claim mechanism accepts `COOKED` and `FAILED` jobs and changes them to `TRANSLATING`.

The intended translation lifecycle also requires the job to move from:

`TRANSLATE → REVIEW`

when the translation phase is completed and the job is ready for review.

Before implementation, investigate the existing status definitions and all code that reads or changes them.

In particular, determine:

- How an interrupted `TRANSLATING` job is represented.
- How the old execution relinquishes ownership after Drain.
- Which status allows the existing Resume claim mechanism to accept the job.
- When the job transitions to `REVIEW`.
- How failed and partially completed jobs remain resumable.

Do not change a job status merely to bypass a claim restriction.

If a status transition is required to make the handoff work, document its purpose and verify that it does not incorrectly represent an incomplete job as completed.

---

## 8. Progress Detection and Stale Jobs

Progress must be measured using the number of successfully translated segments.

Do not rely solely on:

- HTTP activity.
- Worker existence.
- Process activity.
- `updated_at`.
- Number of requests sent to a translation model.

The existing `save_translated_segment()` implementation must be checked to determine whether it updates the job timestamp.

If it does not, `updated_at` cannot independently establish whether translation is progressing.

The monitoring system should detect a job that remains in `TRANSLATING` while its successfully translated segment count has not changed for the configured stale threshold.

If stale detection is implemented in more than one place, ensure that both implementations use consistent definitions of progress.

If Laravel independently calculates stale status, it must not reset its baseline on every page refresh. The baseline and relevant timestamps must be persisted reliably.

---

## 9. Database and Process Considerations

Before implementing shared Gate or Drain state, inspect the actual database and process architecture.

The following points must be verified:

- Which SQLite database is used by the translation engine.
- Whether SQLite WAL mode is enabled.
- Whether Laravel and Python access the same database file.
- Whether both applications have appropriate filesystem permissions.
- Whether WAL sidecar files are accessible where required.
- Whether the Python endpoint runs in the same process as the workers.
- Whether workers are created inside the request process or in a separate process.
- Whether the execution process survives the end of an HTTP request.
- How the existing Python monitoring process is started and maintained.

Do not assume that Laravel can access Python's database or filesystem simply because both applications are deployed on the same server.

Do not create a new database or monitoring process unless the existing architecture genuinely requires it.

---

## 10. Laravel Monitoring and Status Updates

Laravel must display the actual state of the Python translation job.

Inspect the existing monitoring implementation before adding polling, SSE, or another update mechanism.

Prefer the simplest mechanism already supported by the project.

The monitoring interface must be able to distinguish:

- Pending translation.
- Active translation.
- Translation with no recent progress.
- Failed translation.
- Completed translation ready for review.

The browser must not be responsible for keeping the translation alive.

Refreshing the page or closing the browser must not terminate an independent translation process.

---

## 11. Implementation Strategy

Work in the following order.

### Phase 1 — Source Code Investigation

Inspect the complete Laravel-to-Python Resume execution path.

Inspect the Python functions involved in:

- Job claiming.
- Job resumption.
- Batch partitioning.
- Worker execution.
- Segment persistence.
- Job finalization.
- Failure handling.
- Progress monitoring.

Produce a concise report containing:

- Verified facts.
- Existing implementation details.
- Identified problems.
- Proposed changes.
- Unresolved questions.

Do not start modifying code before this investigation is complete.

### Phase 2 — Resume Execution Flow

Confirm the actual HTTP execution model.

Document whether the Python endpoint executes translation synchronously or starts it in the background.

Confirm how Laravel receives the initial response and obtains subsequent status updates.

### Phase 3 — Gate and Drain

Design and implement the smallest reliable Gate and Drain mechanism.

Ensure that existing workers finish their current batches and stop before continuing with additional batches after observing the closed Gate.

Ensure that the old execution has fully drained before another execution takes ownership.

### Phase 4 — Job Handoff and Resume

Integrate the handoff with the existing `resume_translation_job(job_id)` function.

Preserve the existing claim mechanism wherever possible.

Ensure that only pending segments are processed.

Ensure that a failed or interrupted job can be resumed without duplicating successful translations.

### Phase 5 — Status and Monitoring

Verify all status transitions, including the transition from `TRANSLATE` to `REVIEW`.

Ensure that progress and stale detection are based on persisted translation results.

Ensure that Laravel displays the real Python job state.

### Phase 6 — Testing

Test the following scenarios:

1. Resume a job that has failed.
2. Resume a job that was interrupted during translation.
3. Resume a job with some segments already translated.
4. Confirm that completed segments are not translated again.
5. Request a handoff while workers are processing batches.
6. Confirm that active workers finish their current batches.
7. Confirm that workers do not continue indefinitely after the Gate is closed.
8. Confirm that the old execution drains before a new execution starts.
9. Confirm that the resumed execution processes the remaining segments.
10. Confirm that the job eventually reaches the correct final status.
11. Refresh or close the Laravel page and confirm that translation continues independently.
12. Confirm that Laravel displays the correct progress and job status.

---

## 12. Unresolved Questions — Must Be Verified Before Implementation

The following questions must be answered from the actual source code:

1. What exact frontend action is triggered by clicking Resume in Laravel?
2. Which Laravel route and controller receive the request?
3. Which Python endpoint receives the HTTP GET request?
4. How is `job_id` passed from Laravel to Python?
5. Does the Python endpoint execute `resume_translation_job(job_id)` synchronously or start it in the background?
6. How does Laravel obtain subsequent execution status?
7. Do the workers and HTTP handler run in the same process?
8. What is the safest minimal way to store and share Gate state?
9. How can the old execution confirm that all workers have drained?
10. How should the existing claim mechanism accept ownership after Drain?
11. How are job statuses transitioned, particularly from `TRANSLATE` to `REVIEW`?
12. Does the existing monitoring system already provide all required progress information?

These questions must not be answered through assumptions.

---

## 13. Final Engineering Requirements

The final implementation must satisfy all of the following:

- Laravel remains the interface and initiator of Resume.
- Python remains responsible for translation execution.
- The complete Laravel-to-Python request path is documented.
- HTTP GET execution semantics are verified from the actual code.
- Existing workers finish their current batches before stopping.
- The old execution drains before a new execution takes ownership.
- The resumed execution processes only untranslated segments.
- Successfully translated segments are never translated again.
- The existing monitoring script is reused.
- Job status transitions remain consistent.
- The implementation remains simple and maintainable.
- No unnecessary Cabin, MT5, or Gateway modifications are introduced.

**The priority is a reliable Resume mechanism with the smallest necessary code changes, not a more complicated architecture.**

دقیقاً. این بار باید روش کار را عوض کنیم: **اول ارتباط دو طرف را راه می‌اندازیم و آزمایش می‌کنیم؛ بعد می‌رویم سراغ منطق داخلی Resume.** نه اینکه از همان ابتدا درگیر Gate و Drain و Worker و مالکیت شویم.

این روش را به‌عنوان بخش جدیدی به `AGENTS.md` اضافه می‌کنیم:

## **روش اجرایی مرحله‌ای (Implementation Workflow)**

**اصل اساسی:** ارتباط Laravel و Python باید پیش از تکمیل منطق داخلی Resume به‌صورت مستقل برقرار و آزمایش شود.

### **مرحله ۱ ـ دریافت فرمان Resume در Python**

- فرض می‌کنیم Laravel فرمان Resume را صادر کرده است.
- در Python یک تابع برای دریافت و اجرای فرمان خواهیم داشت.
- این تابع باید فرمان را از طریق GET دریافت کند.
- تفسیرکننده فعلی GET هنوز فرمان موردنظر را پشتیبانی نمی‌کند؛ ابتدا باید اصلاح شود.
- در این مرحله فقط دریافت و تشخیص صحیح فرمان را آزمایش می‌کنیم؛ لازم نیست منطق کامل Resume اجرا شود.

### **مرحله ۲ ـ اعلام پایان Resume از Python**

- در Python تابعی خواهیم داشت که اعلام کند عملیات Resume تمام شده است.
- این اعلام باید از طریق GET در اختیار Laravel قرار بگیرد.
- هدف فعلی، آزمایش رفت‌وبرگشت پیام است، نه تکمیل الگوریتم ترجمه.

### **مرحله ۳ ـ آزمایش ارتباط با دستورات GET**

- از طریق خط فرمان Laravel درخواست GET ارسال می‌کنیم.
- دریافت فرمان در Python را آزمایش می‌کنیم.
- پاسخ Python به Laravel و پیام‌های وضعیت را نیز با GET آزمایش می‌کنیم.
- باید مشخص شود دریافت‌کننده پیام در سمت مقابل کدام تابع یا endpoint است.
- تا وقتی این ارتباط مستقل و قابل اطمینان کار نکرده، وارد مراحل بعد نمی‌شویم.

### **مرحله ۴ ـ اتصال رابط کاربری**

- پس از موفقیت آزمایش‌های خط فرمان، دکمه Resume در صفحه اصلی را با JavaScript به توابع و endpointهای آماده‌شده متصل می‌کنیم.
- با ابزار توسعه مرورگر (F12) درخواست‌ها، پاسخ‌ها و پیام‌ها را بررسی می‌کنیم.
- در این مرحله باید دکمه و نمایش پیام‌ها واقعاً کار کنند.

### **مرحله ۵ ـ فعال‌سازی منطق واقعی Resume**

- حالا که ارتباط، فرمان و پیام‌رسانی درست کار می‌کنند، به توابع Python برمی‌گردیم.
- منطق واقعی Resume را در تابع اجرایی قرار می‌دهیم.
- Gate، Drain، توقف Workerها، انتقال مالکیت و ادامه ترجمه در همین مرحله پیاده‌سازی و آزمایش می‌شوند.
- مشکلات الگوریتم داخلی را از مشکلات ارتباطی Laravel و Python جدا نگه می‌داریم.

### **مرحله ۶ ـ آزمایش یکپارچه**

- دکمه Resume را از صفحه اصلی اجرا می‌کنیم.
- فرمان به Python می‌رسد.
- عملیات Resume اجرا می‌شود.
- پیام‌های وضعیت و پایان عملیات به Laravel بازمی‌گردند.
- نتیجه در صفحه اصلی نمایش داده می‌شود.

**قاعده مهم برای ادامه پروژه:**

تا زمانی که یک مرحله با آزمایش واقعی تأیید نشده، وارد مرحله بعد نمی‌شویم. در هر مرحله فقط همان بخش را تکمیل می‌کنیم؛ نه بازطراحی کل سیستم و نه پیش‌بینی مشکلات مراحل بعد.

یک نکته را هم صریح ثبت می‌کنم: در مرحله ۲ و ۳ باید دقیقاً مشخص کنیم GET در کدام جهت استفاده می‌شود و کدام طرف درخواست را می‌فرستد و کدام طرف دریافت می‌کند. صرف گفتن «پیام با GET» برای طراحی endpoint کافی نیست.

**من با این روش موافقم.** فقط بند ششم را هم بعد از توضیحت اضافه می‌کنیم؛ فعلاً چیزی را در GitHub تغییر نمی‌دهم تا خودت ادامه روش را بگویی.
