# LLM Trading Consultation — Workflow

## 1. Architecture

Four components work together:

| Component | Responsibility |
|---|---|
| MT5 Expert | Market data, permanent database tables, trade detection, and mechanical trade processing |
| Python Gateway | LLM orchestration, command execution, debate management, and debate archiving |
| Cabin | User interface and conversation management |
| LLM | Market analysis, debate, reasoning, and final opinions |

**Data ownership:**

- MT5 owns the permanent database tables.
- Python owns the temporary debate table and generates readable Markdown debate archives.
- Cabin manages user interaction and receives consultation results and debate archive files.
- LLMs generate analysis and opinions but do not directly modify permanent database tables.

## 2. Database Initialization

Cabin sends:

`LLM-TABLES-INIT`

MT5 Expert:

- Drops and recreates the permanent LLM-related tables.
- Creates empty tables.
- Does not insert any records.

This operation must not affect the existing H1, H6, and SmallBoxes market tables.

Permanent tables:

- `opinions`
- `trades`
- `opinion_trade`

Additional columns may be introduced when required by the implementation.

## 3. Market Data Selection

Cabin starts an LLM consultation through Python.

The LLM can request market data at any point by issuing:

```json
{
  "command": "SELECT",
  "select": 20
}
```

Python retrieves the latest N records from each market table:

- H1
- H6
- SmallBoxes

The three datasets are returned to the LLM.

The LLM may issue SELECT repeatedly and change N during the conversation.

SELECT is temporary. It does not create a permanent opinion record.

The market data retrieved through SELECT can be used by Buyer, Seller, and Critic during their analysis.

## 4. Debate Management

Python maintains a temporary SQLite table named `debate`.

- The table belongs to Python.
- It is cleared whenever a new debate starts.
- All relevant user and LLM messages are recorded in sequence.
- Requests to LLM-SELQ and the corresponding tool results are recorded.
- The conversation history is provided to the LLM when processing subsequent messages.

### 4.1 Debate Roles

The consultation follows three perspectives:

1. **Buyer:** Develops and explains the buy scenario, including entry, stop-loss, invalidation, and supporting evidence.
2. **Seller:** Develops and explains the sell scenario independently.
3. **Critic:** Challenges both arguments, identifies contradictions, evaluates supporting evidence, and asks questions.

Buyer and Seller respond to the challenges. Multiple discussion rounds are allowed.

The LLM may request additional market data through SELECT throughout the debate.

### 4.2 Model Identification

The model used for every debate message must be recorded.

This is essential because:

- Different roles may use different models.
- The same role may use different models in different sequences.
- Critic may use one model in an earlier round and another model in a later round.

The model name must therefore be associated with every individual sequence, not merely recorded once at the beginning of the debate.

### 4.3 Previous Opinions Through LLM-SELQ

LLM-SELQ can retrieve previous analytical opinions from the permanent `opinions` table.

- Opinions are associated with their H1 candle reference.
- Roles can request previous opinions using `candle_reference`.
- Retrieved analytical opinions are made available to the requesting role.
- Requests and returned results are recorded in the debate history.

**Important restriction:**

The structured JSON intended for MT5 and the simple user-facing opinion must not be used as historical analytical input by LLM-SELQ.

LLM-SELQ retrieves the appropriate analytical opinion text only.

## 5. Final Opinion Registration

When a debate reaches its conclusion, Critic produces the final result.

The final result consists of two related outputs:

1. A human-readable analytical opinion.
2. A structured JSON representation of the final trading proposal.

Both outputs must be stored together in the same permanent `opinions` record.

Python adds the system-generated metadata and sends the record to MT5 for permanent storage.

### 5.1 Analytical Opinion

The analytical opinion contains the final reasoning and conclusion of the debate.

It is stored in the text `opinion` column.

This is the version that can be retrieved by LLM-SELQ for subsequent analytical debates.

### 5.2 Structured JSON

Critic must also complete the structured JSON when producing the final opinion.

The JSON contains two independent sections:

- `BUY`
- `SELL`

Each section can contain:

- Entry price.
- Stop-loss level 1.
- Stop-loss level 2.
- Stop-loss level 3.
- Take-profit level 1.
- Take-profit level 2.
- Take-profit level 3.

If a BUY or SELL proposal is not available, its corresponding section remains empty.

The JSON also contains:

- `critic_opinion`: A simplified version of Critic's opinion.
- `critic_reason`: The reason supporting Critic's simplified opinion.

The exact JSON field names, data types, and validation rules must be finalized in the JSON contract specification.

### 5.3 Separation of Analytical and Simple Opinions

The permanent `opinions` table may contain different kinds of opinions.

Two logical categories must be distinguishable:

- **Analytical final opinions:** Results of the MADS debate, intended for subsequent analytical retrieval by LLM-SELQ.
- **Simple opinions:** Simplified opinions intended for Hassan Agha and straightforward presentation.

Both categories can be stored in the same permanent table.

However, LLM-SELQ must retrieve only analytical final opinions. Simple opinions must never be included in subsequent debates.

A reliable opinion-type discriminator and corresponding retrieval filter must be implemented. The exact column name and stored values are part of the database contract to be finalized.

### 5.4 Opinion Registration Rules

The number of final opinions is unrestricted where the consultation workflow permits multiple independent opinions:

- Zero opinions.
- One opinion.
- Two opinions.
- Three or more opinions.

Each opinion receives its own unique `opinion_id`.

The permanent `opinions` table initially contains:

- `opinion_id`
- `created_at`
- `symbol`
- `timeframe`
- `candle_reference`
- `box_reference`
- `model`
- `opinion`
- `select`

Additional fields are required for the structured JSON and opinion-type distinction.

The exact schema must be synchronized between MT5 and Python.

## 6. Debate Markdown Archive

The temporary `debate` table remains the detailed source of the debate history.

In addition, Python must generate a readable Markdown representation of the debate.

The Markdown file is returned as part of the debate result and stored in a dedicated `debate` folder.

### 6.1 Purpose

The Markdown archive is intended for human review and long-term evaluation.

It must make it possible to:

- Read the complete reasoning sequence without unnecessary technical details.
- Compare Buyer and Seller arguments.
- Evaluate Critic's challenges and conclusions.
- Review requests made to LLM-SELQ and the returned information.
- Identify which model produced each argument.
- Compare the reasoning quality of different models over time.

### 6.2 Markdown Formatting

The raw debate history must be transformed into a readable document.

The conversion should:

- Preserve the chronological order of all relevant sequences.
- Remove or summarize unnecessary technical and control-related fields.
- Organize content using headings, tables, and paragraphs.
- Retain the meaningful content of each role's messages.
- Present relevant LLM-SELQ requests and results in a readable form.
- Clearly identify the speaker and role in every sequence.
- Include the exact model name used in every sequence.

For example:

> Critic is now speaking, using Model X.

The model name must not be recorded only once at the beginning. Different sequences may use different models, including different Critic models during the same debate.

The Markdown file is a readable representation. It must not replace or modify the original debate records.

### 6.3 File Storage and Rotation

- Markdown archives are stored in the dedicated `debate` folder.
- Each archive file has a maximum target size of 5 MB.
- When the current file reaches the 5 MB limit, a new archive file is created.
- Subsequent debate archives are written to the new file.
- File rotation follows the general logging and archive-management approach used by the system.

The exact archive naming convention must be defined during implementation.

## 7. Trade Tracking

On every Tick, the MT5 Expert executes a trade-monitoring method.

It identifies:

- Newly opened trades.
- Closed trades.

Trade identification uses trade tickets, not just changes in the number of open positions.

The Expert sends OPEN and CLOSE events to Python.

Python coordinates the corresponding database operations through the MT5 interface:

- New trades are inserted into `trades`.
- Closed trades update their existing records with closing information and results.

Trade monitoring and recording are automatic.

This section describes the regular MT5 trade-tracking workflow. Historical simulation must use its own mechanical execution and outcome-recording process, as described in Section 9.

## 8. Opinion–Trade Relationship

Opinions and trades have a Many-to-Many relationship.

The junction table is:

`opinion_trade`

It connects:

- One opinion to multiple trades.
- One trade to multiple opinions.

Each relationship uses `opinion_id` and `trade_id`.

The exact rule for assigning opinions to trades must be defined separately.

Associations must not be guessed from symbol or time alone.

## 9. Historical Experiment and Mechanical Trade Simulation

A separate historical experiment is required to evaluate the MADS debate system over an extended period, for example six months.

The purpose is to determine whether improved reasoning by the LLM roles can produce better trading results when their final outputs are processed through a consistent mechanical trading system.

### 9.1 Core Principle

The debate must produce an actionable and measurable output.

It is not sufficient for the LLMs to discuss the market or generate persuasive arguments.

At the end of each completed debate:

1. Critic produces the final analytical opinion.
2. Critic completes the structured JSON.
3. Both outputs are stored in the same `opinions` record.
4. The structured output is passed to the mechanical trade simulation.
5. The simulation processes the proposal according to predefined rules.
6. The trade outcome is recorded and associated with its originating opinion.

### 9.2 Mechanical Execution

Historical trading decisions must be processed mechanically.

- BUY and SELL proposals are evaluated according to the simulation rules.
- WAIT does not create a trade.
- Entry, Stop Loss, and Take Profit levels are taken from the structured output.
- Historical candles are processed in chronological order.
- Open simulated trades are monitored against subsequent historical price data.
- Stop Loss and Take Profit outcomes are recorded.
- Every simulated trade remains associated with its originating opinion.

The exact execution rules, including the treatment of candles that reach multiple relevant price levels, must be specified separately.

### 9.3 No Manual Trade Decisions During the Experiment

During the experiment, the human operator must not manually interpret individual opinions and make trading decisions in place of the system.

Otherwise, the results would not establish whether the debate system itself produces useful trading decisions.

The purpose is to evaluate the complete automated chain:

**LLM Debate → Critic Final Opinion → Structured JSON → Mechanical Simulation → Recorded Outcome**

Human involvement is directed toward improving the system, not manually deciding individual trades.

### 9.4 Human Role in System Improvement

The human operator improves the system through controlled changes such as:

- Teaching the roles general chart-reading and trading knowledge.
- Improving the definition and responsibilities of each role.
- Improving role prompts and reasoning instructions.
- Reviewing archived debates to identify strong and weak arguments.
- Comparing the performance of different models.
- Replacing models that consistently produce weak or unsuitable reasoning.
- Improving the knowledge available to each role.

Role definitions and some relevant settings are stored in MetaTrader files. These files must be reviewed and improved so that each role has a more precise and useful responsibility.

Changes to models, prompts, role definitions, and knowledge should be recorded so that later evaluations can identify which configuration was active at each stage of the experiment.

### 9.5 Evaluation Criteria

The experiment must evaluate two related but distinct dimensions.

**A. Reasoning quality**

- Logical consistency.
- Accuracy of market interpretation.
- Quality of Buyer and Seller arguments.
- Critic's ability to identify contradictions and weaknesses.
- Appropriate use of market data.
- Quality of LLM-SELQ requests.
- Quality of the final conclusion.

**B. Trading performance**

- Number of simulated trades.
- Winning and losing trades.
- Profit and loss.
- BUY and SELL performance.
- WAIT decisions.
- Stop Loss and Take Profit outcomes.
- Performance across different market conditions.

The final objective is to determine whether improvements in reasoning are accompanied by improvements in actual simulated trading results.

A model should not be selected merely because its arguments sound convincing. Its reasoning must be evaluated alongside measurable trading outcomes.

## 10. Design Principles

1. MT5 owns all permanent market, opinion, and trade tables.
2. Python owns the temporary debate table.
3. Python coordinates communication between Cabin, the LLM, and MT5.
4. SELECT retrieves market data without saving an opinion.
5. Debate history is temporary in its database form.
6. Readable Markdown debate archives are retained for later evaluation.
7. Only final opinions are stored permanently.
8. Analytical opinions and simple user-facing opinions must be distinguishable.
9. LLM-SELQ retrieves analytical opinions only.
10. Structured JSON is not used as historical analytical input by LLM-SELQ.
11. Trade tracking is automatic through the Expert.
12. Historical simulation uses predefined mechanical rules.
13. Opinions and trades remain independent records connected through a junction table.
14. Model identity is recorded for every debate sequence.
15. Human improvements to roles and prompts must not turn the experiment into manual trade decision-making.
16. Keep the core database small. Add optional analytical and performance fields only when they become necessary.

## 11. Implementation Order

1. Finalize command and communication contracts.
2. Finalize permanent MT5 table schemas, including structured JSON and opinion-type identification.
3. Implement `LLM-TABLES-INIT` and permanent MT5 tables.
4. Implement Python debate management.
5. Implement dynamic SELECT handling.
6. Implement previous analytical opinion retrieval through LLM-SELQ.
7. Implement final opinion and JSON generation.
8. Implement `SAVE-OPINION` and permanent registration.
9. Implement Markdown debate generation and file rotation.
10. Implement automatic trade event tracking.
11. Implement Opinion–Trade associations.
12. Implement historical mechanical trade simulation.
13. Improve role definitions, prompts, and model selection.
14. Run the extended experiment and evaluate reasoning quality against recorded trading outcomes.

---

## 12. Final Objective

The system must produce more than debate transcripts.

It must create a traceable chain connecting:

- Market data.
- Individual role arguments.
- Model identities.
- LLM-SELQ requests and results.
- Critic's final reasoning.
- Structured trading proposals.
- Simulated or recorded trades.
- Measurable trading outcomes.

The purpose of retaining both the detailed debate history and the mechanical trading results is to enable evidence-based evaluation.

After an extended experiment, we should be able to determine which models and role definitions are effective, which arguments are weak, whether improvements in reasoning lead to better trading decisions, and whether the complete system can achieve profitable results under the defined test conditions.
