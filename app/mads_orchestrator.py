import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from app.gateway_logging import log_model_usage

import httpx

from app.config import get_env_value, load_config
from app.model_rotation import (
    select_next_model,
    record_request_result,
)
from app.mt5_sqlite import _connect
from app.LLM_SELQ import run_llm_selq


MAX_DEBATE_TURNS = 50
MAX_TOOL_CALLS_PER_TURN = 10
MAX_CRITIC_CONTROL_RETRIES = 1
CONSUMER_ID = "mt5"

# ============================================================
# MADS FINISH diagnostic log
# ============================================================

_MADS_FINISH_LOG_PATH = (
    Path(__file__).resolve().parent.parent
    / "logs"
    / "mads_finish_trace.log"
)

_MADS_FINISH_LOG_LOCK = Lock()


def _mads_finish_trace(stage, **details):
    try:
        timestamp = datetime.now(
            timezone.utc
        ).isoformat()

        detail_text = _json(details) if details else ""

        line = (
            f"{timestamp} | "
            f"[MADS_FINISH_TRACE] | "
            f"{stage} | "
            f"{detail_text}\n"
        )

        _MADS_FINISH_LOG_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with _MADS_FINISH_LOG_LOCK:
            with _MADS_FINISH_LOG_PATH.open(
                "a",
                encoding="utf-8",
            ) as file:
                file.write(line)

    except Exception:
        # Diagnostic logging must never interrupt MADS.
        pass
        

def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(data):
    return json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _normalize_provider_name(name):
    name = str(name).strip().lower()

    aliases = {
        "nvidia_nim": "nvidia",
        "nvidia-nim": "nvidia",
        "tokenrouter": "token_router",
        "token-router": "token_router",
    }

    return aliases.get(name, name)


# ============================================================
# Debate database
# ============================================================

def _append_debate(
    role,
    event_type,
    content,
    tool_call_id=None,
    model=None,
    conn=None,
):
    if not isinstance(content, str):
        content = _json(content)

    owns_connection = conn is None

    if owns_connection:
        conn = _connect()

    try:
        if owns_connection:
            conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            """
            SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
            FROM Debate
            """
        ).fetchone()

        sequence = row["next_sequence"]

        conn.execute(
            """
            INSERT INTO Debate (
                sequence,
                role,
                event_type,
                tool_call_id,
                content,
                model,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sequence,
                role,
                event_type,
                tool_call_id,
                content,
                model,
                _now(),
            ),
        )

        if owns_connection:
            conn.commit()

        return sequence

    except Exception:
        if owns_connection:
            conn.rollback()
        raise

    finally:
        if owns_connection:
            conn.close()


def _load_debate():
    conn = _connect()

    try:
        rows = conn.execute(
            """
            SELECT
                sequence,
                role,
                event_type,
                tool_call_id,
                content,
                model,
                created_at
            FROM Debate
            ORDER BY sequence ASC
            """
        ).fetchall()

        return [dict(row) for row in rows]

    finally:
        conn.close()
        
def _insert_final_opinion(conn, reference_h1_id, final_result):
    if reference_h1_id is None:
        raise ValueError(
            "Cannot save Opinion: reference_h1_id is missing."
        )

    cursor = conn.execute(
        """
        INSERT INTO Opinions (
            created_at,
            symbol,
            timeframe,
            candle_reference,
            opinion
        )
        SELECT
            ?,
            symbol,
            'H1',
            CAST(id AS TEXT),
            ?
        FROM h1Candles
        WHERE id = ?
        """,
        (
            _now(),
            final_result,
            reference_h1_id,
        ),
    )

    if cursor.rowcount != 1:
        raise ValueError(
            f"H1 candle not found: {reference_h1_id}"
        )

    return cursor.lastrowid
        

def _compact_prompt_for_report(content):
    try:
        messages = json.loads(content)

        if not isinstance(messages, list):
            return content

        # Find the active MADS role from the system message.
        target_role = None

        for message in messages:
            if not isinstance(message, dict):
                continue

            if message.get("role") != "system":
                continue

            system_content = message.get("content", "")

            if not isinstance(system_content, str):
                continue

            role_match = re.search(
                r"\bYou are acting as\s+(CRITIC|BUYER|SELLER)\b",
                system_content,
                re.IGNORECASE,
            )

            if role_match:
                target_role = role_match.group(1).upper()
                break

        # Recognize actual debate event boundaries.
        event_pattern = re.compile(
            r"(?m)^\[(\d+)\]\s+"
            r"(CRITIC|BUYER|SELLER|SYSTEM)"
            r"\s*/\s*([A-Z][A-Z0-9_-]*)\s*:"
        )

        # Match complete embedded PROMPT blocks, regardless of role.
        prompt_block_pattern = re.compile(
            r"(?ims)"
            r"^\[\d+\]\s+[A-Z][A-Z0-9_-]*"
            r"\s*/\s*PROMPT\s*:"
            r".*?"
            r"(?=^\[\d+\]\s+[A-Z][A-Z0-9_-]*"
            r"\s*/\s*[A-Z][A-Z0-9_-]*\s*:|\Z)"
        )

        for message in messages:
            if not isinstance(message, dict):
                continue

            if message.get("role") != "user":
                continue

            user_content = message.get("content")

            if not isinstance(user_content, str):
                continue

            # Stage 1:
            # Remove all recursively embedded PROMPT events.
            user_content = prompt_block_pattern.sub(
                "",
                user_content,
            )

            # Stage 2:
            # Keep the history up to the end of the latest
            # recorded turn belonging to the active role.
            if target_role:
                matches = list(
                    event_pattern.finditer(user_content)
                )

                target_matches = [
                    match
                    for match in matches
                    if match.group(2).upper() == target_role
                ]

                if target_matches:
                    latest_target = target_matches[-1]

                    next_other_role = next(
                        (
                            match
                            for match in matches
                            if match.start() > latest_target.start()
                            and match.group(2).upper() != target_role
                        ),
                        None,
                    )

                    if next_other_role:
                        user_content = user_content[
                            :next_other_role.start()
                        ].rstrip()

            # Clean up excessive blank lines.
            user_content = re.sub(
                r"\n{3,}",
                "\n\n",
                user_content,
            ).strip()

            message["content"] = user_content

        return _json(messages)

    except (TypeError, ValueError):
        return content

def _build_debate_report(reference_h1_id):
    events = _load_debate()

    # --------------------------------------------------------
    # 1. Complete raw debate - preserve every recorded event
    # --------------------------------------------------------

    raw_lines = [
        f"# Debate table for H1 candle ID: {reference_h1_id}",
        "",
        "## FULL DEBATE (RAW - COMPLETE)",
        "",
    ]

    for event in events:
        metadata = [
            f"[{event['sequence']}]",
            str(event["role"]),
            str(event["event_type"]),
        ]

        if event["model"]:
            metadata.append(f"model={event['model']}")

        if event["tool_call_id"]:
            metadata.append(
                f"tool_call_id={event['tool_call_id']}"
            )

        if event["created_at"]:
            metadata.append(f"created_at={event['created_at']}")

        report_content = event["content"]

        if event["event_type"] == "PROMPT":
            report_content = _compact_prompt_for_report(
                report_content
            )

        raw_lines.extend([
            " | ".join(metadata),
            str(report_content),
            "",
        ])

    return "\n".join(raw_lines).strip()



def _load_role_instructions(role):
    conn = _connect()

    try:
        rows = conn.execute(
            """
            SELECT prompt, trigger
            FROM Human_Intervention
            WHERE enabled = 1
              AND UPPER(COALESCE(role, '')) = ?
            ORDER BY id ASC
            """,
            (role.upper(),),
        ).fetchall()

        trigger_header = _load_system_instruction(
            "MADS_HUMAN_TRIGGER_HEADER"
        )

        instructions = []

        for row in rows:
            prompt = str(row["prompt"] or "").strip()
            trigger = str(row["trigger"] or "").strip()

            if not prompt:
                continue

            item = prompt

            if trigger:
                item += "\n\n" + trigger_header + "\n" + trigger

            instructions.append(item)

        return instructions

    finally:
        conn.close()





def _build_role_input(role):
    role = role.upper()
    conn = _connect()

    try:
        rows = conn.execute(
            """
            SELECT prompt, role, trigger
            FROM Human_Intervention
            WHERE enabled = 1
              AND (
                    role IS NULL
                    OR TRIM(role) = ''
                    OR UPPER(TRIM(role)) = ?
              )
            ORDER BY id ASC
            """,
            (role,),
        ).fetchall()

        trigger_header = _load_system_instruction(
            "MADS_HUMAN_TRIGGER_HEADER"
        )

        role_input = []

        for row in rows:
            prompt = str(row["prompt"] or "").strip()
            trigger = str(row["trigger"] or "").strip()

            if not prompt:
                continue

            if not str(row["role"] or "").strip():
                label = "GENERAL"
            else:
                label = "ROLE_INSTRUCTION"

            item = f"{label}: {prompt}"

            if trigger:
                item += "\n" + trigger_header + "\n" + trigger

            role_input.append(item)

    finally:
        conn.close()

    for event in _load_debate():
        if (
            event["event_type"] == "MESSAGE"
            and event["role"] in ("CRITIC", "BUYER", "SELLER")
        ):
            role_input.append(
                f'{event["role"]}: {event["content"]}'
            )

    return role_input


# ============================================================
# Role prompts
# ============================================================
def _build_system_prompt(role, instruction=None):
    role = role.upper()

    sections = [
        _load_system_instruction(
            "MADS_ROLE_HEADER"
        ).format(ROLE=role),

        _load_system_instruction(
            "MADS_COMMON"
        ),
    ]

    if instruction:
        sections.append(
            _load_system_instruction(
                "MADS_CONTROLLER_INSTRUCTION"
            ).format(INSTRUCTION=instruction)
        )

    if role == "CRITIC":
        sections.append(
            _load_system_instruction(
                "MADS_CRITIC_CONTROL"
            )
        )
    else:
        sections.append(
            _load_system_instruction(
                "MADS_PARTICIPANT_DATA"
            )
        )

    return "\n\n".join(sections)


def _load_system_instruction(name):
    conn = _connect()

    try:
        row = conn.execute(
            """
            SELECT instruction
            FROM System_Instructions
            WHERE name = ?
              AND enabled = 1
            """,
            (name,),
        ).fetchone()

        if row is None:
            runTimeErrorCollector(
                f"Enabled System_Instructions record not found: {name}"
            )

        instruction = str(row["instruction"] or "").strip()

        if not instruction:
            runTimeErrorCollector(
                f"System instruction is empty: {name}"
            )

        return instruction

    finally:
        conn.close()



def _build_transcript():
    
    events = _load_debate()

    events = [e for e in events if e["event_type"] != "PROMPT"]

    lines = []

    for event in events:
        sequence = event["sequence"]
        role = event["role"]
        event_type = event["event_type"]
        content = event["content"]

        line = (
            f"[{sequence}] "
            f"{role} / {event_type}: "
            f"{content}"
        )

        if event["tool_call_id"]:
            line += (
                f" [tool_call_id="
                f"{event['tool_call_id']}]"
            )

        lines.append(line)

    return "\n\n".join(lines)







# ============================================================
# Tool definitions
# ============================================================


def _build_tool_definitions(role):
    tools = [
        {
            "type": "function",
            "function": {
                "name": "LLM-SELQ",
                "description": _load_system_instruction(
                    "MADS_SELQ_DESCRIPTION"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "description": _load_system_instruction(
                                "MADS_SELQ_LIMIT_DESCRIPTION"
                            ),
                        }
                    },
                    "required": ["limit"],
                    "additionalProperties": False,
                },
            },
        }
    ]

    if role == "CRITIC":
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "MADS-CONTROL",
                    "description": _load_system_instruction(
                        "MADS_CONTROL_DESCRIPTION"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": ["SPEAK", "FINISH"],
                            },
                            "next_role": {
                                "type": "string",
                                "enum": [
                                    "BUYER",
                                    "SELLER",
                                    "CRITIC",
                                    "NONE",
                                ],
                            },
                            "instruction": {
                                "type": "string",
                                "description": _load_system_instruction(
                                    "MADS_CONTROL_INSTRUCTION_DESCRIPTION"
                                ),
                            },
                            "reason": {
                                "type": "string",
                            },
                            "final_result": {
                                "type": "string",
                                "description": _load_system_instruction(
                                    "MADS_CONTROL_FINAL_DESCRIPTION"
                                ),
                            },
                        },
                        "required": [
                            "action",
                            "next_role",
                            "instruction",
                            "reason",
                            "final_result",
                        ],
                        "additionalProperties": False,
                    },
                },
            }
        )

    return tools



# ============================================================
# Model rotation and provider call
# ============================================================
def _record_model_result(
    model_key,
    input_chars,
    output_chars=0,
    success=True,
    error_message=None,
):
    result = record_request_result(
        model_key=model_key,
        input_chars=input_chars,
        output_chars=output_chars,
        success=success,
        ends_model_test=not success,
        error_type=(
            None if success else "mads_provider_error"
        ),
        error_message=error_message,
        consumer_id=CONSUMER_ID,
    )

    provider_name, separator, model_name = (
        str(result["model_key"]).partition(":")
    )

    if not separator:
        model_name = str(result["model_key"])
        provider_name = ""

    value = (
        result["lifetime_chars"]
        if success
        else "MADS_ERR"
    )

    log_model_usage(
        consumer=CONSUMER_ID,
        model=model_name,
        provider=provider_name,
        value=value,
    )

    return result




def _get_provider_config(provider_name):
    config = load_config()
    providers = config.get("providers", {})

    for name, provider in providers.items():
        if (
            _normalize_provider_name(name)
            == provider_name
        ):
            return provider

    raise ValueError(
        f"Provider configuration not found: {provider_name}"
    )


def _call_model(messages, tools, tool_choice="auto"):
    while True:
        selected_model = select_next_model(CONSUMER_ID)

        if selected_model is None:
            runTimeErrorCollector(
                "No model is currently available for MADS."
            )

        provider_name = _normalize_provider_name(
            selected_model.get("provider", "")
        )

        model_id = str(selected_model.get("id", ""))

        model_key = str(
            selected_model.get("key")
            or f"{provider_name}:{model_id}"
        )

        request_body = {
            "model": model_id,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "stream": False,
        }

        input_chars = len(_json(request_body))

        try:
            provider = _get_provider_config(provider_name)

            base_url = str(
                provider.get("base_url", "")
            ).rstrip("/")

            api_key_name = provider.get("api_key_env", "")

            api_key = (
                get_env_value(api_key_name)
                if api_key_name
                else ""
            )

            if (
                not provider.get("enabled", False)
                or not base_url
                or not api_key
                or not model_id
            ):
                raise ValueError(
                    f"Provider '{provider_name}' "
                    "is disabled or not configured."
                )


            
            prompt_for_debate = []
            
            for msg in messages:
                if msg.get("role") == "tool":
                    try:
                        tool_result = json.loads(msg.get("content", "{}"))
            
                        if "llm_selq" in tool_result:
                            prompt_for_debate.append({
                                **msg,
                                "content": _json(
                                    _summarize_selq(tool_result)
                                ),
                            })
                        else:
                            prompt_for_debate.append(msg)
            
                    except (json.JSONDecodeError, TypeError):
                        prompt_for_debate.append(msg)
                else:
                    prompt_for_debate.append(msg)
            
            _append_debate(
                role="SYSTEM",
                event_type="PROMPT",
                content=_json(prompt_for_debate),
                model=model_id,
            )

                
            response = httpx.post(
                f"{base_url}/chat/completions",
                json=request_body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=httpx.Timeout(
                    180.0,
                    connect=15.0,
                ),
            )

            response.raise_for_status()

            payload = response.json()
            choices = payload.get("choices")

            if (
                not isinstance(choices, list)
                or not choices
                or not isinstance(choices[0], dict)
            ):
                raise ValueError(
                    "Invalid Chat Completions response."
                )

            message = choices[0].get("message")

            if not isinstance(message, dict):
                raise ValueError(
                    "Provider response has no message."
                )

            output_chars = len(_json(message))

            _record_model_result(
                model_key=model_key,
                input_chars=input_chars,
                output_chars=output_chars,
                success=True,
            )

            return message, model_id

        except Exception as exc:
            _record_model_result(
                model_key=model_key,
                input_chars=input_chars,
                success=False,
                error_message=str(exc)[:500],
            )

            time.sleep(1)


# ============================================================
# LLM-SELQ result summary
# ============================================================
def _summarize_selq(result):
    data = result.get("llm_selq", {})

    if not isinstance(data, dict):
        return {}

    summary = {}

    for key, value in data.items():
        if isinstance(value, list):
            summary[key] = len(value)

    return summary

# ============================================================
# CRITIC control
# ============================================================

def _process_control(
    role,
    tool_call_id,
    arguments,
    reference_h1_id=None,
    model=None,
):
    if role != "CRITIC":
        raise ValueError(
            "MADS-CONTROL is available only to CRITIC."
        )

    action = str(
        arguments.get("action", "")
    ).upper()

    next_role = str(
        arguments.get("next_role", "")
    ).upper()

    instruction = str(
        arguments.get("instruction", "")
    ).strip()

    reason = str(
        arguments.get("reason", "")
    ).strip()

    final_result = str(
        arguments.get("final_result", "")
    ).strip()

    if action == "SPEAK":
        if next_role not in (
            "BUYER",
            "SELLER",
            "CRITIC",
        ):
            raise ValueError(
                "Invalid next_role for SPEAK."
            )

        request_content = {
            "name": "MADS-CONTROL",
            "arguments": arguments,
        }

        _append_debate(
            role="CRITIC",
            event_type="TOOL_REQUEST",
            content=request_content,
            tool_call_id=tool_call_id,
            model=model,
        )

        control_result = {
            "accepted": True,
            "action": "SPEAK",
            "next_role": next_role,
            "reason": reason,
        }

        _append_debate(
            role="CRITIC",
            event_type="TOOL_RESULT",
            content=control_result,
            tool_call_id=tool_call_id,
            model=model,
        )

        direction = _load_system_instruction(
            "MADS_CONTROL_DIRECTION"
        ).format(
            NEXT_ROLE=next_role,
            REASON=reason,
            INSTRUCTION=instruction,
        )

        _append_debate(
            role="SYSTEM",
            event_type="MESSAGE",
            content=direction,
        )

        return next_role


    if action == "FINISH":

        _mads_finish_trace(
            "ENTER_FINISH",
            role=role,
            tool_call_id=tool_call_id,
            model=model,
        )

        if next_role != "NONE":
            raise ValueError(
                "next_role must be NONE when action is FINISH."
            )

        if not final_result:
            raise ValueError(
                "CRITIC must provide final_result."
            )

        _mads_finish_trace(
            "VALIDATION_PASSED",
            next_role=next_role,
            has_final_result=bool(final_result),
        )

        _mads_finish_trace(
            "REFERENCE_CHECK",
            reference_h1_id=reference_h1_id,
        )

        if reference_h1_id is None:
            _mads_finish_trace("REFERENCE_MISSING")

            raise ValueError(
                "Cannot finish debate without an H1 reference."
            )

        _mads_finish_trace(
            "BEFORE_FINAL_TRANSACTION",
            reference_h1_id=reference_h1_id,
        )

        conn = _connect()

        try:
            conn.execute("BEGIN IMMEDIATE")

            _append_debate(
                role="CRITIC",
                event_type="TOOL_REQUEST",
                content={
                    "name": "MADS-CONTROL",
                    "arguments": arguments,
                },
                tool_call_id=tool_call_id,
                model=model,
                conn=conn,
            )

            opinion_id = _insert_final_opinion(
                conn,
                reference_h1_id,
                final_result,
            )

            _append_debate(
                role="CRITIC",
                event_type="TOOL_RESULT",
                content={
                    "accepted": True,
                    "action": "FINISH",
                    "reason": reason,
                },
                tool_call_id=tool_call_id,
                model=model,
                conn=conn,
            )

            _append_debate(
                role="CRITIC",
                event_type="FINAL_RESULT",
                content=final_result,
                model=model,
                conn=conn,
            )

            conn.commit()

            _mads_finish_trace(
                "FINAL_TRANSACTION_COMMITTED",
                opinion_id=opinion_id,
            )

        except Exception as exc:
            conn.rollback()

            _mads_finish_trace(
                "FINAL_TRANSACTION_ROLLED_BACK",
                error_type=type(exc).__name__,
                error=str(exc),
            )

            raise

        finally:
            conn.close()

        return None


    raise ValueError(
        f"Unsupported MADS-CONTROL action: {action}"
    )


# ============================================================
# One role turn
# ============================================================

def _run_role_turn(role, instruction=None, debate_context=None):
    role = role.upper()

    system_prompt = _build_system_prompt(
        role,
        instruction=instruction,
    )

    role_input = _build_role_input(role)
    
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": _json(role_input),
        },
    ]

    tools = _build_tool_definitions(role)

    tool_call_count = 0
    critic_control_retry_count = 0
    
    while True:
        tool_choice = "auto"
        
        if (
            role == "CRITIC"
            and critic_control_retry_count > 0
        ):
            tool_choice = {
                "type": "function",
                "function": {
                    "name": "MADS-CONTROL",
                },
            }
        
        assistant_message, model_id = _call_model(
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
        )

        content = assistant_message.get("content")
        tool_calls = assistant_message.get("tool_calls") or []
        
        if role == "CRITIC":
            control_calls = [
                call
                for call in tool_calls
                if call.get("function", {}).get("name")
                == "MADS-CONTROL"
            ]

            if control_calls and len(tool_calls) != 1:
                runTimeErrorCollector(
                    "CRITIC must call MADS-CONTROL alone, "
                    "without other tool calls in the same response."
                )
                
        if content:
            _append_debate(
                role=role,
                event_type="MESSAGE",
                content=str(content),
                model=model_id,
            )


        if not tool_calls:
            if role == "CRITIC":

                if (
                    critic_control_retry_count
                    < MAX_CRITIC_CONTROL_RETRIES
                ):
                    retry_instruction = _load_system_instruction(
                        "MADS_CRITIC_RETRY_EVENT"
                    )

                    critic_control_retry_count += 1

                    # Preserve CRITIC's previous text response.
                    messages.append(assistant_message)

                    # Ask CRITIC to submit the same decision
                    # through an actual MADS-CONTROL tool call.
                    messages.append({
                        "role": "user",
                        "content": retry_instruction,
                    })

                    _append_debate(
                        role="SYSTEM",
                        event_type="MESSAGE",
                        content=retry_instruction,
                        model=model_id,
                    )

                    continue

                runTimeErrorCollector(
                    "CRITIC did not call MADS-CONTROL after "
                    f"{MAX_CRITIC_CONTROL_RETRIES} corrective retry. "
                    "The debate cannot continue safely."
                )

            if not content:
                runTimeErrorCollector(
                    f"{role} returned neither text nor tool calls."
                )

            # After BUYER or SELLER finishes,
            # CRITIC is automatically activated again.
            return "CRITIC"


        messages.append(assistant_message)

        for tool_call in tool_calls:
            tool_call_count += 1

            if tool_call_count > MAX_TOOL_CALLS_PER_TURN:
                runTimeErrorCollector(
                    f"{role} exceeded the tool-call limit."
                )

            tool_call_id = str(
                tool_call.get("id", "")
            )

            function = tool_call.get("function", {})
            tool_name = str(
                function.get("name", "")
            )

            raw_arguments = function.get("arguments", "{}")

            try:
                if isinstance(raw_arguments, str):
                    arguments = json.loads(raw_arguments)
                else:
                    arguments = raw_arguments

                if not isinstance(arguments, dict):
                    raise ValueError(
                        "Tool arguments must be a JSON object."
                    )

                
            except Exception as exc:
                error_result = {
                    "success": False,
                    "error": str(exc),
                }

                _append_debate(
                    role=role,
                    event_type="TOOL_REQUEST",
                    content={
                        "name": tool_name,
                        "raw_arguments": raw_arguments,
                    },
                    tool_call_id=tool_call_id,
                    model=model_id,
                )

                _append_debate(
                    role=role,
                    event_type="TOOL_RESULT",
                    content=error_result,
                    tool_call_id=tool_call_id,
                    model=model_id,
                )

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": _json(error_result),
                })

                continue

            if tool_name == "LLM-SELQ":
                limit = arguments.get("limit")

                if (
                    isinstance(limit, bool)
                    or not isinstance(limit, int)
                    or limit < 1
                ):
                    result = {
                        "success": False,
                        "error": (
                            "LLM-SELQ limit must be "
                            "a positive integer."
                        ),
                    }

                    _append_debate(
                        role=role,
                        event_type="TOOL_REQUEST",
                        content={
                            "name": tool_name,
                            "arguments": arguments,
                        },
                        tool_call_id=tool_call_id,
                        model=model_id,
                    )

                    _append_debate(
                        role=role,
                        event_type="TOOL_RESULT",
                        content=result,
                        tool_call_id=tool_call_id,
                        model=model_id,
                    )

                else:
                    _append_debate(
                        role=role,
                        event_type="TOOL_REQUEST",
                        content={
                            "name": tool_name,
                            "arguments": arguments,
                        },
                        tool_call_id=tool_call_id,
                        model=model_id,
                    )

                    try:
                        result = run_llm_selq(limit)
                        
                        reference_h1_id = result.get(
                            "llm_selq", {}
                        ).get("reference_h1_id")

                        if reference_h1_id is not None:
                            debate_context["reference_h1_id"] = (
                                reference_h1_id
                            )

                        summary = _summarize_selq(result)

                        _append_debate(
                            role=role,
                            event_type="TOOL_RESULT",
                            content=summary,
                            tool_call_id=tool_call_id,
                            model=model_id,
                        )

                    except Exception as exc:
                        result = {
                            "success": False,
                            "error": str(exc),
                        }

                        _append_debate(
                            role=role,
                            event_type="TOOL_RESULT",
                            content=result,
                            tool_call_id=tool_call_id,
                            model=model_id,
                        )

                # Full data goes only to the requesting role.
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": _json(result),
                })

            elif tool_name == "MADS-CONTROL":
                try:
                    next_role = _process_control(
                        role=role,
                        tool_call_id=tool_call_id,
                        arguments=arguments,
                        reference_h1_id=(
                            debate_context.get("reference_h1_id")
                            if debate_context else None
                        ),
                        model=model_id,
                    )
                    
                except MADSExecutionError:
                    raise

                
                except Exception as exc:
                    error_result = {
                        "success": False,
                        "error": str(exc),
                    }

                    _append_debate(
                        role=role,
                        event_type="TOOL_RESULT",
                        content=error_result,
                        tool_call_id=tool_call_id,
                        model=model_id,
                    )

                    messages.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": _json(error_result),
                    })

                    continue

                if next_role is None:
                    return None

                return next_role

            else:
                result = {
                    "success": False,
                    "error": f"Unknown tool: {tool_name}",
                }

                _append_debate(
                    role=role,
                    event_type="TOOL_REQUEST",
                    content={
                        "name": tool_name,
                        "arguments": arguments,
                    },
                    tool_call_id=tool_call_id,
                    model=model_id,
                )

                _append_debate(
                    role=role,
                    event_type="TOOL_RESULT",
                    content=result,
                    tool_call_id=tool_call_id,
                    model=model_id,
                )

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": _json(result),
                })
                
# ============================================================
# MADS Orchestrator
# ============================================================

def run_mads_debate(max_turns=MAX_DEBATE_TURNS):
    with open(
        Path(__file__).resolve().parent.parent / "logs" / "orchestrator_start.log",
        "a",
        encoding="utf-8",
    ) as f:
        f.write("ORCHESTRATOR_STARTED\n")
    
    if (
        isinstance(max_turns, bool)
        or not isinstance(max_turns, int)
        or max_turns < 1
    ):
        raise ValueError(
            "max_turns must be a positive integer."
        )

    # The debate table must already have been created
    # and populated by the MT5 CHART-INIT operations.

    _append_debate(
        role="SYSTEM",
        event_type="MESSAGE",
        content=_load_system_instruction("MADS_START_EVENT"),
    )

    conn = _connect()

    try:
        row = conn.execute(
            "SELECT COUNT(*) AS candle_count FROM h1Candles"
        ).fetchone()

        h1_candle_count = int(row["candle_count"])

    finally:
        conn.close()

    _append_debate(
        role="SYSTEM",
        event_type="MESSAGE",
        content=_load_system_instruction(
            "MADS_H1_CANDLE_COUNT_ANNOUNCEMENT"
        ).format(
            H1_CANDLE_COUNT=h1_candle_count
        ),
    )

    
    debate_context = {
        "reference_h1_id": None,
    }

    
    current_role = "CRITIC"
    instruction = _load_system_instruction("MADS_INITIAL_CRITIC")

    for turn in range(1, max_turns + 1):
        next_role = _run_role_turn(
            role=current_role,
            instruction=instruction,
            debate_context=debate_context,
        )

        if next_role is None:
            return {
                "success": True,
                "turns": turn,
                "status": "FINISHED",
                "debate_report": _build_debate_report(
                    debate_context.get("reference_h1_id")
                ),
            }

        current_role = next_role
        instruction = None

    _append_debate(
        role="SYSTEM",
        event_type="MESSAGE",
        content=_load_system_instruction(
            "MADS_MAX_TURNS_EVENT"
        ).format(MAX_TURNS=max_turns),
    )

    runTimeErrorCollector(
        f"MADS reached the maximum turn limit: {max_turns}."
    )


class MADSExecutionError(Exception):
    pass


def runTimeErrorCollector(message):
    raise MADSExecutionError(str(message))

