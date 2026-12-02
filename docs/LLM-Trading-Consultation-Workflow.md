# LLM Trading Consultation — Workflow

## 1. Purpose

This document describes the workflow for an LLM-based trading consultation system integrated with MetaTrader 5 (MT5), Python, and the Cabin communication layer.

The system has two main objectives:

1. Generate structured trading opinions through a multi-role LLM debate.
2. Evaluate the quality and practical performance of those opinions through historical simulation.

The historical experiment must be capable of evaluating trading decisions mechanically, without requiring a human to decide whether each generated opinion should become a trade.

The experiment should help us evaluate both the quality of LLM reasoning and the trading performance of the resulting decisions.

An additional objective is to make the reasoning performance of individual LLM models traceable and comparable, including when different models are assigned to the same role or used in successive stages of a debate.

---

## 2. System Architecture

The system consists of the following components:

### 2.1 MetaTrader 5 Expert Advisor

The MT5 Expert Advisor is responsible for:

- Managing the main workflow and simulation state machine.
- Reading historical market data.
- Managing communication with the Python Gateway.
- Maintaining the permanent SQLite database tables.
- Initiating and monitoring LLM debates.
- Detecting when a new opinion has been saved.
- Managing simulated trades during historical experiments.
- Recording trade-related events and results.
- Receiving completed debate results and their Markdown archives.
- Maintaining the accumulated Markdown debate logs in the MT5 debate log folder.

### 2.2 Python Gateway

The Python Gateway is responsible for:

- Receiving requests from MT5.
- Coordinating communication with LLM providers.
- Preparing and managing the temporary Debate data.
- Clearing the previous temporary Debate data before a new debate.
- Inserting the required general knowledge into the Debate data before the debate starts.
- Coordinating the debate sequence.
- Sending messages to the appropriate LLM roles.
- Recording every debate interaction in the correct sequence.
- Recording the actual model used for every individual role execution.
- Retrieving previous analytical opinions through LLM-SELQ.
- Coordinating the Critic's production of the final textual opinion and structured JSON.
- Saving the final opinion and its structured JSON representation.
- Recording the final debate result in the Debate data.
- Producing a readable Markdown archive of the completed debate.
- Returning the final result and Markdown archive to MT5 as part of the response to the original request.

### 2.3 Cabin

Cabin provides the communication interface between the user and the system.

It is responsible for:

- Receiving commands and requests.
- Delivering responses and generated files.
- Returning relevant experiment outputs to the requester.
- Providing access to relevant experiment results.

### 2.4 LLM Providers

Different LLM models may be assigned to different roles.

The model assigned to a role is not necessarily fixed. Model selection must remain configurable so that we can evaluate different models and combinations.

The actual model used must be recorded for every individual role execution.

This requirement applies even when:

- The same role is executed multiple times.
- Different models are assigned to successive executions of the same role.
- Different Critic models participate in different review stages.
- A model is used for the final opinion or structured JSON generation.

Recording only one model name for the entire debate or for an entire role is insufficient.

The system must preserve the exact model identity associated with each individual execution.

---

## 3. Database Ownership

The database responsibilities are divided as follows:

### 3.1 MT5-Owned Permanent Tables

MT5 owns and manages the permanent database tables, including:

- `Opinions`
- `Trades`
- `Opinion_Trade`

These tables preserve the system's analytical opinions, simulated or live trade records, and relationships between opinions and trades.

### 3.2 Python-Owned Temporary Debate Data

Python manages the temporary `Debate` data used during an active consultation.

The Debate data represents the complete record of the current debate and contains:

- General knowledge inserted before the debate starts.
- Debate messages.
- Speaker and role information.
- Actual model information for every individual role execution.
- LLM-SELQ requests and results.
- Debate sequence ordering.
- Relevant control and execution information.
- The final textual opinion.
- The final structured JSON, where applicable.
- The final debate result and completion information.

The Debate data is temporary and is prepared again for each new debate.

The Markdown debate archive is generated from the completed Debate data and is delivered to MT5 for permanent log storage.

The permanent database tables and temporary debate data have different responsibilities and should not be confused.

---

## 4. Database Initialization

The `LLM-TABLES-INIT` command initializes the required database tables.

The initialization process must ensure that the required tables and their expected schemas exist.

The permanent tables include:

### 4.1 Opinions

Stores the opinions produced by the system.

An opinion may be:

- A simple opinion intended for Hassan Agha.
- A final analytical opinion produced by the MADS/CRITIC process.

Both types are stored in the same `Opinions` table.

The system must distinguish between these opinion types. The exact column name and final set of values must be defined in the database schema.

For example, `opinion_type` with values such as `SIMPLE` and `MADS_FINAL` is a possible design.

This distinction is important because LLM-SELQ must retrieve only analytical opinions relevant to future debates. Simple opinions must not be included in the analytical debate history.

### 4.2 Trades

Stores trade records.

During historical experiments, these records represent simulated trades, not real broker orders.

### 4.3 Opinion_Trade

Stores the relationship between opinions and trades.

The relationship is many-to-many:

- One opinion may be associated with multiple trades.
- One trade may be associated with multiple opinions.

This relationship allows the experiment to evaluate which opinions contributed to each simulated trade.

---

## 5. Historical Market Data Selection

MT5 reads the required historical market data from the available database tables.

The initial workflow uses:

- H1 data.
- H6 data.
- SmallBoxes data.

The system selects the relevant historical candle and prepares the required market context for the LLM consultation.

The H1 candle is particularly important because it provides the reference point used to associate analytical opinions with historical market conditions.

Every final analytical opinion must be associated with its corresponding H1 `candle_reference`.

---

## 6. LLM-SELQ — Previous Analytical Opinion Retrieval

Before or during a debate, the system may need to retrieve previous analytical opinions related to the current market context.

This operation is called `LLM-SELQ`.

Its purpose is to provide relevant historical analytical opinions to the participating LLM roles.

### 6.1 Retrieval Rules

LLM-SELQ must:

- Search the permanent `Opinions` table.
- Use the relevant H1 `candle_reference` as the reference for retrieval.
- Retrieve only analytical opinions, such as final MADS/CRITIC opinions.
- Exclude simple opinions intended for Hassan Agha.
- Retrieve the textual opinion only.

LLM-SELQ must not retrieve the structured JSON trading data.

The structured JSON is intended for downstream processing and is not part of the analytical history supplied through LLM-SELQ.

### 6.2 Debate Integration

Relevant roles may request previous opinions when they need historical analytical context.

The request and its result must both be recorded in the Debate data.

The record must make it possible to determine which information was retrieved and made available during the debate.

Where the retrieval is associated with a particular role execution, that execution and its actual model identity must remain traceable.

---

## 7. Debate Workflow

The debate is conducted through multiple roles.

The initial roles include:

- Buyer
- Seller
- Critic

Each role contributes its own analysis and may challenge or improve the reasoning of the other roles.

The workflow is not limited to one fixed model per role.

Different models may be used for different sequences, including different models for successive Critic responses.

### 7.1 Debate Preparation

Before a new debate begins, the Python Gateway must prepare the temporary Debate data.

The preparation sequence is:

1. Clear the previous temporary Debate data.
2. Insert the general knowledge required for the new debate.
3. Complete the necessary debate initialization.
4. Send the debate instruction to the Orchestrator.
5. Begin the debate sequence.

The general knowledge must therefore be part of the Debate record and available for inclusion in the final Markdown archive.

Clearing the temporary Debate data must not delete or affect previously generated Markdown archives stored by MT5.

### 7.2 Sequence Information

Every individual debate sequence or role execution must record:

- Sequence number.
- Speaker or role.
- Actual model name used.
- Message content.
- Relevant request or response information.
- Relevant execution information.

The model name must be recorded for every individual sequence.

It is not sufficient to record only one model name for the entire debate or one model name for each role.

For example, if the Critic is executed twice using two different models, both executions must have their own model identities in the Debate data.

The same rule applies to Buyer, Seller, and any additional roles introduced in the future.

The actual model identity must be preserved rather than relying only on a configured role assignment. If the provider returns a specific model identifier, that identifier should be recorded.

### 7.3 Final Critic Output

The Critic is responsible for producing the complete final output of the debate.

The final output consists of:

1. A comprehensive textual analytical opinion.
2. A corresponding structured JSON representation of the trading decision.

Both outputs must represent the same final decision and must be delivered to the Orchestrator.

The Orchestrator is responsible for coordinating this process and ensuring that both outputs are received and stored together.

The implementation method used to obtain these two outputs is left to the Orchestrator. The workflow does not prescribe whether this requires multiple Critic interactions or a single coordinated request.

The actual model used for each Critic execution involved in producing the final output must be recorded separately.

Both final outputs must also be recorded in the Debate data as part of the completed debate record.

---

## 8. Final Opinion and Structured JSON

When the Critic completes its final decision, the system must have both the textual opinion and the structured JSON.

The JSON must support independent BUY and SELL scenarios.

### 8.1 BUY Section

The BUY section must contain:

- Entry Price.
- Stop Loss 1.
- Stop Loss 2.
- Stop Loss 3.
- Take Profit 1.
- Take Profit 2.
- Take Profit 3.

### 8.2 SELL Section

The SELL section must contain:

- Entry Price.
- Stop Loss 1.
- Stop Loss 2.
- Stop Loss 3.
- Take Profit 1.
- Take Profit 2.
- Take Profit 3.

### 8.3 Empty Sections

The BUY and SELL sections are independent.

If the Critic does not propose a BUY scenario, the BUY section must remain empty.

If the Critic does not propose a SELL scenario, the SELL section must remain empty.

Both sections may be populated when the Critic considers both scenarios valid.

The system must not invent missing prices or automatically fill an empty section.

### 8.4 Additional Critic Fields

The structured JSON must also contain:

- Critic Opinion.
- Critic Reason.

These fields provide the final decision and the reasoning behind it in a structured form.

The exact JSON field names, data types, and validation rules must be defined in the final JSON contract before implementation.

### 8.5 Saving the Final Opinion

The final textual opinion and its corresponding JSON must be stored in the same record in the `Opinions` table.

The record must also contain the required opinion type and H1 `candle_reference`.

LLM-SELQ retrieves the textual opinion only. The JSON remains available for structured processing by MT5 and the historical simulation engine.

The final textual opinion and JSON must also be included in the completed Debate data so that the Markdown archive can represent the complete final result.

---

## 9. Debate Archive and MT5 Log Storage

The completed Debate data is the authoritative record of the debate.

After a debate is completed and all relevant information has been recorded, the Python Gateway must generate a readable Markdown representation of the debate.

This Markdown report is then delivered to MT5 as part of the response to the original debate request.

MT5 is responsible for maintaining the accumulated debate logs in its dedicated debate log folder.

### 9.1 Archive Purpose

The Markdown report is a human-readable representation of the completed debate.

It is not a replacement for the complete Debate data.

The Debate data retains the full technical and operational details, while the Markdown report presents the meaningful debate content in an organized and readable format.

### 9.2 Archive Content

The Markdown report must contain:

- Debate title and identification.
- Relevant general knowledge provided before the debate.
- Sequence order.
- Speaker or role for every execution.
- Actual model name for every execution.
- Message content.
- Relevant LLM-SELQ requests and retrieved results.
- Important transitions between roles.
- Final textual opinion.
- Final structured JSON.
- Relevant debate completion information.

The report must make it clear which model is responsible for each message.

This is particularly important when different models are used for successive executions of the same role.

For example:

```markdown
## Debate Sequence

### Sequence 1
- Role: Buyer
- Model: Model A
- Content:
  ...

### Sequence 2
- Role: Seller
- Model: Model B
- Content:
  ...

### Sequence 3
- Role: Critic — First Review
- Model: Model A
- Content:
  ...

### Sequence 4
- Role: Critic — Second Review
- Model: Model C
- Content:
  ...

### Final Opinion
- Role: Critic
- Model: Model C
- Content:
  ...

### Structured JSON
...
```

The example is illustrative. Actual role names, sequence numbers, and model identities must come from the recorded Debate data.

### 9.3 Archive Formatting

The Markdown report should be organized using:

- A clear title.
- Appropriate section headings.
- Tables where useful.
- Readable paragraphs.
- Clearly separated debate sequences.
- Explicit role and model identification for every individual execution.

Unnecessary technical control information may be omitted or summarized, provided that the meaningful debate history remains understandable.

### 9.4 Delivery to MT5

After generating the Markdown report, the Python Gateway must include it in the response to the original debate request.

The response delivered to MT5 must provide:

- The final debate result.
- The final textual opinion and structured JSON, as required by the response contract.
- The completed Markdown debate report.

MT5 must receive the Markdown report and store it in its dedicated debate log folder.

The Markdown report must not be treated as a Cabin-only output. Delivery to MT5 is an explicit part of the workflow.

### 9.5 Accumulated Log Storage and File Rotation

MT5 must maintain an accumulated history of completed debate reports in its debate log folder.

Each newly received Markdown report must be appended to the accumulated debate logs.

The storage mechanism must preserve previous debate reports and must not overwrite earlier reports when a new debate is completed.

Each accumulated log file must be limited to a maximum size of 5 MB.

When appending a new report would exceed the 5 MB limit, MT5 must create a new log file and continue accumulating reports there.

This ensures that:

- Previous debate reports remain available.
- New debate reports are added to the archive.
- Log files remain within the defined size limit.
- The history of debates is preserved across multiple consultations.

The temporary Debate data may be cleared for the next debate without affecting the accumulated Markdown logs maintained by MT5.

---

## 10. Trade Tracking

Trade tracking has two distinct operating modes:

1. Live Trading.
2. Historical Simulation.

These modes must remain separate because they have different execution requirements.

### 10.1 Live Trading

In live trading mode, trades may be executed through the normal MT5 order execution mechanism.

Actual broker orders and positions must be managed according to the live trading workflow.

### 10.2 Historical Simulation — Simulated Trades Only

Historical experiments operate on past market data.

It is not possible to execute real broker trades on historical candles as though the market were still at that time.

Therefore, all trades generated during the historical experiment must be simulated (paper trades).

The system must not send real trading orders to the broker during historical simulation.

Instead, MT5 creates simulated trade records and manages their lifecycle using historical price data.

The simulated trade engine must evaluate historical price movement to determine whether:

- The proposed entry price is reached.
- A Stop Loss level is reached.
- A Take Profit level is reached.
- The trade remains open.
- The trade is closed and its result can be calculated.

The simulation engine must use the historical price sequence and must not assume that a trade was executed merely because an opinion proposed it.

The rules for entry activation, SL/TP evaluation, and cases where multiple levels may be reached within the same candle must be defined in the simulation execution logic.

### 10.3 Trades Table

Every simulated trade must be recorded in the permanent `Trades` table.

The table must preserve the information required to reconstruct and evaluate the trade, including:

- Trade identification.
- Trade direction.
- Entry information.
- Stop Loss levels.
- Take Profit levels.
- Trade status.
- Opening and closing information.
- Final result.

The exact database schema must be defined in the database design.

The system must be able to distinguish simulated trades from live trades.

### 10.4 Opinion_Trade Relationship

Whenever a simulated trade is generated from one or more analytical opinions, the corresponding relationship must be recorded in `Opinion_Trade`.

This relationship is essential for evaluating the performance of the opinions.

It must remain possible to determine:

- Which opinion generated or contributed to a trade.
- Which trades are associated with a particular opinion.
- How multiple opinions contributed to the same trade.

### 10.5 Trade Log Folder

The system must also maintain a dedicated `trade` log folder.

This folder stores trade-related execution and simulation logs.

The logs should make it possible to inspect the lifecycle of simulated trades, including:

- Trade creation.
- Entry activation.
- Price updates relevant to the trade.
- Stop Loss and Take Profit events.
- Trade closure.
- Final trade result.

The three components have separate responsibilities:

| Component | Responsibility |
|---|---|
| `Trades` table | Permanent trade records and results |
| `Opinion_Trade` table | Relationship between opinions and trades |
| `trade` log folder | Detailed trade lifecycle and simulation logs |

The database tables are the structured records of the experiment. The log folder provides additional execution details for debugging and analysis.

### 10.6 Separation from Real Trading

Historical simulation must never accidentally trigger live broker orders.

The simulation mode must use a separate execution path from live trading.

This separation is a fundamental safety and experimental requirement.

---

## 11. Six-Month Historical Experiment

The historical experiment is intended to evaluate the practical performance of the LLM consultation system over approximately six months of historical market data.

The experiment must not merely generate debates and collect opinions.

It must convert the final structured decisions into simulated trades and evaluate their results mechanically.

### 11.1 Experiment Workflow

The general workflow is:

1. Select the historical market context.
2. Prepare the temporary Debate data by clearing the previous debate and inserting the required general knowledge.
3. Initiate the LLM debate.
4. Retrieve relevant previous analytical opinions when necessary.
5. Complete the Buyer/Seller/Critic debate.
6. Record every individual role execution, including its actual model identity.
7. Generate the final textual opinion and structured JSON through the Critic.
8. Save the final opinion and JSON in the `Opinions` table.
9. Record the completed debate result in the Debate data.
10. Generate the Markdown debate report.
11. Return the final result and Markdown report to MT5.
12. Append the report to the accumulated MT5 debate logs.
13. Interpret the structured JSON as simulated trade scenarios.
14. Create the corresponding records in `Trades`.
15. Record the relationships in `Opinion_Trade`.
16. Advance simulated trades using historical market prices.
17. Record trade events in the `trade` log folder.
18. Evaluate the resulting trading performance.

The process must be repeatable and sufficiently documented to allow comparison between different experiment configurations.

### 11.2 No Manual Trade Decisions

The human operator must not manually decide whether each opinion should become a trade during the experiment.

Doing so would introduce subjective intervention and distort the evaluation of the LLM system.

The structured Critic output must be processed according to predefined simulation rules.

The simulation engine, rather than a human decision at each step, determines how the proposed trade scenarios are evaluated.

### 11.3 Human Role

The human operator contributes to improving the system indirectly by:

- Improving role definitions.
- Improving prompts.
- Providing relevant trading and chart-analysis knowledge.
- Evaluating the quality of LLM reasoning.
- Comparing models and model combinations.
- Identifying weak reasoning patterns.
- Refining the debate workflow.

Changes to roles, prompts, knowledge, and model assignments must be recorded so that their effects can be evaluated.

---

## 12. Evaluation Criteria

The experiment must evaluate two main dimensions.

### 12.1 Reasoning Quality

The quality of the debate and its final analytical output.

Relevant evaluation questions include:

- Is the analysis logically consistent?
- Does the model understand the market context?
- Are BUY and SELL scenarios justified?
- Are the proposed price levels coherent?
- Does the Critic identify weaknesses in the Buyer and Seller arguments?
- Does the final opinion follow logically from the debate?
- Are the conclusions consistent with relevant historical information?
- Which model produces stronger arguments in a given role?
- Which model identifies weaknesses in other roles more effectively?
- Does a model's reasoning quality change between initial analysis, review, and final decision stages?

The Markdown debate archives provide a useful source for reviewing these aspects.

### 12.2 Trading Performance

The practical performance of the generated decisions when converted into simulated trades.

Relevant evaluation metrics may include:

- Number of simulated trades.
- Winning and losing trades.
- Win rate.
- Profit and loss.
- Risk/reward performance.
- Maximum drawdown.
- Performance by BUY and SELL direction.
- Performance by model.
- Performance by role and prompt configuration.

The experiment must preserve enough information to associate trading results with the opinions and debate configurations that produced them.

### 12.3 Model and Configuration Comparison

The system should make it possible to compare:

- Different LLM models.
- Different model combinations.
- Different models performing the same role.
- Different models performing different stages of the same role.
- Different role definitions.
- Different prompts.
- Different knowledge configurations.

Model comparison must use the actual model identity recorded for each individual execution, not merely the configured model name for a role.

For example, it must be possible to compare two different models used as Critic in successive review stages.

The comparison should consider both the quality of each model's reasoning and the resulting final trading decisions.

A model that produces convincing debate messages is not necessarily a model that generates profitable trading decisions.

Both dimensions must be evaluated independently.

---

## 13. Design Principles

The following principles govern the implementation:

1. MT5 owns the permanent database tables.
2. Python manages the temporary Debate data and LLM communication.
3. The temporary Debate data is cleared before each new debate.
4. Required general knowledge is inserted into the Debate data before the debate starts.
5. Every debate interaction is recorded in its correct sequence.
6. Every individual role execution records its actual model identity.
7. Different executions of the same role may use different models and must remain distinguishable.
8. The Critic is responsible for producing both the final textual opinion and structured JSON.
9. Both final outputs are saved in the same `Opinions` record.
10. The completed final result is also preserved in the Debate data.
11. LLM-SELQ retrieves analytical textual opinions only.
12. Simple opinions must not be included in analytical debate retrieval.
13. The complete Debate data remains the authoritative record of the current debate.
14. A readable Markdown report is generated after the debate is completed.
15. The Markdown report includes the actual model name for every individual role execution.
16. The Markdown report is delivered to MT5 as part of the debate response.
17. MT5 maintains accumulated Markdown debate logs and applies the 5 MB file rotation limit.
18. Clearing temporary Debate data must not affect previously accumulated MT5 debate logs.
19. Historical experiments use simulated trades only.
20. Historical simulation must never send real broker orders.
21. `Trades`, `Opinion_Trade`, and the `trade` log folder have distinct responsibilities.
22. Trade results must be mechanically determined using historical market data and predefined simulation rules.
23. Human intervention must not replace the automated trading decision process during the experiment.
24. Changes to models, roles, prompts, and knowledge must be traceable.
25. The experiment must evaluate both reasoning quality and trading performance, including comparisons between individual models.

---

## 14. Implementation Order

The implementation should follow this general order:

1. Finalize the permanent database schema for `Opinions`, `Trades`, and `Opinion_Trade`.
2. Define how opinion types are identified.
3. Finalize the structured Critic JSON contract.
4. Implement and verify LLM-SELQ retrieval rules.
5. Define the temporary Debate preparation and clearing procedure.
6. Implement insertion of general knowledge into the Debate data.
7. Complete the Buyer/Seller/Critic debate workflow.
8. Ensure that every individual role execution records its actual model identity.
9. Implement final Critic output coordination for textual opinion and JSON.
10. Implement final opinion and JSON persistence.
11. Ensure that the final result is recorded in the Debate data.
12. Implement Markdown debate report generation, including per-sequence model identities.
13. Implement delivery of the Markdown report to MT5 as part of the debate response.
14. Implement MT5 accumulated debate log storage and 5 MB file rotation.
15. Implement the historical simulated trade engine.
16. Implement trade-to-opinion relationship recording.
17. Implement the `trade` log folder and lifecycle logging.
18. Verify strict separation between historical simulation and live order execution.
19. Run the six-month historical experiment.
20. Evaluate reasoning quality and simulated trading performance.
21. Compare individual models, model combinations, prompts, roles, and configurations.
22. Refine the system based on documented experiment results.

---

## 15. Final Objective

The ultimate objective is to build a repeatable LLM-based trading consultation and evaluation system.

The system must be able to:

- Analyze historical market conditions.
- Prepare and conduct structured multi-role debates.
- Learn from relevant previous analytical opinions.
- Preserve the complete sequence of debate interactions.
- Identify the actual model responsible for every individual role execution.
- Produce a final textual opinion and structured trading JSON.
- Generate readable Markdown reports containing the complete meaningful debate history and per-sequence model identities.
- Deliver those reports to MT5 and maintain an accumulated debate log archive.
- Convert proposed decisions into simulated historical trades.
- Preserve the relationship between opinions and trades.
- Record detailed trade lifecycle logs.
- Evaluate the quality of reasoning and actual simulated trading outcomes.
- Compare different models and configurations over a consistent historical experiment.

The six-month experiment should provide evidence about whether the LLM-based consultation process can generate consistently useful trading decisions.

It should also provide evidence about which individual models reason more effectively, including when they perform the same role or different stages of a debate.

The final assessment must be based on recorded reasoning and mechanically evaluated simulated trading results, not subjective impressions alone.
