# AGENTS.md

# Mission: Selective Extraction of Six-Stage Translation File Generation

## 1. Target Branches

- **Source branch B:** `fix/debate-ongoing`
- **Source commit:** `88f394c689b31ba71894ec6bbb3505d09e47857d`
- **Target branch A/C:** `test/debate-translator-1022c51`
- **Target baseline commit:** `1022c51`

Branches A and C are identical for this task.

The objective is to extract the useful translation and file-generation functionality from B and integrate it into A/C without importing unrelated or harmful changes.

## 2. Primary Objective

After a debate finishes successfully (`FINISHED`), the system must automatically run the translation workflow and generate three output files:

1. `cooked.md`
2. `debate_theory.md`
3. `room_log.md`

The workflow must use the existing translation infrastructure, including:

- `submit_content`
- `process_next_job`

The generated files must be saved in their designated local output locations.

**The files must be generated, not delivered to MT5.**

## 3. Critical Architectural Decision: No MT5 Delivery

The three generated files must NOT be transmitted to MT5.

Specifically:

- Do not implement first-stage delivery of `cooked.md`.
- Do not implement second-stage delivery of `debate_theory.md`.
- Do not implement third-stage delivery of `room_log.md`.
- Do not wait for MT5 acknowledgements before generating subsequent files.
- Do not introduce a new three-stage ACK mechanism.
- Do not make file generation dependent on MT5 communication.

The three files are independent local outputs of the translation workflow.

The objective is file generation, not file transmission.

## 4. Preserve Existing ACK Functionality

The ACK functionality already present in branch A/C is considered valid and must remain intact.

Mandatory rules:

- Do not replace the existing ACK implementation.
- Do not modify its protocol or semantics.
- Do not import ACK-related changes from branch B.
- Do not introduce additional ACK states or stages for the three generated files.
- Keep translation file generation independent of the existing MT5 ACK mechanism.

Any source-code change that affects existing ACK behavior must be treated as a regression unless explicitly authorized.

## 5. Required Workflow

The intended workflow is:

1. The debate completes successfully.
2. The system recognizes the `FINISHED` result.
3. The final debate report is passed to the translation subsystem.
4. `submit_content` creates the translation job.
5. `process_next_job` processes the job.
6. The translation workflow generates and saves `cooked.md`.
7. The workflow generates and saves `debate_theory.md`.
8. The workflow generates and saves `room_log.md`.
9. The job reaches an appropriate successful terminal state.

The implementation must ensure that all three files are generated as part of the workflow.

There must be no MT5 delivery or ACK dependency between these steps.

## 6. Selective Extraction from Branch B

Branch B contains both useful functionality and changes that must not be imported.

Extract only the code necessary for:

- Detecting successful debate completion.
- Passing the completed debate report to the translator.
- Creating and processing translation jobs.
- Generating all three output files.
- Saving the generated files correctly.
- Reporting translation success or failure.

Do not blindly merge the complete differences between B and A/C.

Do not copy the entire versions of `app/main.py` or `app/mt5_delivery.py` without examining individual changes.

Every imported change must have a clear relationship to the primary objective.

## 7. Files and Components to Examine

Inspect relevant code in:

- `app/main.py`
- `app/mads_orchestrator.py`
- `app/debate_translator.py`
- `app/mt5_delivery.py`
- Any translation, storage, or output-management modules used by these components.

Identify the exact execution path from debate completion to translation job creation and final file generation.

Avoid unnecessary refactoring.

## 8. Failure Handling

The implementation must not silently report success when file generation fails.

For each generated file:

- Verify that generation completed.
- Verify that the output was saved successfully.
- Record meaningful errors if generation or saving fails.

A job must not be marked successfully completed unless all three required files have been generated and saved.

Failure handling must not introduce MT5 delivery dependencies.

## 9. Implementation Constraints

- Preserve existing behavior outside the scope of this task.
- Avoid unrelated cleanup and refactoring.
- Do not modify the existing ACK protocol.
- Do not introduce new delivery stages.
- Do not send the generated files to MT5.
- Do not remove existing functionality without explicit authorization.
- Prefer small, reviewable changes.
- Explain the purpose of each modified file.

## 10. Verification and Acceptance Criteria

The task is complete only when all of the following are verified:

1. A successfully finished debate triggers the translation workflow.
2. The translation job is created through the existing `submit_content` mechanism.
3. The job is processed through `process_next_job`.
4. `cooked.md` is generated and saved.
5. `debate_theory.md` is generated and saved.
6. `room_log.md` is generated and saved.
7. No generated file is transmitted to MT5.
8. No new ACK is requested or required for these files.
9. Existing ACK behavior in A/C remains unchanged.
10. Translation failures are reported accurately.
11. Existing unrelated debate and translation functionality continues to work.

## 11. Working Procedure

Proceed in the following order:

### Phase 1 — Analysis

Compare B with A/C.

Identify the exact source changes responsible for the six-stage workflow and separate:

- File-generation logic.
- Translation orchestration.
- MT5 transmission logic.
- ACK logic.

Produce a clear list of the code that must be extracted and the code that must be excluded.

Do not modify code during this phase.

### Phase 2 — Selective Implementation

After the extraction plan is reviewed and authorized:

- Integrate the required translation orchestration.
- Integrate generation of all three files.
- Remove or bypass the MT5 delivery path for these generated files.
- Preserve the existing ACK implementation in A/C.

### Phase 3 — Verification

Run the relevant tests and perform a real workflow test.

Verify the existence and contents of all three output files.

Verify that no MT5 delivery or additional ACK is triggered.

Report the exact files changed and the test results.

## 12. Final Principle

**Extract the six-stage file-generation capability from B, not its three-stage MT5 delivery and ACK mechanism.**

The final system must generate and save:

- `cooked.md`
- `debate_theory.md`
- `room_log.md`

All three files must remain local outputs of the translation workflow.

Existing ACK functionality in A/C must remain untouched.


## 13. Automated Changes, Patches, and Recovery Policy

### Automated Modification

Code changes should be applied through explicit shell commands and automatically generated patches whenever practical.

The agent must:

1. Inspect the current Git status and branch before modifying files.
2. Generate focused patches rather than blindly replacing entire files.
3. Validate patches with `git apply --check` before applying them.
4. Review the resulting diff immediately after applying a patch.
5. Run relevant tests after each meaningful change.
6. Keep changes small enough to identify and reverse individual mistakes.

### Safe Experimental Branch

The authorized working branch for this task is:

`test/debate-translator-1022c51`

This is an experimental branch. Its known baseline is commit:

`1022c51`

As long as work remains on this experimental branch, a hard reset to the verified baseline is an available recovery mechanism if an automated patch or modification causes an unacceptable result.

### Hard Reset Recovery

If a patch is incorrect or causes unexpected damage:

1. Stop further modifications.
2. Inspect `git status` and the current commit.
3. Identify the verified recovery commit.
4. Confirm that no valuable uncommitted work needs preservation.
5. Use `git reset --hard 1022c51` only when recovery to that baseline is explicitly intended and authorized.
6. Verify the resulting branch, commit, and working-tree status.

**Important:** A hard reset destroys uncommitted changes to tracked files. Untracked files are not removed by `git reset --hard` and must be inspected separately.

### Branch Protection

The recovery permission described above applies only to the experimental branch `test/debate-translator-1022c51`.

Never use hard reset, force push, or destructive recovery commands on other branches without explicit authorization.

### Operating Principle

Automated patches are acceptable because the experimental branch provides a controlled recovery path. However, the existence of that recovery path is not permission to make careless changes. Every patch must still be focused, validated, and reviewed.
