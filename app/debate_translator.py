
from __future__ import annotations

import multiprocessing
import queue
import threading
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

from app.gateway_logging import log_model_usage


# ============================================================
# MODEL USAGE LOG
# ============================================================

def _log_scheduler(message, bot_id="scheduler"):
    try:
        log_model_usage(
            consumer="scheduler",
            model=bot_id,
            provider="scheduler",
            value=0,
            status_event=message,
        )
    except Exception:
        traceback.print_exc()


def _increment_error(error_state):
    with error_state["lock"]:
        error_state["count"] += 1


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


def _storage_worker(job_id, storage_queue, error_state):
    """
    The only SQLite writer during the translation cycle.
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
            _increment_error(error_state)
            print("[STORAGE WORKER ERROR]")
            traceback.print_exc()

        finally:
            storage_queue.task_done()


# ============================================================
# INITIAL BATCH DISTRIBUTION
# ============================================================

def _initial_batch_assignment(batches, bot_ids):
    """
    Distribute all batches approximately equally.

    Example:
        108 batches / 6 bots = 18 batches per bot.
    """

    if not bot_ids:
        raise RuntimeError("No active bot IDs.")

    assignments = {
        bot_id: []
        for bot_id in bot_ids
    }

    for index, batch in enumerate(batches):
        bot_id = bot_ids[index % len(bot_ids)]
        assignments[bot_id].append(batch)

    return assignments


# ============================================================
# CENTRAL SCHEDULER
# ============================================================

def _take_batches_from_largest_owner(
    job_id,
    assignments,
    receiver_id,
    storage_queue,
):
    """
    Transfer ceil(n / 2) FREE batches from the owner
    with the largest remaining free queue.

    This is REASSIGNMENT, not a parallel attempt.

    Must be called while holding scheduler_condition.
    """

    candidates = [
        (len(bot_batches), bot_id)
        for bot_id, bot_batches in assignments.items()
        if bot_id != receiver_id and bot_batches
    ]

    if not candidates:
        return 0

    # Deterministic tie-breaking:
    # the first bot in assignments order wins.
    _, source_id = max(
        candidates,
        key=lambda item: item[0],
    )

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

    _log_scheduler(
        f"{receiver_id.upper()}: Received "
        f"{len(transferred)} free batches from "
        f"{source_id.upper()}.",
        receiver_id,
    )

    return len(transferred)


def _take_active_batch_duplicate(
    job_id,
    receiver_id,
    scheduler,
    storage_queue,
):
    """
    Assign one ACTIVE batch as one additional parallel attempt.

    This function is called only after all free assignments
    have been exhausted.

    Each batch can receive only one duplicate.

    Must be called while holding scheduler_condition.
    """

    candidates = []

    for batch_id, info in scheduler["active_batches"].items():

        if info["duplicate_assigned_to"] is not None:
            continue

        if not info["active_attempts"]:
            continue

        candidates.append((
            info["order_index"],
            batch_id,
            info,
        ))

    if not candidates:
        return None

    # Select the earliest active batch that has not
    # already received a duplicate.
    _, batch_id, info = min(
        candidates,
        key=lambda item: item[0],
    )

    # Reserve atomically before releasing the lock.
    info["duplicate_assigned_to"] = receiver_id
    info["active_attempts"].add(receiver_id)

    scheduler["active_count"] += 1

    _queue_bot_event(
        storage_queue,
        job_id,
        batch_id,
        receiver_id,
        "BATCH_DUPLICATE_ASSIGNED",
    )

    _log_scheduler(
        f"{receiver_id.upper()}: Received batch "
        f"{batch_id} for one parallel attempt "
        f"(original owner: {info['original_owner'].upper()}).",
        receiver_id,
    )

    return info["batch"]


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

    # The bot does not wait for SQLite storage.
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
    error_state,
):
    """
    One worker per bot.

    Each bot has at most one active MT5 request.
    """

    while True:

        batch = None

        with scheduler_condition:

            while True:

                # ------------------------------------------------
                # 1. Process this bot's assigned free batches first.
                # ------------------------------------------------

                if assignments[bot_id]:

                    batch = assignments[bot_id].pop(0)
                    batch_id = make_batch_id(batch)

                    scheduler["active_batches"][batch_id] = {
                        "batch": batch,
                        "original_owner": bot_id,
                        "duplicate_assigned_to": None,
                        "active_attempts": {bot_id},
                        "order_index": scheduler["batch_order"][batch_id],
                    }

                    scheduler["active_count"] += 1
                    break

                # ------------------------------------------------
                # 2. This bot has no free batches.
                # Ask the central scheduler for work.
                # ------------------------------------------------

                _queue_bot_event(
                    storage_queue,
                    job_id,
                    "",
                    bot_id,
                    "BOT_IDLE",
                )

                # ------------------------------------------------
                # 3. First priority: reassign free batches.
                # ------------------------------------------------

                transferred_count = _take_batches_from_largest_owner(
                    job_id,
                    assignments,
                    bot_id,
                    storage_queue,
                )

                if transferred_count:
                    # Return to step 1 and process the transferred
                    # batches. Do not call them parallel attempts.
                    continue

                # ------------------------------------------------
                # 4. Only when no free batches remain:
                # try one duplicate of an active batch.
                # ------------------------------------------------

                duplicate_batch = _take_active_batch_duplicate(
                    job_id,
                    bot_id,
                    scheduler,
                    storage_queue,
                )

                if duplicate_batch is not None:
                    batch = duplicate_batch
                    break

                # ------------------------------------------------
                # 5. No eligible work, but attempts are running.
                # Wait for an attempt to finish.
                # ------------------------------------------------

                if scheduler["active_count"] > 0:

                    _log_scheduler(
                        f"{bot_id.upper()}: No work available; "
                        "waiting for active attempts.",
                        bot_id,
                    )

                    scheduler_condition.wait()
                    continue

                # ------------------------------------------------
                # 6. No free batches and no active attempts.
                # This bot is finished for this cycle.
                # ------------------------------------------------

                _log_scheduler(
                    f"{bot_id.upper()}: No work available.",
                    bot_id,
                )

                _queue_bot_event(
                    storage_queue,
                    job_id,
                    "",
                    bot_id,
                    "BOT_FINISHED",
                )

                return

        batch_id = make_batch_id(batch)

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

            _increment_error(error_state)

            print(
                f"[BATCH ERROR] bot={bot_id} "
                f"batch={batch_id}"
            )
            traceback.print_exc()

            _queue_bot_event(
                storage_queue,
                job_id,
                batch_id,
                bot_id,
                "BATCH_FAILED",
            )

        finally:

            with scheduler_condition:

                info = scheduler["active_batches"].get(batch_id)

                if info is not None:
                    info["active_attempts"].discard(bot_id)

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

    batch_order = {
        make_batch_id(batch): index
        for index, batch in enumerate(batches)
    }

    scheduler = {
        "active_count": 0,
        "active_batches": {},
        "batch_order": batch_order,
    }

    scheduler_condition = threading.Condition()
    storage_queue = queue.Queue()

    error_state = {
        "count": 0,
        "lock": threading.Lock(),
    }

    storage_thread = threading.Thread(
        target=_storage_worker,
        args=(job_id, storage_queue, error_state),
        name="translation-storage",
        daemon=False,
    )

    bot_threads = []

    storage_thread.start()

    try:

        # Log the complete initial distribution.
        for bot_id, bot_batches in assignments.items():

            _log_scheduler(
                f"{bot_id.upper()}: Initially assigned "
                f"{len(bot_batches)} free batches.",
                bot_id,
            )

            for batch in bot_batches:
                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    bot_id,
                    "BATCH_ASSIGNED",
                )

        # Start one worker thread per active bot.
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
                    error_state,
                ),
                name=f"translation-{bot_id}",
                daemon=False,
            )

            bot_threads.append(thread)
            thread.start()

        # All bot workers must finish before storage shutdown.
        for thread in bot_threads:
            thread.join()

    finally:

        # No more producers remain. Drain the storage queue.
        storage_queue.join()

        # Stop the single SQLite writer.
        storage_queue.put(None)
        storage_queue.join()
        storage_thread.join()

    return error_state["count"]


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

        if not is_job_active(job_id):
            raise RuntimeError(
                "Translation job is no longer active."
            )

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

        pending = get_pending_translation_segments(job_id)
        before_count = len(pending)

        total_errors = 0

        if pending:

            batches = partition_segments(pending)

            if not batches:
                raise RuntimeError(
                    "Pending segments produced no batches."
                )

            print(
                "[TRANSLATION CYCLE] "
                f"job={job_id} "
                f"segments={before_count} "
                f"batches={len(batches)} "
                f"bots={len(bot_ids)}"
            )

            total_errors = _run_translation_cycle(
                job_id,
                batches,
                bot_ids,
                glossary,
            )

        _log_scheduler(
            f"TRANSLATION_CYCLE: Translation cycle completed "
            f"with {total_errors} errors."
        )

        remaining = get_pending_translation_segments(job_id)
        after_count = len(remaining)

        print(
            "[TRANSLATION PROGRESS] "
            f"job={job_id} "
            f"translated={before_count - after_count} "
            f"remaining={after_count} "
            f"errors={total_errors}"
        )

        # Finalize only after all bot workers have stopped
        # and the storage queue has been completely drained.
        result = _finalize_translation_job(job_id)

        result["translation_errors"] = total_errors
        result["remaining_segments"] = after_count

        connection.send(result)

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
    Run exactly one translation cycle in a dedicated child process.
    The parent waits for the child's result.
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
