from __future__ import annotations
import os
import multiprocessing
import json
import re
import queue
import threading
import traceback
import time
from collections import deque

from app.gateway_logging import (
    log_model_usage,
    log_gateway_event,
)

from app.model_fisher import (
    _get_model_connection,
    _send_request,
)

from app.model_rotation import (
    get_fisher_pool_size,
    select_next_model,
    record_request_result,
    add_model_to_fisher_pool,
    transfer_fisher_model_to_bot,
    _ROTATION_LOCK,
    _load_catalog,
    _load_state,
    _save_catalog,
    _save_state,
    _find_model,
    _initialize_model_fields,
)

from app.debate_translator_reference import (
    submit_content, process_next_job, partition_segments,
    build_batch_translation_prompt,
    save_translated_segment, get_pending_translation_segments,
    get_job_glossary, claim_translation_job, is_job_active,
    fail_job, record_bot_event, record_job_event,
    make_batch_id, _finalize_translation_job,
)

from app.mt5_thinker_room import (
    consult_mt5, FIXED_BOT_MODELS, start_translation_bots,
)


# Scheduler states
INITIAL_DISTRIBUTION = "INITIAL_DISTRIBUTION"
FREE_BATCHES_AVAILABLE = "FREE_BATCHES_AVAILABLE"
ACTIVE_BATCHES_ONLY = "ACTIVE_BATCHES_ONLY"
DRAINED = "DRAINED"



def _initial_bot_models(bot_ids, job_id):
    current_models = {
        bot_id: FIXED_BOT_MODELS[bot_id]
        for bot_id in bot_ids
        if bot_id in FIXED_BOT_MODELS
    }

    with _ROTATION_LOCK:
        catalog = _load_catalog()
        state = _load_state()

        current_state_models = state.setdefault(
            "current_model_by_consumer", {}
        )

        retirement = state.get("fisher_excluded_models", {})
        if retirement.get("job_id") != str(job_id):
            retirement = {
                "job_id": str(job_id),
                "models": {},
            }

        excluded = retirement.setdefault("models", {})

        for bot_id, model_key in current_models.items():
            model = _find_model(catalog, model_key)

            if model is None:
                raise RuntimeError(
                    f"Initial model not found: {model_key}"
                )

            _initialize_model_fields(model)

            if model_key not in excluded:
                excluded[model_key] = (
                    "confirmed"
                    if model.get("test_status") in {
                        "confirmed",
                        "confirmed_in_progress",
                    }
                    else model.get("test_status", "untested")
                )

            current_state_models[bot_id] = model_key

            if model.get("test_status") not in {
                "confirmed",
                "confirmed_in_progress",
            }:
                model["test_status"] = "in_progress"

        state["fisher_excluded_models"] = retirement

        _save_catalog(catalog)
        _save_state(state)

    return current_models


def _retire_model_for_job(bot_id, current_models, job_id):
    with _ROTATION_LOCK:
        catalog = _load_catalog()
        state = _load_state()

        retirement = state.get("fisher_excluded_models", {})

        if retirement.get("job_id") != str(job_id):
            retirement = {
                "job_id": str(job_id),
                "models": {},
            }

        excluded = retirement.setdefault("models", {})

        current_state_models = state.setdefault(
            "current_model_by_consumer", {}
        )

        model_key = (
            current_state_models.get(bot_id)
            or current_models.get(bot_id)
        )

        if not model_key:
            return None

        model = _find_model(catalog, model_key)

        if model is not None:
            _initialize_model_fields(model)

            status = model.get("test_status")

            if model_key not in excluded:
                excluded[model_key] = (
                    "confirmed"
                    if status in {
                        "confirmed",
                        "confirmed_in_progress",
                    }
                    else status or "untested"
                )

            model["test_status"] = "job_retired"

        retirement["models"] = excluded
        state["fisher_excluded_models"] = retirement

        current_state_models[bot_id] = None
        current_models[bot_id] = None

        _save_catalog(catalog)
        _save_state(state)

        return model_key

##
def _restore_job_retired_models(job_id):
    with _ROTATION_LOCK:
        catalog = _load_catalog()
        state = _load_state()

        retirement = state.get("fisher_excluded_models", {})

        if retirement.get("job_id") != str(job_id):
            return

        excluded = retirement.get("models", {})
        current_models = state.setdefault(
            "current_model_by_consumer", {}
        )

        for model_key, original_status in excluded.items():
            model = _find_model(catalog, model_key)

            if model is None:
                continue

            _initialize_model_fields(model)

            if model.get("test_status") == "job_retired":
                model["test_status"] = (
                    "confirmed"
                    if original_status == "confirmed_in_progress"
                    else original_status
                )

            for consumer_id, assigned_key in list(
                current_models.items()
            ):
                if assigned_key == model_key:
                    current_models[consumer_id] = None

        state["fisher_excluded_models"] = {
            "job_id": None,
            "models": {},
        }

        _save_catalog(catalog)
        _save_state(state)


def _log_scheduler(
    event,
    bot_id,
    source="scheduler",
    model="-",
):
    try:
        log_gateway_event(
            event=event,
            consumer=bot_id,
            source=source,
            model=model,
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
        stage = "DEQUEUE"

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

                batch_id = item["batch_id"]
                batch_label = item.get("batch_label", batch_id)
                translations = item["translations"]

                _log_scheduler(
                    event="ST-DEQUEUE",
                    bot_id="storage",
                    source=batch_label,
                    model=f"q={storage_queue.qsize()}",
                )

                _log_scheduler(
                    event="ST-START",
                    bot_id="storage",
                    source=batch_label,
                    model=(
                        f"q={storage_queue.qsize()} "
                        f"segments={len(translations)}"
                    ),
                )

                stage = "SAVE"
                save_started = time.monotonic()

                for part_id, translated_text in translations:
                    if save_translated_segment(
                        job_id=job_id,
                        part_id=part_id,
                        translated_text=translated_text,
                        model_key=item["model_key"],
                    ):
                        saved += 1
                    else:
                        rejected += 1

                duration_ms = int(
                    (time.monotonic() - save_started) * 1000
                )

                _log_scheduler(
                    event="ST-SAVED",
                    bot_id=item["bot_id"],
                    source=batch_label,
                    model=(
                        f"q={storage_queue.qsize()} "
                        f"saved={saved} "
                        f"rejected={rejected} "
                        f"ms={duration_ms}"
                    ),
                )

                if saved:
                    try:
                        log_model_usage(
                            consumer=item["bot_id"],
                            model=item["model_key"],
                            provider="db_saver",
                            value=saved,
                            status_event=(
                                f"BATCH_SAVED batch={batch_label}"
                            ),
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
                            status_event=(
                                f"BATCH_NOT_SAVED batch={batch_label} "
                                f"not_saved={rejected}"
                            ),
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
                                job_id, event,
                                item["bot_id"], batch_id,
                            )

                stage = "COMPLETED"

        except Exception as exc:
            _increment_error(error_state)

            _log_scheduler(
                event="ST-ERROR",
                bot_id="storage",
                source=(
                    item.get("batch_label", item.get("batch_id", "-"))
                    if isinstance(item, dict)
                    else "-"
                ),
                model=(
                    f"stage={stage} "
                    f"type={type(exc).__name__} "
                    f"error={str(exc)[:300]}"
                ),
            )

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

def _format_transferred_batch_ranges(moved, batch_labels):
    numbers = sorted(
        int(
            batch_labels[make_batch_id(batch)].split("-")[-1]
        )
        for batch in moved
    )

    if not numbers:
        return "-"

    ranges = []
    start = previous = numbers[0]

    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
        else:
            ranges.append((start, previous))
            start = previous = number

    ranges.append((start, previous))

    return ", ".join(
        f"B-{start}->B-{end}"
        for start, end in ranges
    )
class TranslationScheduler:
    """One locked state machine and FIFO service queue for all idle bots."""

    def __init__(self, job_id, batches, bot_ids, storage_queue):
        self.job_id = job_id
        self.bot_ids = list(bot_ids)
        self.storage_queue = storage_queue
        self.condition = threading.Condition()
        self.state = INITIAL_DISTRIBUTION
        self.assignments = _initial_batch_assignment(
            batches, self.bot_ids
        )
        self.waiting = deque()
        self.waiting_set = set()
        self.duplicate_delivery = {}
        self.finished = set()
        self.disabled_bots = set()
        self.active_batches = {}

        self.batch_order = {
            make_batch_id(batch): index
            for index, batch in enumerate(batches)
        }

        self.batch_labels = {
            make_batch_id(batch): f"BATCH-{index + 1:03d}"
            for index, batch in enumerate(batches)
        }

        for consumer_id, owned in self.assignments.items():
            _log_scheduler(
                event=f"INIT-{len(owned)}",
                bot_id=consumer_id,
                model=FIXED_BOT_MODELS.get(
                    consumer_id, "Fisher"
                ),
            )

            for batch in owned:
                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    consumer_id,
                    "BATCH_ASSIGNED",
                )

        self._refresh_state_locked()




    def batch_label(self, batch):
        return self.batch_labels[make_batch_id(batch)]
    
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
                self.state = (
                    FREE_BATCHES_AVAILABLE if has_free else DRAINED
                )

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
            if bot_id in self.disabled_bots:
                raise RuntimeError(
                    f"{bot_id}: cannot start a batch because the bot is disabled."
                )
    
            if batch_id in self.active_batches:
                raise RuntimeError(
                    f"Batch already active: {batch_id}"
                )
    
            self.active_batches[batch_id] = {
                "completed": False,
                "batch": batch,
                "original_owner": bot_id,
                "duplicate_assigned_to": None,
                "active_attempts": {bot_id},
                "order_index": self.batch_order[batch_id],
            }
    
            self.condition.notify_all()
    
        
    

    def finish_attempt(self, bot_id, batch, successful=False):
        batch_id = make_batch_id(batch)
        accepted = False
    
        with self.condition:
            info = self.active_batches.get(batch_id)
    
            if info is not None and bot_id in info["active_attempts"]:
                if successful and not info["completed"]:
                    info["completed"] = True
                    accepted = True
    
                info["active_attempts"].discard(bot_id)
    
                if not info["active_attempts"]:
                    del self.active_batches[batch_id]
    
            self._refresh_state_locked()
            self.condition.notify_all()
    
        return accepted
##

    
    def disable_and_release(self, bot_id, batch):
        batch_id = make_batch_id(batch)
        released = False
        completed = False
        remains_active = False
    
        with self.condition:
            self.disabled_bots.add(bot_id)
    
            info = self.active_batches.get(batch_id)
    
            if info is not None:
                info["active_attempts"].discard(bot_id)
    
                if not info["active_attempts"]:
                    completed = info["completed"]
                    del self.active_batches[batch_id]
    
                    if not completed:
                        self.assignments[bot_id].insert(0, batch)
                        released = True
                else:
                    remains_active = True
    
            else:
                self.assignments[bot_id].insert(0, batch)
                released = True
    
            if bot_id in self.waiting_set:
                self.waiting_set.remove(bot_id)
                self.waiting.remove(bot_id)
    
            self.finished.add(bot_id)
    
            self._refresh_state_locked()
            self.condition.notify_all()
    
        _queue_bot_event(
            self.storage_queue,
            self.job_id,
            batch_id,
            bot_id,
            "BOT_DISABLED",
        )
    
        if released:
            _queue_bot_event(
                self.storage_queue,
                self.job_id,
                batch_id,
                bot_id,
                "BATCH_RELEASED",
            )
    
        _log_scheduler(
            event="DISABLED",
            bot_id=bot_id,
            source=self.batch_labels[batch_id],
        )
   
    
    def enable_bot(self, bot_id):
        with self.condition:
            if bot_id not in self.disabled_bots:
                return False
    
            self.disabled_bots.discard(bot_id)
            self.finished.discard(bot_id)
    
            self._refresh_state_locked()
            self.condition.notify_all()
    
        _queue_bot_event(
            self.storage_queue,
            self.job_id,
            "",
            bot_id,
            "BOT_ENABLED",
        )
    
        _log_scheduler(
            event="ENABLED",
            bot_id=bot_id,
        )
    
        return True

    
    
    
    
    ##
    
    def _largest_source_locked(self, receiver_id):
        candidates = [
            (len(self.assignments[bot]), index, bot)
            for index, bot in enumerate(self.bot_ids)
            if (
                bot != receiver_id
                and self.assignments[bot]
            )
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
            and len(info["active_attempts"]) < 2
        ]
    
        if not eligible:
            return None
    
        _, batch_id, info = min(eligible, key=lambda x: x[0])
    
        info["duplicate_assigned_to"] = receiver_id
        info["active_attempts"].add(receiver_id)
    
        self.duplicate_delivery[receiver_id] = info["batch"]
    
        _queue_bot_event(
            self.storage_queue,
            self.job_id,
            batch_id,
            receiver_id,
            "BATCH_DUPLICATE_ASSIGNED",
        )
    
        batch_label = self.batch_labels[batch_id]
    
        _log_scheduler(
            event="SHARE",
            bot_id=receiver_id,
            source=batch_label,
            model=f"Orig-{info['original_owner']}",
        )
    
        return info["batch"]
    
    ##
    def _dispatch_locked(self):
        while self.waiting:
            self._refresh_state_locked()
            receiver_id = self.waiting[0]
    
            # Remove bots that must not receive more work.
            if (
                receiver_id in self.disabled_bots
                or receiver_id in self.finished
            ):
                self.waiting.popleft()
                self.waiting_set.discard(receiver_id)
                self.condition.notify_all()
                continue
    
            if self.state == DRAINED:
                while self.waiting:
                    bot_id = self.waiting.popleft()
                    self.waiting_set.discard(bot_id)
    
                    if bot_id in self.disabled_bots:
                        continue
    
                    self.finished.add(bot_id)
    
                    _log_scheduler(
                        event="FINISHED",
                        bot_id=bot_id,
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
                    self.waiting_set.discard(receiver_id)
    
                    
                    transfer_ranges = _format_transferred_batch_ranges(
                        moved,
                        self.batch_labels,
                    )
                    
                    log_gateway_event(
                        event="TRANSFER",
                        consumer=receiver_id,
                        source=f"FROM-{source_id}:{len(moved)}",
                        model=transfer_ranges,
                    )
    
                    self.condition.notify_all()
                    continue
    
                self.state = ACTIVE_BATCHES_ONLY
                continue
    
            if self.state == ACTIVE_BATCHES_ONLY:
                duplicate = self._next_duplicate_locked(receiver_id)
    
                if duplicate is not None:
                    self.waiting.popleft()
                    self.waiting_set.discard(receiver_id)
                    self.condition.notify_all()
                    continue
    
                # No eligible active batch.
                if not self._has_active_attempts_locked():
                    while self.waiting:
                        bot_id = self.waiting.popleft()
                        self.waiting_set.discard(bot_id)
    
                        if bot_id in self.disabled_bots:
                            continue
    
                        self.finished.add(bot_id)
    
                        _log_scheduler(
                            event="FINISHED",
                            bot_id=bot_id,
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

    


    
    def request_work(self, bot_id, wait_timeout=None):
        with self.condition:
            if bot_id in self.disabled_bots:
                return False

            if bot_id not in self.waiting_set and bot_id not in self.finished:
                self.waiting.append(bot_id)
                self.waiting_set.add(bot_id)
                _queue_bot_event(
                    self.storage_queue, self.job_id,
                    "", bot_id, "BOT_IDLE",
                )

            while True:
                if bot_id in self.disabled_bots:
                    return False

                self._dispatch_locked()

                if bot_id in self.duplicate_delivery:
                    return self.duplicate_delivery.pop(bot_id)

                if self.assignments[bot_id]:
                    return None

                if bot_id in self.finished:
                    return False

                notified = self.condition.wait(
                    timeout=wait_timeout
                )

                if wait_timeout is not None and not notified:
                    if bot_id in self.waiting_set:
                        self.waiting_set.discard(bot_id)
                        try:
                            self.waiting.remove(bot_id)
                        except ValueError:
                            pass
                    return None





def _translate_one_batch(
    job_id, batch, bot_id, glossary, storage_queue,
    batch_label, current_models, response_override=None,
):
    batch_id = make_batch_id(batch)

    _queue_bot_event(
        storage_queue, job_id, batch_id, bot_id, "BATCH_RECEIVED"
    )

    prompt = build_batch_translation_prompt(
        batch,
        glossary=glossary,
    )

    expected_ids = [int(item["part_id"]) for item in batch]
    expected_id_set = set(expected_ids)

    valid_statuses = {
        "TRANSLATED_OK",
        "INSUFFICIENT_CREDIT",
        "LIMIT_EXCEEDED",
        "I_NEED_TO_RETRY",
        "ERROR",
        "I_AM_NOT_A_TRANSLATOR",
    }

    for attempt in range(1, 3):
        _queue_bot_event(
            storage_queue,
            job_id,
            batch_id,
            bot_id,
            "MT5_REQUEST_STARTED",
        )

        if response_override is None:
            response = consult_mt5(
                inquiry={
                    "question": prompt,
                    "expected_part_ids": expected_ids,
                },
                consumer_id=bot_id,
                model_key=current_models[bot_id],
            )
        elif callable(response_override):
            response = response_override()
        else:
            response = response_override

        _queue_bot_event(
            storage_queue,
            job_id,
            batch_id,
            bot_id,
            "MT5_RESPONSE_RECEIVED",
        )

        if not isinstance(response, dict) or not response.get("success"):
            raise RuntimeError(
                f"{bot_id}: unsuccessful MT5 response."
            )

        answer = response.get("answer")

        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError(
                f"{bot_id}: empty or invalid MT5 answer."
            )

        status_matches = list(re.finditer(
            r"(?m)^TRANSLATION_STATUS:\s*([A-Z_]+)\s*$",
            answer,
        ))

        if not status_matches:
            raise RuntimeError(
                f"{bot_id}: missing TRANSLATION_STATUS."
            )

        status = status_matches[-1].group(1)

        log_model_usage(
            consumer=bot_id,
            model=response.get(
                "model_key",
                current_models.get(bot_id, "unknown"),
            ),
            provider="translator",
            value=0,
            status_event=(
                f"MODEL_STATUS batch={batch_label} "
                f"attempt={attempt} "
                f"status={status}"
            ),
        )

        if status not in valid_statuses:
            raise RuntimeError(
                f"{bot_id}: invalid translation status: {status}"
            )

        if status == "I_NEED_TO_RETRY":
            if attempt == 1:
                _queue_bot_event(
                    storage_queue,
                    job_id,
                    batch_id,
                    bot_id,
                    "TRANSLATION_RETRY",
                )
                continue

            raise RuntimeError(
                f"{bot_id}: retry requested again on second attempt."
            )

        if status != "TRANSLATED_OK":
            raise RuntimeError(
                f"{bot_id}: translation failed with status {status}."
            )

        json_text = re.sub(
            r"(?m)^[ \t]*TRANSLATION_STATUS:\s*[A-Z_]+[ \t]*$",
            "",
            answer,
        ).strip()

        try:
            translated_items = json.loads(json_text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError(
                f"{bot_id}: malformed translation JSON."
            ) from exc

        if not isinstance(translated_items, list):
            raise RuntimeError(
                f"{bot_id}: translation result is not a JSON array."
            )

        seen_ids = set()
        translations = []

        for item in translated_items:
            if not isinstance(item, dict):
                raise RuntimeError(
                    f"{bot_id}: invalid translation item."
                )

            part_id = item.get("id")
            translated_text = item.get("translation")

            if (
                not isinstance(part_id, int)
                or isinstance(part_id, bool)
            ):
                raise RuntimeError(
                    f"{bot_id}: invalid part ID in translation."
                )

            if part_id not in expected_id_set:
                raise RuntimeError(
                    f"{bot_id}: unexpected part ID {part_id}."
                )

            if part_id in seen_ids:
                raise RuntimeError(
                    f"{bot_id}: duplicate part ID {part_id}."
                )

            if (
                not isinstance(translated_text, str)
                or not translated_text.strip()
            ):
                raise RuntimeError(
                    f"{bot_id}: empty translation for part {part_id}."
                )

            seen_ids.add(part_id)
            translations.append((part_id, translated_text))

        if seen_ids != expected_id_set:
            missing_ids = expected_id_set - seen_ids
            raise RuntimeError(
                f"{bot_id}: incomplete batch; "
                f"missing IDs={sorted(missing_ids)}."
            )

        return {
            "type": "save",
            "batch_id": batch_id,
            "batch_label": batch_label,
            "bot_id": bot_id,
            "model_key": response.get("model_key", "unknown"),
            "translations": translations,
        }

    raise RuntimeError(
        f"{bot_id}: translation attempts exhausted."
    )


def _wait_and_assign_fisher_model(
    bot_id,
    current_models,
    job_id,
):
    while is_job_active(job_id):
        with _ROTATION_LOCK:
            _retire_model_for_job(
                bot_id,
                current_models,
                job_id,
            )

            model = transfer_fisher_model_to_bot(bot_id)

            if model is not None:
                model_key = str(model.get("key", ""))

                if not model_key:
                    raise RuntimeError(
                        "Transferred Fisher model has no key."
                    )

                current_models[bot_id] = model_key

                try:
                    log_gateway_event(
                        event="ASSIGNED",
                        consumer=bot_id,
                        source="fisher",
                        model=model_key,
                    )
                except Exception:
                    traceback.print_exc()

                return model_key

        time.sleep(1)

    return None



def _bot_worker(
    job_id, bot_id, scheduler, glossary,
    storage_queue, error_state, current_models,
):
    while True:
        batch = None

        with scheduler.condition:
            if bot_id in scheduler.disabled_bots:
                return

            if scheduler.assignments[bot_id]:
                batch = scheduler.assignments[bot_id].pop(0)
                scheduler.start_original(bot_id, batch)

        if batch is None:
            assigned = scheduler.request_work(bot_id)

            if assigned is False:
                return

            if assigned is None:
                continue

            batch = assigned

        accepted = False

        try:
            if not is_job_active(job_id):
                scheduler.finish_attempt(bot_id, batch)
                return

            save_item = _translate_one_batch(
                job_id,
                batch,
                bot_id,
                glossary,
                storage_queue,
                scheduler.batch_label(batch),
                current_models,
            )

            if (
                not isinstance(save_item, dict)
                or save_item.get("type") != "save"
                or save_item.get("batch_id") != make_batch_id(batch)
                or save_item.get("bot_id") != bot_id
            ):
                raise RuntimeError(
                    f"{bot_id}: invalid result returned for batch."
                )

            accepted = scheduler.finish_attempt(
                bot_id,
                batch,
                successful=True,
            )

                
            if accepted:
                storage_queue.put(save_item)

                _log_scheduler(
                    event="ST-ENQUEUE",
                    bot_id=bot_id,
                    source=save_item["batch_label"],
                    model=(
                        f"q={storage_queue.qsize()} "
                        f"segments={len(save_item['translations'])}"
                    ),
                )

                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    bot_id,
                    "BATCH_TRANSLATION_ACCEPTED",
                )

            else:
                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    bot_id,
                    "BATCH_DUPLICATE_RESULT_IGNORED",
                )

        except Exception:
            _increment_error(error_state)

            print(
                f"[BATCH ERROR] bot={bot_id} "
                f"batch={scheduler.batch_label(batch)} "
                f"accepted={accepted}"
            )
            traceback.print_exc()

            # Batch پذیرفته‌شده نباید دوباره آزاد یا ترجمه شود.
            if accepted:
                continue

            _queue_bot_event(
                storage_queue,
                job_id,
                make_batch_id(batch),
                bot_id,
                "BATCH_FAILED",
            )

            scheduler.disable_and_release(bot_id, batch)

            new_model_key = _wait_and_assign_fisher_model(
                bot_id,
                current_models,
                job_id,
            )

            if new_model_key is None:
                return

            if not scheduler.enable_bot(bot_id):
                return

            _queue_bot_event(
                storage_queue,
                job_id,
                make_batch_id(batch),
                bot_id,
                "BOT_MODEL_REPLACED",
            )

            continue
    
##
def _fisher_worker(
    job_id,
    scheduler,
    glossary,
    storage_queue,
    error_state,
):
    consumer_id = "fisher"
    speed_test_prompt = (
        "Hi! Could you help me translate something?"
    )

    while is_job_active(job_id):

        # Do not take another batch while the pool is full.
        if get_fisher_pool_size() >= 3:
            with scheduler.condition:
                if scheduler.state == DRAINED:
                    return

            time.sleep(1)
            continue

        # Acquire one batch.
        with scheduler.condition:
            if scheduler.assignments[consumer_id]:
                batch = scheduler.assignments[consumer_id].pop(0)
                scheduler.start_original(consumer_id, batch)
            else:
                batch = None

        if batch is None:
            assigned = scheduler.request_work(
                consumer_id,
                wait_timeout=1,
            )

            if assigned is False:
                return

            if assigned is None:
                continue

            batch = assigned

        batch_completed = False

        # Keep ownership of this batch until translation succeeds.
        while is_job_active(job_id) and not batch_completed:

            model = select_next_model(consumer_id)

            # No model is currently available.
            # Keep the batch and retry later.
            if model is None:
                time.sleep(1)
                continue

            model_key = str(model["key"])
            prompt_chars = 0
            last_answer = ""
            result_recorded = False

            try:
                _, model_id, base_url, api_key = (
                    _get_model_connection(model)
                )

                # Speed test.
                started_at = time.monotonic()

                _send_request(
                    model_id,
                    base_url,
                    api_key,
                    speed_test_prompt,
                    timeout_seconds=180.0,
                )

                elapsed = time.monotonic() - started_at

                if elapsed >= 20:
                    raise RuntimeError(
                        f"Fisher speed test too slow: "
                        f"{elapsed:.1f}s"
                    )

                # Prepare the actual batch translation.
                prompt = build_batch_translation_prompt(
                    batch,
                    glossary=glossary,
                )

                prompt_chars = len(prompt)

                def request_translation():
                    nonlocal last_answer

                    answer = _send_request(
                        model_id,
                        base_url,
                        api_key,
                        prompt,
                        timeout_seconds=180.0,
                    )

                    last_answer = answer

                    return {
                        "success": True,
                        "answer": answer,
                        "model_key": model_key,
                    }

                save_item = _translate_one_batch(
                    job_id,
                    batch,
                    consumer_id,
                    glossary,
                    storage_queue,
                    scheduler.batch_label(batch),
                    {consumer_id: model_key},
                    response_override=request_translation,
                )

                # Record successful model usage.
                record_request_result(
                    model_key=model_key,
                    input_chars=prompt_chars,
                    output_chars=len(last_answer),
                    success=True,
                    consumer_id=consumer_id,
                )

                result_recorded = True

                # Accept the batch exactly once.
                accepted = scheduler.finish_attempt(
                    consumer_id,
                    batch,
                    successful=True,
                )

                if not accepted:
                    _queue_bot_event(
                        storage_queue,
                        job_id,
                        make_batch_id(batch),
                        consumer_id,
                        "BATCH_DUPLICATE_RESULT_IGNORED",
                    )
                    batch_completed = True
                    break

                # From this point onward, the batch must never
                # be released or translated again.
                batch_completed = True
                storage_queue.put(save_item)
                _log_scheduler(
                    event="ST-ENQUEUE",
                    bot_id=consumer_id,
                    source=save_item["batch_label"],
                    model=(
                        f"q={storage_queue.qsize()} "
                        f"segments={len(save_item['translations'])}"
                    ),
                )

                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    consumer_id,
                    "BATCH_TRANSLATION_ACCEPTED",
                )


                # Publish the successful model into Fisher Pool.
                # If the pool is full, wait without reprocessing
                # the completed batch.
                while is_job_active(job_id):

                    with _ROTATION_LOCK:
                        state = _load_state()

                        retirement = state.get(
                            "fisher_excluded_models",
                            {},
                        )

                        excluded = (
                            retirement.get("models", {})
                            if retirement.get("job_id") == str(job_id)
                            else {}
                        )

                        if model_key in excluded:
                            catalog = _load_catalog()
                            state = _load_state()

                            model_record = _find_model(
                                catalog,
                                model_key,
                            )

                            if model_record is not None:
                                _initialize_model_fields(
                                    model_record
                                )
                                model_record["test_status"] = (
                                    "job_retired"
                                )

                            current_by_consumer = state.setdefault(
                                "current_model_by_consumer",
                                {},
                            )

                            if (
                                current_by_consumer.get(consumer_id)
                                == model_key
                            ):
                                current_by_consumer[consumer_id] = None

                            _save_catalog(catalog)
                            _save_state(state)

                            break

                        added = add_model_to_fisher_pool(
                            model_key,
                            consumer_id=consumer_id,
                        )

                        if added:
                            break

                        # A failed add is only considered temporary
                        # when the pool is actually full.
                        state = _load_state()
                        pool = state.get("fisher_pool", [])
                        current_owner = state.get(
                            "current_model_by_consumer",
                            {},
                        ).get(consumer_id)

                        if model_key in pool:
                            break

                        if current_owner != model_key:
                            raise RuntimeError(
                                "Fisher model ownership changed "
                                f"unexpectedly: {model_key}"
                            )

                        if len(pool) < 3:
                            raise RuntimeError(
                                "Could not add Fisher model to pool "
                                "although pool has free capacity: "
                                f"{model_key}"
                            )

                    time.sleep(1)

                break

            except Exception as exc:

                _increment_error(error_state)

                print(
                    "[FISHER MODEL ERROR] "
                    f"model={model_key} "
                    f"batch={scheduler.batch_label(batch)}"
                )
                traceback.print_exc()

                # If the batch has already been accepted,
                # never release or retry its translation.
                if batch_completed:
                    break

                # Record this model failure and move to another
                # model while keeping the same batch.
                if model_key and not result_recorded:
                    try:
                        record_request_result(
                            model_key=model_key,
                            input_chars=prompt_chars,
                            success=False,
                            ends_model_test=True,
                            error_type=type(exc).__name__,
                            error_message=str(exc)[:500],
                            consumer_id=consumer_id,
                        )
                    except Exception:
                        traceback.print_exc()
                        raise RuntimeError(
                            "Could not record Fisher model failure: "
                            f"{model_key}"
                        ) from exc

                _queue_bot_event(
                    storage_queue,
                    job_id,
                    make_batch_id(batch),
                    consumer_id,
                    "FISHER_MODEL_REJECTED",
                )

                # Do not disable Fisher.
                # Do not release its batch.
                # Try the next model.
                continue

        if not is_job_active(job_id):
            if not batch_completed:
                scheduler.finish_attempt(
                    consumer_id,
                    batch,
                    successful=False,
                )
            return



def _run_translation_cycle(job_id, batches, bot_ids, glossary, fisher_segment=None ):

    storage_queue = queue.Queue()
    error_state = {
        "count": 0,
        "lock": threading.Lock(),
    }

    # Fisher is the seventh scheduler consumer.
    consumer_ids = list(bot_ids) + ["fisher"]

    scheduler = TranslationScheduler(
        job_id,
        batches,
        consumer_ids,
        storage_queue,
    )

    storage_thread = threading.Thread(
        target=_storage_worker,
        args=(job_id, storage_queue, error_state),
        name="translation-storage",
        daemon=False,
    )

    storage_thread.start()

    workers = []

    try:
        current_models = _initial_bot_models(
            bot_ids,
            job_id,
        )

        for bot_id in bot_ids:
            worker = threading.Thread(
                target=_bot_worker,
                args=(
                    job_id,
                    bot_id,
                    scheduler,
                    glossary,
                    storage_queue,
                    error_state,
                    current_models,
                ),
                name=f"translation-{bot_id}",
                daemon=False,
            )
            workers.append(worker)

        fisher_worker = threading.Thread(
            target=_fisher_worker,
            args=(
                job_id,
                scheduler,
                glossary,
                storage_queue,
                error_state,
            ),
            name="translation-fisher",
            daemon=False,
        )
        workers.append(fisher_worker)

        for worker in workers:
            worker.start()

        # Wait only until every segment has a terminal database status.
        while get_pending_translation_segments(job_id):
            time.sleep(0.5)
            


    finally:
        # Wait only for Storage to finish processing queued database work.
        # Do not wait for bot/Fisher workers; they may still be in HTTP requests.
        storage_queue.join()

        # Stop the Storage worker cleanly.
        storage_queue.put(None)
        storage_queue.join()
        storage_thread.join()

    return error_state["count"]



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
                f"bots={len(bot_ids)} "
                "fisher=YES"
            )

            total_errors = _run_translation_cycle(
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
            f"remaining={after_count} "
            f"errors={total_errors}"
        )

        result = _finalize_translation_job(job_id)

        result["translation_errors"] = total_errors
        result["remaining_segments"] = after_count
        
        _log_scheduler(
            event="CYCLE-FINISHED",
            bot_id="translator",
            source=job_id,
            model=f"remaining={result.get('remaining_segments', 0)}",
        )
        
        connection.send(result)

    except Exception as exc:
        traceback.print_exc()

        try:
            _restore_job_retired_models(job_id)
        except Exception:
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
