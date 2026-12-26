
from __future__ import annotations

import multiprocessing
import queue
import threading
import time
import traceback

from app.debate_translator_reference import (
    submit_content,
    process_next_job,
    partition_segments,
    build_batch_translation_prompt,
    parse_partial_json_array,
    save_translated_segment,
    get_pending_translation_segments,
    get_job_glossary,
    claim_translation_job,
    is_job_active,
    fail_job,
    record_bot_event,
    record_job_event,
    make_batch_id,
    _finalize_translation_job,
)

from app.mt5_thinker_room import (
    consult_mt5,
    FIXED_BOT_MODELS,
    start_translation_bots,
)


# ============================================================
# STORAGE QUEUE
# ============================================================

def _queue_event(
    storage_queue,
    job_id,
    event,
    bot_id=None,
    batch_id=None,
):
    storage_queue.put({
        "type": "event",
        "job_id": job_id,
        "event": event,
        "bot_id": bot_id,
        "batch_id": batch_id,
    })


def _queue_bot_event(
    storage_queue,
    job_id,
    batch_id,
    bot_id,
    event,
):
    _queue_event(
        storage_queue,
        job_id,
        event,
        bot_id,
        batch_id,
    )

    storage_queue.put({
        "type": "bot_event",
        "job_id": job_id,
        "batch_id": batch_id,
        "bot_id": bot_id,
        "event": event,
    })


def _storage_worker(job_id, storage_queue):
    """
    The only SQLite writer during translation.

    Handles both translation results and event records.
    """

    while True:
        item = storage_queue.get()

        try:
            if item is None:
                return

            item_type = item["type"]

            if item_type == "event":
                record_job_event(
                    item["job_id"],
                    item["event"],
                    item["bot_id"],
                    item["batch_id"],
                )

            elif item_type == "bot_event":
                record_bot_event(
                    item["job_id"],
                    item["batch_id"],
                    item["bot_id"],
                    item["event"],
                )

            elif item_type == "save":

                saved_count = 0

                for part_id, translated_text in item["translations"]:
                    if save_translated_segment(
                        job_id=job_id,
                        part_id=part_id,
                        translated_text=translated_text,
                        model_key=item["model_key"],
                    ):
                        saved_count += 1

                if saved_count:
                    batch_id = item["batch_id"]
                    bot_id = item["bot_id"]

                    record_bot_event(
                        job_id,
                        batch_id,
                        bot_id,
                        "BATCH_SAVED",
                    )

                    record_job_event(
                        job_id,
                        "BATCH_SAVED",
                        bot_id,
                        batch_id,
                    )

        except Exception:
            traceback.print_exc()

        finally:
            storage_queue.task_done()


# ============================================================
# INITIAL BATCH DISTRIBUTION
# ============================================================

def _initial_batch_assignment(batches, bot_ids):
    """
    Distribute batches approximately equally.
    """

    assignments = {
        bot_id: []
        for bot_id in bot_ids
    }

    for index, batch in enumerate(batches):
        bot_id = bot_ids[index % len(bot_ids)]
        assignments[bot_id].append(batch)

    return assignments


# ============================================================
# CENTRAL REDISTRIBUTION
# ============================================================

def _take_batches_from_largest_owner(
    job_id,
    assignments,
    receiver_id,
    storage_queue,
):
    """
    Transfer ceil(n / 2) free batches from the owner
    with the largest pending assignment.

    Active batches are never included in assignments.
    """

    candidates = [
        (len(batches), bot_id)
        for bot_id, batches in assignments.items()
        if bot_id != receiver_id and batches
    ]

    if not candidates:
        return False

    _, source_id = max(candidates)

    source_batches = assignments[source_id]

    transfer_count = (len(source_batches) + 1) // 2

    transferred = source_batches[:transfer_count]
    del source_batches[:transfer_count]

    assignments[receiver_id].extend(transferred)

    for batch in transferred:
        _queue_bot_event(
            storage_queue,
            job_id,
            make_batch_id(batch),
            receiver_id,
            "BATCH_ASSIGNED",
        )

    return True


# ============================================================
# ONE MT5 REQUEST
# ============================================================

def _translate_one_batch(
    job_id,
    batch,
    bot_id,
    glossary,
    storage_queue,
):
    batch_id = make_batch_id(batch)

    _queue_bot_event(
        storage_queue,
        job_id,
        batch_id,
        bot_id,
        "BATCH_RECEIVED",
    )

    prompt = build_batch_translation_prompt(
        batch,
        glossary=glossary,
    )

    _queue_bot_event(
        storage_queue,
        job_id,
        batch_id,
        bot_id,
        "MT5_REQUEST_STARTED",
    )

    response = consult_mt5(
        inquiry={
            "question": prompt,
            "expected_part_ids": [
                item["part_id"]
                for item in batch
            ],
        },
        consumer_id=bot_id,
    )

    _queue_bot_event(
        storage_queue,
        job_id,
        batch_id,
        bot_id,
        "MT5_RESPONSE_RECEIVED",
    )

    if (
        not isinstance(response, dict)
        or not response.get("success")
    ):
        raise RuntimeError(
            f"{bot_id}: unsuccessful MT5 response."
        )

    model_key = response.get("model_key", "unknown")

    translated_items = parse_partial_json_array(
        response.get("answer", "")
    )

    expected_ids = {
        int(item["part_id"])
        for item in batch
    }

    seen_ids = set()
    translations = []

    for item in translated_items:

        if not isinstance(item, dict):
            continue

        if "id" not in item or "translation" not in item:
            continue

        try:
            part_id = int(item["id"])
        except (TypeError, ValueError):
            continue

        if part_id not in expected_ids:
            continue

        if part_id in seen_ids:
            continue

        translated_text = item["translation"]

        if not isinstance(translated_text, str):
            continue

        if not translated_text.strip():
            continue

        seen_ids.add(part_id)

        translations.append(
            (part_id, translated_text)
        )

    if translations:
        storage_queue.put({
            "type": "save",
            "batch_id": batch_id,
            "bot_id": bot_id,
            "model_key": model_key,
            "translations": translations,
        })


# ============================================================
# BOT WORKER
# ============================================================

def _bot_worker(
    job_id,
    bot_id,
    assignments,
    scheduler,
    scheduler_condition,
    glossary,
    storage_queue,
):
    """
    One worker per bot.

    Each bot has at most one active MT5 request.
    """

    idle_logged = False

    while True:

        batch = None

        with scheduler_condition:

            while True:

                # Take one of this bot's own batches.
                if assignments[bot_id]:
                    batch = assignments[bot_id].pop(0)
                    scheduler["active_count"] += 1
                    idle_logged = False
                    break

                # Enter idle state only once per idle period.
                if not idle_logged:
                    _queue_bot_event(
                        storage_queue,
                        job_id,
                        "",
                        bot_id,
                        "BOT_IDLE",
                    )
                    idle_logged = True

                # Request work from the largest free owner.
                transferred = _take_batches_from_largest_owner(
                    job_id,
                    assignments,
                    bot_id,
                    storage_queue,
                )

                if transferred:
                    continue

                # No free batches, but another bot is active.
                if scheduler["active_count"] > 0:
                    scheduler_condition.wait()
                    continue

                # No free or active batches remain.
                return

        try:

            if not is_job_active(job_id):
                return

            _translate_one_batch(
                job_id,
                batch,
                bot_id,
                glossary,
                storage_queue,
            )

        except Exception:

            traceback.print_exc()

            _queue_bot_event(
                storage_queue,
                job_id,
                make_batch_id(batch),
                bot_id,
                "BATCH_FAILED",
            )

        finally:

            with scheduler_condition:
                scheduler["active_count"] -= 1
                scheduler_condition.notify_all()


# ============================================================
# ONE TRANSLATION CYCLE
# ============================================================

def _run_translation_cycle(
    job_id,
    batches,
    bot_ids,
    glossary,
):
    assignments = _initial_batch_assignment(
        batches,
        bot_ids,
    )

    scheduler = {
        "active_count": 0,
    }

    scheduler_condition = threading.Condition()

    storage_queue = queue.Queue()

    storage_thread = threading.Thread(
        target=_storage_worker,
        args=(job_id, storage_queue),
        name="translation-storage",
        daemon=False,
    )

    storage_thread.start()

    # Initial assignment events.
    for bot_id, bot_batches in assignments.items():
        for batch in bot_batches:
            _queue_bot_event(
                storage_queue,
                job_id,
                make_batch_id(batch),
                bot_id,
                "BATCH_ASSIGNED",
            )

    bot_threads = []

    for bot_id in bot_ids:

        thread = threading.Thread(
            target=_bot_worker,
            args=(
                job_id,
                bot_id,
                assignments,
                scheduler,
                scheduler_condition,
                glossary,
                storage_queue,
            ),
            name=f"translation-{bot_id}",
            daemon=False,
        )

        bot_threads.append(thread)
        thread.start()

    # Wait until every bot has exhausted its work.
    for thread in bot_threads:
        thread.join()

    # All producers have stopped.
    # Drain every queued database operation.
    storage_queue.join()

    # Stop the storage worker.
    storage_queue.put(None)
    storage_queue.join()
    storage_thread.join()


# ============================================================
# CHILD PROCESS ENTRY POINT
# ============================================================

def _translation_child_entry(job_id, connection):

    try:

        if not claim_translation_job(job_id):
            connection.send({
                "job_id": job_id,
                "status": "NOT_CLAIMED",
            })
            return

        started_bots = start_translation_bots()

        if started_bots <= 0:
            raise RuntimeError(
                "No translation bots are available."
            )

        bot_ids = list(FIXED_BOT_MODELS)[:started_bots]

        if not bot_ids:
            raise RuntimeError(
                "No active bot IDs are configured."
            )

        glossary = get_job_glossary(job_id)

        cycle = 0

        while True:

            if not is_job_active(job_id):
                raise RuntimeError(
                    "Translation job is no longer active."
                )

            pending = get_pending_translation_segments(job_id)

            if not pending:

                result = _finalize_translation_job(job_id)

                if result.get("status") == "COMPLETED":
                    connection.send(result)
                    return

                continue

            batches = partition_segments(pending)

            if not batches:
                raise RuntimeError(
                    "Pending segments produced no batches."
                )

            cycle += 1

            before_count = len(pending)

            print(
                "[TRANSLATION CYCLE] "
                f"job={job_id} "
                f"cycle={cycle} "
                f"segments={before_count} "
                f"batches={len(batches)} "
                f"bots={len(bot_ids)}"
            )

            _run_translation_cycle(
                job_id,
                batches,
                bot_ids,
                glossary,
            )

            remaining = get_pending_translation_segments(job_id)

            after_count = len(remaining)

            print(
                "[TRANSLATION PROGRESS] "
                f"job={job_id} "
                f"translated={before_count - after_count} "
                f"remaining={after_count}"
            )

            # Preserve the reference behavior:
            # no progress means wait and resume the pending work.
            if after_count >= before_count:
                time.sleep(3)

    except Exception as exc:

        traceback.print_exc()

        try:
            fail_job(job_id, str(exc))
        except Exception:
            traceback.print_exc()

        try:
            connection.send({
                "job_id": job_id,
                "status": "FAILED",
                "error": str(exc),
                "resume_available": True,
            })
        except (BrokenPipeError, EOFError, OSError):
            pass

    finally:
        connection.close()


# ============================================================
# PUBLIC API
# ============================================================

def resume_translation_job(job_id: str) -> dict:
    """
    Run the translation in a dedicated child process.
    The parent waits for finalization and receives its result.
    """

    context = multiprocessing.get_context("spawn")

    parent_connection, child_connection = context.Pipe(
        duplex=False
    )

    process = context.Process(
        target=_translation_child_entry,
        args=(job_id, child_connection),
        name=f"translation-job-{job_id}",
    )

    try:
        process.start()

    except Exception:
        parent_connection.close()
        child_connection.close()
        raise

    child_connection.close()

    try:
        result = parent_connection.recv()

    except EOFError:
        result = {
            "job_id": job_id,
            "status": "FAILED",
            "error": (
                "Translation child exited without "
                "returning a result."
            ),
            "resume_available": True,
        }

    finally:
        parent_connection.close()
        process.join()

    if process.exitcode not in (0, None):
        if result.get("status") != "COMPLETED":
            result["child_exitcode"] = process.exitcode

    return result




#####################################
##########<!-- OLD -->###############
#####################################


from __future__ import annotations

import multiprocessing
import queue
import threading
import time
import traceback

from app.debate_translator_reference import (
    # Public API retained from the reference implementation
    submit_content,
    process_next_job,

    # Segment and batch helpers
    extract_translation_segments,
    partition_segments,
    build_batch_translation_prompt,
    parse_partial_json_array,
    save_translated_segment,

    # Database and job helpers
    get_connection,
    get_pending_translation_segments,
    get_job_glossary,
    claim_translation_job,
    is_job_active,
    fail_job,

    # Event logging
    record_bot_event,
    record_job_event,

    # Batch and finalization helpers
    make_batch_id,
    _finalize_translation_job,
)

from app.mt5_thinker_room import (
    consult_mt5,
    FIXED_BOT_MODELS,
    start_translation_bots,
)


from __future__ import annotations

import multiprocessing
import queue
import threading
import time
import traceback

from app.debate_translator_reference import (
    submit_content,
    process_next_job,
    extract_translation_segments,
    partition_segments,
    build_batch_translation_prompt,
    parse_partial_json_array,
    save_translated_segment,
    get_pending_translation_segments,
    get_job_glossary,
    claim_translation_job,
    is_job_active,
    fail_job,
    record_bot_event,
    record_job_event,
    make_batch_id,
    _finalize_translation_job,
)

from app.mt5_thinker_room import (
    consult_mt5,
    FIXED_BOT_MODELS,
    start_translation_bots,
)


# ============================================================
# BATCH SCHEDULER
# ============================================================

def _record_batch_event(job_id, batch, bot_id, event):
    batch_id = make_batch_id(batch)

    record_bot_event(
        job_id,
        batch_id,
        bot_id,
        event,
    )

    record_job_event(
        job_id,
        event,
        bot_id,
        batch_id,
    )


def _initial_batch_assignment(batches, bot_ids):
    """
    Distribute all batches approximately equally.
    """

    assignments = {
        bot_id: []
        for bot_id in bot_ids
    }

    for index, batch in enumerate(batches):
        bot_id = bot_ids[index % len(bot_ids)]
        assignments[bot_id].append(batch)

    return assignments


def _take_batches_from_largest_owner(
    assignments,
    receiver_id,
):
    """
    Transfer the larger half of the largest owner's
    free batches to an idle bot.

    Active batches are not stored in assignments
    and therefore cannot be transferred.
    """

    candidates = [
        (len(batches), bot_id)
        for bot_id, batches in assignments.items()
        if bot_id != receiver_id and batches
    ]

    if not candidates:
        return False

    _, source_id = max(candidates)

    source_batches = assignments[source_id]

    transfer_count = (len(source_batches) + 1) // 2

    transferred = source_batches[:transfer_count]

    del source_batches[:transfer_count]

    assignments[receiver_id].extend(transferred)

    for batch in transferred:
        _record_batch_event(
            _CURRENT_JOB_ID,
            batch,
            receiver_id,
            "BATCH_ASSIGNED",
        )

    return True


# ============================================================
# STORAGE WORKER
# ============================================================

def _storage_worker(job_id, storage_queue):
    """
    The only thread that writes translation results
    into the translation database.
    """

    while True:
        item = storage_queue.get()

        try:
            if item is None:
                return

            batch_id = item["batch_id"]
            bot_id = item["bot_id"]
            model_key = item["model_key"]
            translations = item["translations"]

            saved_count = 0

            for part_id, translated_text in translations:
                saved = save_translated_segment(
                    job_id=job_id,
                    part_id=part_id,
                    translated_text=translated_text,
                    model_key=model_key,
                )

                if saved:
                    saved_count += 1

            if saved_count:
                record_bot_event(
                    job_id,
                    batch_id,
                    bot_id,
                    "BATCH_SAVED",
                )

                record_job_event(
                    job_id,
                    "BATCH_SAVED",
                    bot_id,
                    batch_id,
                )

        except Exception:
            traceback.print_exc()

        finally:
            storage_queue.task_done()


# ============================================================
# TRANSLATION WORKER
# ============================================================

def _translate_one_batch(
    job_id,
    batch,
    bot_id,
    storage_queue,
):
    batch_id = make_batch_id(batch)

    _record_batch_event(
        job_id,
        batch,
        bot_id,
        "BATCH_RECEIVED",
    )

    prompt = build_batch_translation_prompt(
        batch,
        glossary=get_job_glossary(job_id),
    )

    record_bot_event(
        job_id,
        batch_id,
        bot_id,
        "MT5_REQUEST_STARTED",
    )

    record_job_event(
        job_id,
        "MT5_REQUEST_STARTED",
        bot_id,
        batch_id,
    )

    response = consult_mt5(
        inquiry={
            "question": prompt,
            "expected_part_ids": [
                item["part_id"]
                for item in batch
            ],
        },
        consumer_id=bot_id,
    )

    record_bot_event(
        job_id,
        batch_id,
        bot_id,
        "MT5_RESPONSE_RECEIVED",
    )

    record_job_event(
        job_id,
        "MT5_RESPONSE_RECEIVED",
        bot_id,
        batch_id,
    )

    if (
        not isinstance(response, dict)
        or not response.get("success")
    ):
        raise RuntimeError(
            f"{bot_id}: unsuccessful MT5 response."
        )

    model_key = response.get("model_key", "unknown")

    translated_items = parse_partial_json_array(
        response.get("answer", "")
    )

    expected_ids = {
        int(item["part_id"])
        for item in batch
    }

    seen_ids = set()
    translations = []

    for item in translated_items:

        if not isinstance(item, dict):
            continue

        if "id" not in item or "translation" not in item:
            continue

        try:
            part_id = int(item["id"])
        except (TypeError, ValueError):
            continue

        if part_id not in expected_ids:
            continue

        if part_id in seen_ids:
            continue

        translated_text = item["translation"]

        if not isinstance(translated_text, str):
            continue

        if not translated_text.strip():
            continue

        seen_ids.add(part_id)

        translations.append(
            (part_id, translated_text)
        )

    if translations:
        storage_queue.put({
            "batch_id": batch_id,
            "bot_id": bot_id,
            "model_key": model_key,
            "translations": translations,
        })


def _bot_worker(
    job_id,
    bot_id,
    assignments,
    scheduler_condition,
    storage_queue,
):
    """
    Each bot processes only one batch at a time.

    When its own free batches are exhausted,
    it requests more work from the central scheduler.
    """

    while True:

        batch = None

        with scheduler_condition:

            while True:

                # First: take a batch assigned to this bot.
                if assignments[bot_id]:
                    batch = assignments[bot_id].pop(0)
                    break

                # Second: request batches from the largest owner.
                transferred = _take_batches_from_largest_owner(
                    assignments,
                    bot_id,
                )

                if transferred:
                    continue

                # No free batches are available.
                # Wait while another bot is translating.
                if scheduler_condition.active_count > 0:
                    scheduler_condition.wait()
                    continue

                # No free or active batches remain.
                return

            scheduler_condition.active_count += 1

        try:
            if not is_job_active(job_id):
                return

            _translate_one_batch(
                job_id,
                batch,
                bot_id,
                storage_queue,
            )

        except Exception:
            traceback.print_exc()

            _record_batch_event(
                job_id,
                batch,
                bot_id,
                "BATCH_FAILED",
            )

        finally:
            with scheduler_condition:
                scheduler_condition.active_count -= 1
                scheduler_condition.notify_all()

    record_bot_event(
        job_id,
        "",
        bot_id,
        "BOT_IDLE",
    )

    record_job_event(
        job_id,
        "BOT_IDLE",
        bot_id,
    )


# ============================================================
# ONE TRANSLATION CYCLE
# ============================================================

_CURRENT_JOB_ID = None


def _run_translation_cycle(job_id, batches, bot_ids):

    global _CURRENT_JOB_ID
    _CURRENT_JOB_ID = job_id

    assignments = _initial_batch_assignment(
        batches,
        bot_ids,
    )

    scheduler_condition = threading.Condition()
    scheduler_condition.active_count = 0

    storage_queue = queue.Queue()

    storage_thread = threading.Thread(
        target=_storage_worker,
        args=(job_id, storage_queue),
        name="translation-storage",
        daemon=False,
    )

    storage_thread.start()

    bot_threads = []

    for bot_id in bot_ids:

        thread = threading.Thread(
            target=_bot_worker,
            args=(
                job_id,
                bot_id,
                assignments,
                scheduler_condition,
                storage_queue,
            ),
            name=f"translation-{bot_id}",
            daemon=False,
        )

        bot_threads.append(thread)
        thread.start()

    for thread in bot_threads:
        thread.join()

    # All bots have stopped producing results.
    # Wait until every queued result has been stored.
    storage_queue.join()

    storage_queue.put(None)
    storage_queue.join()

    storage_thread.join()


# ============================================================
# CHILD PROCESS
# ============================================================

def _translation_child_entry(job_id, connection):

    try:

        if not claim_translation_job(job_id):
            connection.send({
                "job_id": job_id,
                "status": "NOT_CLAIMED",
            })
            return

        started_bots = start_translation_bots()

        if started_bots <= 0:
            raise RuntimeError(
                "No translation bots are available."
            )

        bot_ids = list(FIXED_BOT_MODELS)[:started_bots]

        cycle = 0

        while True:

            if not is_job_active(job_id):
                raise RuntimeError(
                    "Translation job is no longer active."
                )

            pending = get_pending_translation_segments(job_id)

            if not pending:
                result = _finalize_translation_job(job_id)

                if result.get("status") == "COMPLETED":
                    connection.send(result)
                    return

                continue

            batches = partition_segments(pending)

            if not batches:
                raise RuntimeError(
                    "Pending segments produced no batches."
                )

            cycle += 1

            before_count = len(pending)

            print(
                "[TRANSLATION CYCLE] "
                f"job={job_id} "
                f"cycle={cycle} "
                f"segments={before_count} "
                f"batches={len(batches)} "
                f"bots={len(bot_ids)}"
            )

            _run_translation_cycle(
                job_id,
                batches,
                bot_ids,
            )

            remaining = get_pending_translation_segments(job_id)

            after_count = len(remaining)

            print(
                "[TRANSLATION PROGRESS] "
                f"job={job_id} "
                f"translated={before_count - after_count} "
                f"remaining={after_count}"
            )

            if after_count >= before_count:
                time.sleep(3)

    except Exception as exc:

        traceback.print_exc()

        fail_job(job_id, str(exc))

        connection.send({
            "job_id": job_id,
            "status": "FAILED",
            "error": str(exc),
            "resume_available": True,
        })

    finally:
        connection.close()


# ============================================================
# PUBLIC API
# ============================================================

def resume_translation_job(job_id: str) -> dict:
    """
    Run translation inside a dedicated child process.

    The parent waits until the child completes finalization
    and returns its result.
    """

    context = multiprocessing.get_context("spawn")

    parent_connection, child_connection = context.Pipe(
        duplex=False
    )

    process = context.Process(
        target=_translation_child_entry,
        args=(job_id, child_connection),
        name=f"translation-job-{job_id}",
    )

    process.start()
    child_connection.close()

    try:
        result = parent_connection.recv()

    except EOFError:
        result = {
            "job_id": job_id,
            "status": "FAILED",
            "error": (
                "Translation child process exited "
                "without returning a result."
            ),
            "resume_available": True,
        }

    finally:
        parent_connection.close()
        process.join()

    if process.exitcode not in (0, None):
        if result.get("status") != "COMPLETED":
            result["child_exitcode"] = process.exitcode

    return result

