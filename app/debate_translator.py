from __future__ import annotations

import multiprocessing
import queue
import threading
import traceback
from collections import deque

from app.debate_translator_reference import (
    submit_content, process_next_job, partition_segments,
    build_batch_translation_prompt, parse_partial_json_array,
    save_translated_segment, get_pending_translation_segments,
    get_job_glossary, claim_translation_job, is_job_active,
    fail_job, record_bot_event, record_job_event,
    make_batch_id, _finalize_translation_job,
)
from app.mt5_thinker_room import (
    consult_mt5, FIXED_BOT_MODELS, start_translation_bots,
)
from app.gateway_logging import log_model_usage


# Scheduler states
INITIAL_DISTRIBUTION = "INITIAL_DISTRIBUTION"
FREE_BATCHES_AVAILABLE = "FREE_BATCHES_AVAILABLE"
ACTIVE_BATCHES_ONLY = "ACTIVE_BATCHES_ONLY"
DRAINED = "DRAINED"


def _log_scheduler(message, bot_id="scheduler"):
    try:
        log_model_usage(
            consumer="scheduler", model=bot_id,
            provider="scheduler", value=0, status_event=message,
        )
    except Exception:
        traceback.print_exc()


def _increment_error(error_state):
    with error_state["lock"]:
        error_state["count"] += 1


def _queue_bot_event(storage_queue, job_id, batch_id, bot_id, event):
    storage_queue.put({
        "type": "event", "job_id": job_id, "event": event,
        "bot_id": bot_id, "batch_id": batch_id,
    })
    storage_queue.put({
        "type": "bot_event", "job_id": job_id,
        "batch_id": batch_id, "bot_id": bot_id, "event": event,
    })


def _storage_worker(job_id, storage_queue, error_state):
    while True:
        item = storage_queue.get()
        try:
            if item is None:
                return
            kind = item["type"]
            if kind == "event":
                record_job_event(
                    item["job_id"], item["event"],
                    item["bot_id"], item["batch_id"],
                )
            elif kind == "bot_event":
                record_bot_event(
                    item["job_id"], item["batch_id"],
                    item["bot_id"], item["event"],
                )
            
            elif kind == "save":
                saved = 0
                rejected = 0
                for part_id, translated_text in item["translations"]:
                    if save_translated_segment(
                        job_id=job_id, part_id=part_id,
                        translated_text=translated_text,
                        model_key=item["model_key"],
                    ):
                        saved += 1
                    else:
                        rejected += 1
            
                # LOG EVERY SAVE RESULT to model usage logger
                batch_id = item["batch_id"]
                if saved:
                    try:
                        log_model_usage(
                            consumer=item["bot_id"],
                            model=item["model_key"],
                            provider="db_saver",
                            value=saved,
                            status_event=f"BATCH_SAVED batch={batch_id}",
                        )
                    except Exception:
                        traceback.print_exc()
                if rejected:
                    try:
                        log_model_usage(
                            consumer=item["bot_id"],
                            model=item["model_key"],
                            provider="db_saver",
                            value=0,
                            status_event=f"BATCH_NOT_SAVED batch={batch_id} not_saved={rejected}",
                        )
                    except Exception:
                        traceback.print_exc()
            
                if saved:
                    _queue_storage_events = (
                        ("bot", "BATCH_SAVED"),
                        ("job", "BATCH_SAVED"),
                    )
                    for target, event in _queue_storage_events:
                        if target == "bot":
                            record_bot_event(
                                job_id, batch_id,
                                item["bot_id"], event,
                            )
                        else:
                            record_job_event(
                                job_id, event, item["bot_id"],
                                batch_id,
                            ) 
        
        
        except Exception:
            _increment_error(error_state)
            print("[STORAGE WORKER ERROR]")
            traceback.print_exc()
        finally:
            storage_queue.task_done()



def _initial_batch_assignment(batches, bot_ids):
    if not bot_ids:
        raise RuntimeError("No active bot IDs.")

    assignments = {bot_id: [] for bot_id in bot_ids}

    total_batches = len(batches)
    bot_count = len(bot_ids)

    for index, batch in enumerate(batches):
        bot_index = index % bot_count
        assignments[bot_ids[bot_index]].append(batch)

    assigned_count = sum(len(items) for items in assignments.values())

    return assignments


class TranslationScheduler:
    """One locked state machine and FIFO service queue for all idle bots."""

    def __init__(self, job_id, batches, bot_ids, storage_queue):
        self.job_id = job_id
        self.bot_ids = list(bot_ids)
        self.storage_queue = storage_queue
        self.condition = threading.Condition()
        self.state = INITIAL_DISTRIBUTION
        self.assignments = _initial_batch_assignment(batches, self.bot_ids)
        self.waiting = deque()
        self.waiting_set = set()
        self.duplicate_delivery = {}
        self.finished = set()
        self.active_batches = {}
        
        self.batch_order = {
            make_batch_id(batch): index
            for index, batch in enumerate(batches)
        }
        

        for bot_id, owned in self.assignments.items():
            _log_scheduler(
                f"{bot_id.upper()}: Initially assigned "
                f"{len(owned)} free batches.", bot_id,
            )
            for batch in owned:
                _queue_bot_event(
                    storage_queue, job_id, make_batch_id(batch),
                    bot_id, "BATCH_ASSIGNED",
                )

        self._refresh_state_locked()

    def _has_free_batches_locked(self):
        return any(self.assignments[bot] for bot in self.bot_ids)

    
    
    def _has_active_attempts_locked(self):
        return any(
            info["active_attempts"]
            for info in self.active_batches.values()
        )

    def _refresh_state_locked(self):
        has_free = self._has_free_batches_locked()
        has_active = self._has_active_attempts_locked()

        if self.state == INITIAL_DISTRIBUTION:
            if has_free:
                self.state = FREE_BATCHES_AVAILABLE
            elif has_active:
                self.state = ACTIVE_BATCHES_ONLY
            else:
                self.state = DRAINED

        elif self.state == FREE_BATCHES_AVAILABLE:
            if not has_free:
                if has_active:
                    self.state = ACTIVE_BATCHES_ONLY
                else:
                    self.state = DRAINED

        elif self.state == ACTIVE_BATCHES_ONLY:
            if not has_active:
                self.state = DRAINED

        elif self.state == DRAINED:
            if has_free or has_active:
                raise RuntimeError(
                    "Scheduler invariant violated: "
                    "work appeared after DRAINED."
                )

        else:
            raise RuntimeError(
                f"Unknown scheduler state: {self.state}"
            )

    def start_original(self, bot_id, batch):
        batch_id = make_batch_id(batch)
        with self.condition:
            if batch_id in self.active_batches:
                raise RuntimeError(f"Batch already active: {batch_id}")
            self.active_batches[batch_id] = {
                "batch": batch,
                "original_owner": bot_id,
                "duplicate_assigned_to": None,
                "active_attempts": {bot_id},
                "order_index": self.batch_order[batch_id],
            }
            
            self.condition.notify_all()

    def finish_attempt(self, bot_id, batch):
        batch_id = make_batch_id(batch)
        with self.condition:
            info = self.active_batches.get(batch_id)
            if info is not None and bot_id in info["active_attempts"]:
                info["active_attempts"].remove(bot_id)
                
            self.condition.notify_all()

    def _largest_source_locked(self, receiver_id):
        candidates = [
            (len(self.assignments[bot]), index, bot)
            for index, bot in enumerate(self.bot_ids)
            if bot != receiver_id and self.assignments[bot]
        ]
        if not candidates:
            return None
        # Largest queue; stable tie-break by configured bot order.
        return max(candidates, key=lambda x: (x[0], -x[1]))[2]

    
    def _next_duplicate_locked(self, receiver_id):
        eligible = [
            (info["order_index"], batch_id, info)
            for batch_id, info in self.active_batches.items()
            if info["duplicate_assigned_to"] is None
            and info["active_attempts"]
            and len(info["active_attempts"]) < 2   # <-- ADD THIS LINE
        ]
        if not eligible:
            return None
        _, batch_id, info = min(eligible, key=lambda x: x[0])
        # Reserve under the same lock: no second bot can claim it.
        info["duplicate_assigned_to"] = receiver_id
        info["active_attempts"].add(receiver_id)
        
        self.duplicate_delivery[receiver_id] = info["batch"]
        _queue_bot_event(
            self.storage_queue, self.job_id, batch_id,
            receiver_id, "BATCH_DUPLICATE_ASSIGNED",
        )
        _log_scheduler(
            f"{receiver_id.upper()}: Received batch {batch_id} "
            f"as a parallel attempt (original owner: "
            f"{info['original_owner'].upper()}).",
            receiver_id,
        )
        return info["batch"]
    
    
    def _dispatch_locked(self):
        while self.waiting:
            self._refresh_state_locked()
            receiver_id = self.waiting[0]

            if self.state == DRAINED:
                while self.waiting:
                    bot_id = self.waiting.popleft()
                    self.waiting_set.discard(bot_id)
                    self.finished.add(bot_id)
            
                    _log_scheduler(
                        f"{bot_id.upper()}: No work available.",
                        bot_id,
                    )
            
                    _queue_bot_event(
                        self.storage_queue,
                        self.job_id,
                        "",
                        bot_id,
                        "BOT_FINISHED",
                    )
            
                self.condition.notify_all()
                return

            if self.state == FREE_BATCHES_AVAILABLE:
                source_id = self._largest_source_locked(receiver_id)
                if source_id is not None:
                    source = self.assignments[source_id]
                    take_count = (len(source) + 1) // 2
                    moved = source[:take_count]
                    del source[:take_count]
                    self.assignments[receiver_id].extend(moved)
                    self.waiting.popleft()
                    self.waiting_set.remove(receiver_id)
                    _log_scheduler(
                        f"{receiver_id.upper()}: Received {len(moved)} "
                        f"free batches from {source_id.upper()}.",
                        receiver_id,
                    )
                    self.condition.notify_all()
                    continue
                self.state = ACTIVE_BATCHES_ONLY
                continue

            
            if self.state == ACTIVE_BATCHES_ONLY:
                duplicate = self._next_duplicate_locked(receiver_id)
                if duplicate is not None:
                    self.waiting.popleft()
                    self.waiting_set.remove(receiver_id)
                    self.condition.notify_all()
                    continue
                # No eligible active batch. Wait for running attempts,
                # or finish all idle bots when the cycle has drained.
                if not self._has_active_attempts_locked()
                ##if self.active_count == 0:
                    while self.waiting:
                        bot_id = self.waiting.popleft()
                        self.waiting_set.discard(bot_id)
                        self.finished.add(bot_id)
                        _log_scheduler(
                            f"{bot_id.upper()}: No work available.",
                            bot_id,
                        )
                        _queue_bot_event(
                            self.storage_queue, self.job_id,
                            "", bot_id, "BOT_FINISHED",
                        )
                    self.condition.notify_all()
                return

    def request_work(self, bot_id):
        with self.condition:
            if bot_id not in self.waiting_set and bot_id not in self.finished:
                self.waiting.append(bot_id)
                self.waiting_set.add(bot_id)
                _queue_bot_event(
                    self.storage_queue, self.job_id,
                    "", bot_id, "BOT_IDLE",
                )

            while True:
                self._dispatch_locked()

                if bot_id in self.duplicate_delivery:
                    return self.duplicate_delivery.pop(bot_id)

                if self.assignments[bot_id]:
                    return None  # caller returns to its own free queue

                if bot_id in self.finished:
                    return False

                self.condition.wait()


def _translate_one_batch(job_id, batch, bot_id, glossary, storage_queue):
    batch_id = make_batch_id(batch)
    _queue_bot_event(
        storage_queue, job_id, batch_id, bot_id, "BATCH_RECEIVED"
    )
    prompt = build_batch_translation_prompt(batch, glossary=glossary)
    _queue_bot_event(
        storage_queue, job_id, batch_id, bot_id, "MT5_REQUEST_STARTED"
    )
    response = consult_mt5(
        inquiry={
            "question": prompt,
            "expected_part_ids": [item["part_id"] for item in batch],
        },
        consumer_id=bot_id,
    )
    _queue_bot_event(
        storage_queue, job_id, batch_id, bot_id, "MT5_RESPONSE_RECEIVED"
    )
    if not isinstance(response, dict) or not response.get("success"):
        raise RuntimeError(f"{bot_id}: unsuccessful MT5 response.")

    translated_items = parse_partial_json_array(response.get("answer", ""))
    expected_ids = {int(item["part_id"]) for item in batch}
    seen_ids = set()
    translations = []
    for item in translated_items:
        if not isinstance(item, dict) or "id" not in item or "translation" not in item:
            continue
        try:
            part_id = int(item["id"])
        except (TypeError, ValueError):
            continue
        translated_text = item["translation"]
        if (part_id in expected_ids and part_id not in seen_ids
                and isinstance(translated_text, str) and translated_text.strip()):
            seen_ids.add(part_id)
            translations.append((part_id, translated_text))

    if translations:
        storage_queue.put({
            "type": "save", "batch_id": batch_id,
            "bot_id": bot_id,
            "model_key": response.get("model_key", "unknown"),
            "translations": translations,
        })


def _bot_worker(job_id, bot_id, scheduler, glossary, storage_queue, error_state):
    while True:
        batch = None
        is_duplicate = False

        with scheduler.condition:
            if scheduler.assignments[bot_id]:
                batch = scheduler.assignments[bot_id].pop(0)
                scheduler.start_original(bot_id, batch)
            else:
                pass

        if batch is None:
            assigned = scheduler.request_work(bot_id)
            if assigned is False:
                return
            if assigned is None:
                # Free batches were transferred into this bot's queue.
                continue
            batch = assigned
            is_duplicate = True

        try:
            if not is_job_active(job_id):
                return
            _translate_one_batch(
                job_id, batch, bot_id, glossary, storage_queue
            )
        except Exception:
            _increment_error(error_state)
            print(
                f"[BATCH ERROR] bot={bot_id} "
                f"batch={make_batch_id(batch)}"
            )
            traceback.print_exc()
            _queue_bot_event(
                storage_queue, job_id, make_batch_id(batch),
                bot_id, "BATCH_FAILED",
            )
        finally:
            scheduler.finish_attempt(bot_id, batch)


def _run_translation_cycle(job_id, batches, bot_ids, glossary):
    storage_queue = queue.Queue()
    error_state = {"count": 0, "lock": threading.Lock()}
    storage_thread = threading.Thread(
        target=_storage_worker,
        args=(job_id, storage_queue, error_state),
        name="translation-storage", daemon=False,
    )
    scheduler = TranslationScheduler(
        job_id, batches, bot_ids, storage_queue
    )
    storage_thread.start()
    workers = [
        threading.Thread(
            target=_bot_worker,
            args=(job_id, bot_id, scheduler, glossary,
                  storage_queue, error_state),
            name=f"translation-{bot_id}", daemon=False,
        )
        for bot_id in bot_ids
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
    finally:
        storage_queue.join()
        storage_queue.put(None)
        storage_queue.join()
        storage_thread.join()
    return error_state["count"]


def _translation_child_entry(job_id, connection):
    try:
        if not claim_translation_job(job_id):
            connection.send({"job_id": job_id, "status": "NOT_CLAIMED"})
            return
        if not is_job_active(job_id):
            raise RuntimeError("Translation job is no longer active.")

        started_bots = start_translation_bots()
        if started_bots <= 0:
            raise RuntimeError("No translation bots are available.")
        bot_ids = list(FIXED_BOT_MODELS)[:started_bots]
        if not bot_ids:
            raise RuntimeError("No active bot IDs are configured.")

        glossary = get_job_glossary(job_id)
        pending = get_pending_translation_segments(job_id)
        before_count = len(pending)
        total_errors = 0

        if pending:
            batches = partition_segments(pending)
            if not batches:
                raise RuntimeError("Pending segments produced no batches.")
            print(
                "[TRANSLATION CYCLE] "
                f"job={job_id} segments={before_count} "
                f"batches={len(batches)} bots={len(bot_ids)}"
            )
            total_errors = _run_translation_cycle(
                job_id, batches, bot_ids, glossary
            )

        remaining = get_pending_translation_segments(job_id)
        after_count = len(remaining)
        print(
            "[TRANSLATION PROGRESS] "
            f"job={job_id} translated={before_count-after_count} "
            f"remaining={after_count} errors={total_errors}"
        )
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
                "job_id": job_id, "status": "FAILED",
                "error": str(exc), "resume_available": True,
            })
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        connection.close()


def resume_translation_job(job_id: str) -> dict:
    context = multiprocessing.get_context("spawn")
    parent_connection, child_connection = context.Pipe(duplex=False)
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
            "job_id": job_id, "status": "FAILED",
            "error": "Translation child exited without returning a result.",
            "resume_available": True,
        }
    finally:
        parent_connection.close()
        process.join()
    if process.exitcode not in (0, None) and result.get("status") != "COMPLETED":
        result["child_exitcode"] = process.exitcode
    return result
