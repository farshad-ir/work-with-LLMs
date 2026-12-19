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

The existing `resume_translation_job(job_id)` function is the central Python entry point for resuming a translation job. Its implementation
