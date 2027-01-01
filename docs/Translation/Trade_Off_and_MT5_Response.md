# Translation Trade-Off and MT5 Response Contract

**Status:** Current implementation and decisions  
**Target branch:** `test/debate-translator-1022c51`

## 1. Purpose

This document records the current agreement between the debate translator and the MT5 delivery layer.

It prevents three different concerns from being confused:

1. Translation completeness and cost.
2. JSON syntax and response compatibility.
3. MT5 delivery and acknowledgement.

## 2. Intentional Translation Trade-Off

The translator is deliberately configured to use a limited translation run.

Current setting:

`TEST_FIRST_BATCH = True`

The workflow can therefore translate the first batch, finalize the job, and produce output files while other source segments remain untranslated.

This is an intentional Trade-Off between cost/time and completeness.

Consequences:

- `COMPLETED` does not necessarily mean every source segment was translated.
- The generated files may contain untranslated portions.
- Partial coverage is not, by itself, a translator crash.
- This setting must not be changed without explicit project-owner authorization.

The project must not confuse partial translation with malformed JSON.

## 3. Generated Files

The translation job produces these local artifacts:

| File | Purpose |
|---|---|
| `cooked.md` | Prepared source material |
| `debate_theory.md` | Selected debate analysis/result |
| `room_log.md` | Debate room log |

Expected directory:

`app/translations/<job_id>/`

The existing translator owns the generation and storage of these files.

## 4. Selected Artifact for MT5

The selected artifact is:

`debate_theory.md`

The current server-side integration reads this file after the translation job returns and attaches its text to:

`mads_result["debate_theory"]`

The existing response payload is:

- `operations`
- `mads`

The normal response envelope uses:

- `protocol`
- `version`
- `message_type`
- `client_id`
- `request_id`
- `status`
- `response_id`
- `created_at`
- `payload`

The response is serialized and stored as `response_json`.

No separate translation-delivery message is introduced.

## 5. Important Compatibility Qualification

Adding `debate_theory` to the server-side `mads` object is an implementation decision, but it is not yet proof that the MT5 consumer accepts this field.

End-to-end compatibility requires inspection of the actual MT5 parsing code and a real response test.

The following must be verified:

- Does MT5 accept an additional `debate_theory` property inside `mads`?
- Does it expect the result in another field?
- Does it impose a maximum response size?
- Does it correctly handle UTF-8 Persian text and JSON escaping?
- Does it reject unknown fields or unexpected nesting?

Until these checks pass, the consumer-side contract remains unverified.

## 6. BadJSON Diagnosis

The Python serialization code uses `json.dumps` with `ensure_ascii=False`, compact separators, sorted keys, and `allow_nan=False`.

This is a normal JSON serialization approach.

However, successful serialization alone does not establish that the consumer accepts the message.

When `BadJSON` appears, inspect the exact bytes/text received by MT5 and compare them with the stored server-side `response_json`.

Then distinguish:

1. Invalid JSON syntax.
2. Truncated or incomplete transport data.
3. Encoding or escaping problems.
4. Valid JSON with an unexpected schema.
5. Application-level validation errors.

Do not assume that untranslated portions cause `BadJSON`.

## 7. Provider Errors Are Separate

Errors such as HTTP 404 and 402 must be diagnosed separately.

- 404 generally indicates a missing resource or unavailable endpoint/model.
- 402 generally indicates a payment, credit, or access issue.

These errors do not establish that the response JSON is malformed.

The exact provider response and request context must be inspected before assigning a cause.

## 8. Failure Isolation

Translation generation runs after a successful `FINISHED` debate.

If translation fails, the existing implementation logs the failure and allows the normal debate response to continue where possible.

The system must not attach fabricated or empty translation text.

The three artifact files remain local outputs; the selected `debate_theory.md` content is included in the ordinary debate response.

No new delivery stage or ACK is needed.

## 9. ACK Preservation

The existing MT5 ACK mechanism must remain unchanged.

Do not import or recreate the three-stage ACK/delivery workflow from the source branch.

Do not introduce:

- `delivery_stage`
- translation-specific ACK states
- `translation_job_id` as a delivery-protocol field
- `run_translation_and_publish`

Artifact generation must not wait for an MT5 ACK.

## 10. Authorized Change Scope

Current source-code scope remains:

- `app/main.py`
- `app/mt5_delivery.py`

The translator source file `app/debate_translator.py` is outside the authorized change scope unless separately approved.

Documentation updates do not grant permission to alter translator behavior.

## 11. Current Verification Checklist

- [x] Local translation job is triggered after a `FINISHED` debate.
- [x] The server-side helper checks for the three expected artifact files.
- [x] `debate_theory.md` is read and attached to `mads_result`.
- [x] The response is serialized through the existing JSON envelope.
- [ ] The actual MT5 consumer accepts `mads.debate_theory`.
- [ ] The complete response received by MT5 is verified as valid JSON.
- [ ] Response-size and transport behavior are verified with a real debate.
- [ ] The existing ACK path is confirmed unchanged in an end-to-end test.

A checked server-side item does not imply that the corresponding end-to-end behavior has been proven.

## 12. Operating Rule

Do not solve a translation-coverage decision by changing JSON handling.

Do not solve a JSON parsing problem by disabling the translator's Trade-Off.

Do not solve either problem by introducing a new ACK or delivery stage.

Investigate each layer independently and change only the layer where the evidence identifies a defect.
