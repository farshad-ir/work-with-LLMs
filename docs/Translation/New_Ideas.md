# Stage 5.5 — Translation Verification and Repair

## 1. Purpose

This stage verifies and, when necessary, repairs the translation produced in Stage 5.

The purpose is to ensure that each translated part:

- Covers the complete source text.
- Starts and ends at the correct boundaries.
- Preserves the meaning of the original text.
- Does not contain unrelated or out-of-scope content.
- Does not introduce information that is absent from the source.

This stage is performed by a second model, separate from the model that initially translates the parts.

## 2. Separation of Responsibilities

The translation process uses two distinct models with different responsibilities.

### Model 1 — Translator

The first model is responsible only for translating the supplied parts.

For every translation request, the Runner sends:

1. The original source part.
2. `TRANSLATION_CONTEXT`
3. `TRANSLATION_TASK`

Both instructions must accompany every translation request.

**Important:** The Translator does not receive BEGIN or END markers, nor their Persian equivalents.

The Translator produces the initial translation of the part.

### Model 2 — Verifier and Repairer

The second model receives the original source part and its initial translation.

It also receives the original BEGIN and END markers and their approved Persian equivalents.

Its responsibility is to verify and repair the translation, not merely to report errors.

## 3. Inputs to the Verifier

For each part, the Runner must provide:

- `part_id`
- Original source text
- Initial translated text
- Original BEGIN marker
- Original END marker
- Approved Persian equivalent of the BEGIN marker
- Approved Persian equivalent of the END marker

The verifier must evaluate the translation against the complete original source text.

## 4. Verification and Repair Responsibilities

The verifier must perform the following checks.

### 4.1 Beginning Boundary

Determine whether the translation begins with the content corresponding to the beginning of the original part.

Use the original BEGIN marker and its approved Persian equivalent as boundary references.

### 4.2 Ending Boundary

Determine whether the translation covers the content corresponding to the end of the original part.

Use the original END marker and its approved Persian equivalent as boundary references.

### 4.3 Content Completeness

Compare the complete original source with the initial translation.

Identify meaningful content that has been omitted, including sentences, clauses, conditions, explanations, and list items.

The presence of the beginning and ending concepts alone does not establish that the middle of the part has been translated completely.

### 4.4 Relevance and Scope

Identify words, sentences, or explanations in the translation that do not correspond to the original source.

Correct unrelated or out-of-scope content.

Do not remove legitimate explanatory content merely because its wording differs from the original.

### 4.5 Semantic Fidelity

Ensure that the repaired translation preserves the meaning, conditions, qualifications, and relationships expressed in the original.

Do not introduce new facts, assumptions, or interpretations.

### 4.6 Repair

If any problem is found, the verifier must produce a corrected, complete translation.

The verifier must return the complete corrected translation, not merely a list of suggested edits.

## 5. Marker Interpretation

Markers are verification references, not text that must be inserted literally into the translation.

The Persian equivalents of markers are boundary references. Natural Persian wording may differ from the original English wording.

The verifier must not reject a valid translation merely because it does not contain an exact literal match for a Persian marker equivalent.

Markers help establish the intended beginning and ending of a part. They do not replace the full source-to-translation completeness comparison.

## 6. Required Output

The verifier must return a structured result containing:

- `part_id`
- `status`
- `begin_boundary`
- `end_boundary`
- `content_completeness`
- `scope_check`
- `semantic_fidelity`
- `corrections`
- `final_translation`
- `explanation`

The status must be one of:

- `PASS`: The translation is complete and acceptable without correction.
- `REPAIRED`: Problems were found and a corrected translation was produced.
- `UNCERTAIN`: The verifier cannot confidently establish that the translation is complete and accurate.

The verifier must not return `PASS` if any meaningful source content is known to be missing or if unrelated content remains unresolved.

## 7. Runner Responsibilities

The Runner must:

1. Match each verifier response to the correct `part_id` and `request_id`.
2. Preserve the initial translation.
3. Preserve the verifier's complete response.
4. Store the final translation separately.
5. Record the verifier's status and explanation.
6. Record the model and request metadata.

The Runner must not silently treat an uncertain result as a successful verification.

## 8. Incomplete or Uncertain Results

If the verifier identifies missing content, it must attempt to repair the translation and return the complete corrected version.

If the verifier returns `UNCERTAIN`, the Runner must not automatically accept the result.

A limited retry or another verification attempt may be performed.

If the translation remains unresolved after the permitted attempts, the original source text must be retained in its original position in the final Markdown output, accompanied by the agreed notice:

`ترجمه موفق نبود`

Other successfully translated parts must still be included.

## 9. Database Records

The Translation Database must preserve the audit trail for this stage.

For each part, record at least:

- `part_id`
- Initial translation
- Translator `request_id`
- Translator `model_key`
- Verifier `request_id`
- Verifier `model_key`
- Verification attempt number
- Verification status
- Verification report
- Corrections
- Final translation

The initial translation must never be overwritten by the repaired translation.

This separation makes it possible to inspect what the first model produced and what the second model changed.

## 10. Final Output Rule

Only the accepted final translation may be inserted into the corresponding position in the final Markdown document.

Verification markers, Persian marker equivalents, verification reports, and internal database metadata must not appear in the final Markdown output.

The original document structure, ordering, and untranslated content must remain preserved.

## 11. Execution Order

The overall sequence is:

1. Extract translation parts.
2. Create BEGIN and END markers for each part.
3. Obtain and approve Persian marker equivalents.
4. Send each original part to Model 1 with `TRANSLATION_CONTEXT` and `TRANSLATION_TASK`.
5. Receive and store the initial translation.
6. Send the original part, initial translation, markers, and approved equivalents to Model 2.
7. Verify completeness, boundaries, relevance, and semantic fidelity.
8. Repair the translation when necessary.
9. Store the verification report and final translation.
10. Insert accepted translations into the final Markdown document.

All requests must be processed sequentially. Every response must be matched using its exact `request_id` and associated `part_id`.

## 12. Core Principle

The Translator translates.

The Verifier independently checks and repairs.

Markers help the Verifier identify the intended boundaries, while the complete original source provides the basis for checking omissions and semantic fidelity.

A translation is not accepted merely because its beginning and ending appear correct. Its entire content must be checked against the original source.
