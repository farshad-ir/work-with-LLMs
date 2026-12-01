# LLM Trading Consultation — Workflow

## 1. Purpose

This document describes the workflow for an LLM-based trading consultation system integrated with MetaTrader 5 (MT5), Python, and the Cabin communication layer.

The system has two main objectives:

1. Generate structured trading opinions through a multi-role LLM debate.
2. Evaluate the quality and practical performance of those opinions through historical simulation.

The historical experiment must be capable of evaluating trading decisions mechanically, without requiring a human to decide whether each generated opinion should become a trade.

The experiment should help us evaluate both the quality of LLM reasoning and the trading performance of the resulting decisions.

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

### 2.2 Python Gateway

The Python Gateway is responsible for:

- Receiving requests from MT5.
- Coordinating communication with LLM providers.
- Managing the debate sequence.
- Sending messages to the appropriate LLM roles.
- Retrieving previous analytical opinions through LLM-SELQ.
- Collecting the final Critic response.
- Saving the final opinion and its structured JSON representation.
- Maintaining the temporary Debate data.
- Producing a readable Markdown archive of completed debates.

### 2.3 Cabin

Cabin provides the communication interface between the user and the system.

It is responsible for:

- Receiving commands and requests.
- Delivering responses and generated files.
- Returning the final opinion and debate archive to the requester.
- Providing access to relevant experiment outputs.

### 2.4 LLM Providers

Different LLM models may be assigned to different roles.

The model assigned to a role is not necessarily fixed. Model selection must remain configurable so that we can evaluate different models and combinations.

The actual model used must be recorded for every individual debate sequence.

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

The Debate data contains the complete sequence of interactions, including:

- Debate messages.
- Speaker and role information.
- Model information.
- LLM-SELQ requests and results.
- Debate sequence ordering.
- Relevant control and execution information.

The permanent database and the temporary debate data have different responsibilities and should not be confused.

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

This allows us to reconstruct what information was available to each role during the debate.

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

### 7.1 Sequence Information

Every debate sequence must record:

- Sequence number.
- Speaker or role.
- Model name.
- Message content.
- Relevant request or response information.

The model name must be recorded for every individual sequence.

It is not sufficient to record only one model name for the entire debate because the model assigned to a role may change during the debate.

### 7.2 Final Critic Decision

The final Critic response is responsible for producing:

1. A textual analytical opinion.
2. A structured JSON representation of the trading decision.

Both outputs must be saved together in the same `Opinions` record.

The textual opinion is used for human-readable analysis and future LLM-SELQ retrieval.

The JSON is used for structured processing and historical trade simulation.

---

## 8. Final Opinion and Structured JSON

When the Critic reaches its final decision, it must produce both the textual opinion and the structured JSON.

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

---

## 9. Debate Archive

The complete Debate data must remain available as the authoritative record of the debate.

After a debate is completed, the system must generate a readable Markdown archive.

### 9.1 Archive Purpose

The Markdown file is a human-readable representation of the debate.

It is not a replacement for the complete Debate data.

The permanent Debate data retains the full technical and operational details, while the Markdown archive presents the meaningful debate content in an organized format.

### 9.2 Archive Content

The Markdown archive should contain:

- Debate title and identification.
- Sequence order.
- Speaker or role.
- Model name for every sequence.
- Message content.
- Relevant LLM-SELQ requests and retrieved results.
- Important transitions between roles.

The archive should make it clear which model is speaking at every stage.

For example:

"Critic is now speaking, using Model X."

This is particularly important when different models are used for successive sequences of the same role.

### 9.3 Archive Formatting

The Markdown file should be organized using:

- A clear title.
- Appropriate section headings.
- Tables where useful.
- Readable paragraphs.
- Clearly separated debate sequences.

Unnecessary technical control information may be omitted or summarized, provided that the meaningful debate history remains understandable.

### 9.4 File Storage and Rotation

The Markdown archives must be stored in the `debate` folder.

Each archive file must be limited to a maximum size of 5 MB.

When the current file reaches the size limit, a new archive file must be created.

The completed Markdown archive must be returned to Cabin as part of the debate result.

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

Therefore, **all trades generated during the historical experiment must be simulated (paper trades).**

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
2. Initiate the LLM debate.
3. Retrieve relevant previous analytical opinions when necessary.
4. Complete the Buyer/Seller/Critic debate.
5. Generate the final textual opinion and structured JSON.
6. Save the final opinion and JSON in the `Opinions` table.
7. Interpret the structured JSON as simulated trade scenarios.
8. Create the corresponding records in `Trades`.
9. Record the relationships in `Opinion_Trade`.
10. Advance simulated trades using historical market prices.
11. Record trade events in the `trade` log folder.
12. Evaluate the resulting trading performance.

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
- Different role definitions.
- Different prompts.
- Different knowledge configurations.

This comparison must consider both reasoning quality and simulated trading performance.

A model that produces convincing debate messages is not necessarily a model that generates profitable trading decisions.

Both dimensions must be evaluated independently.

---

## 13. Design Principles

The following principles govern the implementation:

1. MT5 owns the permanent database tables.
2. Python manages the temporary Debate data and LLM communication.
3. The final Critic response produces both textual opinion and structured JSON.
4. Both outputs are saved in the same `Opinions` record.
5. LLM-SELQ retrieves analytical textual opinions only.
6. Simple opinions must not be included in analytical debate retrieval.
7. Every debate sequence must record its actual model name.
8. The complete Debate data remains the authoritative debate record.
9. Markdown archives provide a readable representation of completed debates.
10. Historical experiments use simulated trades only.
11. Historical simulation must never send real broker orders.
12. `Trades`, `Opinion_Trade`, and the `trade` log folder have distinct responsibilities.
13. Trade results must be mechanically determined using historical market data and predefined simulation rules.
14. Human intervention must not replace the automated trading decision process during the experiment.
15. Changes to models, roles, prompts, and knowledge must be traceable.
16. The experiment must evaluate both reasoning quality and trading performance.

---

## 14. Implementation Order

The implementation should follow this general order:

1. Finalize the permanent database schema for `Opinions`, `Trades`, and `Opinion_Trade`.
2. Define how opinion types are identified.
3. Finalize the structured Critic JSON contract.
4. Implement and verify LLM-SELQ retrieval rules.
5. Complete the Buyer/Seller/Critic debate workflow.
6. Ensure that each debate sequence records its model name.
7. Implement final opinion and JSON persistence.
8. Implement Markdown debate archive generation and file rotation.
9. Implement the historical simulated trade engine.
10. Implement trade-to-opinion relationship recording.
11. Implement the `trade` log folder and lifecycle logging.
12. Verify strict separation between historical simulation and live order execution.
13. Run the six-month historical experiment.
14. Evaluate reasoning quality and simulated trading performance.
15. Compare models, prompts, roles, and configurations.
16. Refine the system based on documented experiment results.

---

## 15. Final Objective

The ultimate objective is to build a repeatable LLM-based trading consultation and evaluation system.

The system must be able to:

- Analyze historical market conditions.
- Conduct structured multi-role debates.
- Learn from relevant previous analytical opinions.
- Produce a final textual opinion and structured trading JSON.
- Convert proposed decisions into simulated historical trades.
- Preserve the relationship between opinions and trades.
- Record detailed trade lifecycle logs.
- Evaluate the quality of reasoning and actual simulated trading outcomes.
- Compare different models and configurations over a consistent historical experiment.

The six-month experiment should provide evidence about whether the LLM-based consultation process can generate consistently useful trading decisions.

The final assessment must be based on recorded reasoning and mechanically evaluated simulated trading results, not subjective impressions alone.
