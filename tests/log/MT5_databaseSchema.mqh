//+------------------------------------------------------------------+
//| MT5_databaseSchema.mqh                                           |
//| Central database schema catalog for MT5 Gateway                  |
//| JSON definitions compatible with Gateway MAKE command            |
//+------------------------------------------------------------------+
#ifndef MT5_DATABASE_SCHEMA_MQH
#define MT5_DATABASE_SCHEMA_MQH


class CMT5DatabaseSchema
{
public:

   //===============================================================
   // CONFIRMED: Extracted from HassanAgha Expert
   //===============================================================

   static const string H1_CANDLES_COLUMNS;
   static const string H1_CANDLES_UNIQUE;

   static const string H6_CANDLES_COLUMNS;
   static const string H6_CANDLES_UNIQUE;


   static const string SMALL_BOXES_COLUMNS;
   static const string SMALL_BOXES_UNIQUE;

   static const string SYSTEM_INSTRUCTIONS_COLUMNS;
   static const string SYSTEM_INSTRUCTIONS_UNIQUE;

   static const string SYSTEM_INSTRUCTIONS_INSERT;

   static const string TRANSLATION_GLOSSARY_COLUMNS;


   //===============================================================
   // DOCUMENTED: LLM-Trading-Consultation-Workflow.md
   //===============================================================

   static const string OPINIONS_COLUMNS;


   //===============================================================
   // PROVISIONAL: Schema requires future confirmation
   //===============================================================

   static const string TRADES_COLUMNS;
   static const string OPINION_TRADE_COLUMNS;
   static const string DEBATE_COLUMNS;
   static const string HUMAN_INTERVENTION_COLUMNS;


   //===============================================================
   // DOCUMENTED MINIMUM:
   // Historical-Simulation-and-LLM-Data-Isolation.md
   //===============================================================

   static const string SIMULATED_TRADES_COLUMNS;
};


//+------------------------------------------------------------------+
//| H1 Candles                                                       |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::H1_CANDLES_COLUMNS =
   "["
   "{\"name\":\"symbol\",\"type\":\"TEXT\"},"
   "{\"name\":\"time\",\"type\":\"TEXT\"},"
   "{\"name\":\"open\",\"type\":\"REAL\"},"
   "{\"name\":\"high\",\"type\":\"REAL\"},"
   "{\"name\":\"low\",\"type\":\"REAL\"},"
   "{\"name\":\"close\",\"type\":\"REAL\"},"
   "{\"name\":\"tick_volume\",\"type\":\"INTEGER\"},"
   "{\"name\":\"spread_points\",\"type\":\"INTEGER\"},"
   "{\"name\":\"river_center\",\"type\":\"REAL\"},"
   "{\"name\":\"river_width_pips\",\"type\":\"REAL\"},"
   "{\"name\":\"MABIF\",\"type\":\"TEXT\"}"
   "]";

const string CMT5DatabaseSchema::H1_CANDLES_UNIQUE =
   "["
   "{"
   "\"name\":\"H1_Candles_Symbol_Time_uq\","
   "\"columns\":[\"symbol\",\"time\"]"
   "}"
   "]";

//+------------------------------------------------------------------+
//| H6 Candles                                                       |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::H6_CANDLES_COLUMNS =
   "["
   "{\"name\":\"symbol\",\"type\":\"TEXT\"},"
   "{\"name\":\"time\",\"type\":\"TEXT\"},"
   "{\"name\":\"open\",\"type\":\"REAL\"},"
   "{\"name\":\"high\",\"type\":\"REAL\"},"
   "{\"name\":\"low\",\"type\":\"REAL\"},"
   "{\"name\":\"close\",\"type\":\"REAL\"},"
   "{\"name\":\"tick_volume\",\"type\":\"INTEGER\"},"
   "{\"name\":\"spread_points\",\"type\":\"INTEGER\"},"
   "{\"name\":\"river_center\",\"type\":\"REAL\"},"
   "{\"name\":\"river_width_pips\",\"type\":\"REAL\"},"
   "{\"name\":\"MABIF\",\"type\":\"TEXT\"}"
   "]";

const string CMT5DatabaseSchema::H6_CANDLES_UNIQUE =
   "["
   "{"
   "\"name\":\"H6_Candles_Symbol_Time_uq\","
   "\"columns\":[\"symbol\",\"time\"]"
   "}"
   "]";
//+------------------------------------------------------------------+
//| SmallBoxes                                                       |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::SMALL_BOXES_COLUMNS =
   "["
   "{\"name\":\"StartTime\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"EndTime\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"High\",\"type\":\"REAL\",\"not_null\":true},"
   "{\"name\":\"Low\",\"type\":\"REAL\",\"not_null\":true}"
   "]";


const string CMT5DatabaseSchema::SMALL_BOXES_UNIQUE =
   "["
   "{"
   "\"name\":\"SmallBoxes_EndTime_uq\","
   "\"columns\":[\"EndTime\"]"
   "}"
   "]";


//+------------------------------------------------------------------+
//| Opinions                                                         |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::OPINIONS_COLUMNS =
   "["
   "{\"name\":\"created_at\",\"type\":\"TEXT\"},"
   "{\"name\":\"symbol\",\"type\":\"TEXT\"},"
   "{\"name\":\"timeframe\",\"type\":\"TEXT\"},"
   "{\"name\":\"candle_reference\",\"type\":\"TEXT\"},"
   "{\"name\":\"box_reference\",\"type\":\"TEXT\"},"
   "{\"name\":\"model\",\"type\":\"TEXT\"},"
   "{\"name\":\"opinion\",\"type\":\"TEXT\"},"
   "{\"name\":\"opinion_type\",\"type\":\"TEXT\"},"
   "{\"name\":\"opinion_json\",\"type\":\"TEXT\"},"
   "{\"name\":\"select\",\"type\":\"INTEGER\"}"
   "]";


//+------------------------------------------------------------------+
//| Trades - PROVISIONAL                                             |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::TRADES_COLUMNS =
   "["
   "{\"name\":\"trade_id\",\"type\":\"INTEGER\"},"
   "{\"name\":\"ticket\",\"type\":\"INTEGER\",\"not_null\":true},"
   "{\"name\":\"symbol\",\"type\":\"TEXT\"},"
   "{\"name\":\"open_time\",\"type\":\"TEXT\"},"
   "{\"name\":\"open_price\",\"type\":\"REAL\"},"
   "{\"name\":\"close_time\",\"type\":\"TEXT\"},"
   "{\"name\":\"close_price\",\"type\":\"REAL\"},"
   "{\"name\":\"profit\",\"type\":\"REAL\"}"
   "]";


//+------------------------------------------------------------------+
//| Opinion - Trade relationship - PROVISIONAL                       |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::OPINION_TRADE_COLUMNS =
   "["
   "{\"name\":\"opinion_id\",\"type\":\"INTEGER\",\"not_null\":true},"
   "{\"name\":\"trade_id\",\"type\":\"INTEGER\",\"not_null\":true}"
   "]";


//+------------------------------------------------------------------+
//| Debate - PROVISIONAL                                             |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::DEBATE_COLUMNS =
   "["
   "{\"name\":\"sequence\",\"type\":\"INTEGER\",\"not_null\":true},"
   "{\"name\":\"role\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"event_type\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"tool_call_id\",\"type\":\"TEXT\"},"
   "{\"name\":\"content\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"model\",\"type\":\"TEXT\"},"
   "{\"name\":\"created_at\",\"type\":\"TEXT\"}"
   "]";


//+------------------------------------------------------------------+
//| Human Intervention - PROVISIONAL                                 |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::HUMAN_INTERVENTION_COLUMNS =
   "["
   "{\"name\":\"prompt\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"role\",\"type\":\"TEXT\"},"
   "{\"name\":\"trigger\",\"type\":\"TEXT\"},"
   "{\"name\":\"enabled\",\"type\":\"INTEGER\",\"not_null\":true}"
   "]";




//+------------------------------------------------------------------+
//| Simulated Trades - DOCUMENTED MINIMUM                            |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::SIMULATED_TRADES_COLUMNS =
   "["
   "{\"name\":\"ticket\",\"type\":\"INTEGER\"},"
   "{\"name\":\"open_price\",\"type\":\"REAL\"}"
   "]";



//+------------------------------------------------------------------+
//| Translation Glossary                                             |
//+------------------------------------------------------------------+

const string CMT5DatabaseSchema::TRANSLATION_GLOSSARY_COLUMNS =
   "["
   "{\"name\":\"source_term\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"persian_term\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"description\",\"type\":\"TEXT\"}"
   "]";



//+------------------------------------------------------------------+
//| System Instructions                                              |
//+------------------------------------------------------------------+
const string CMT5DatabaseSchema::SYSTEM_INSTRUCTIONS_COLUMNS =
   "["
   "{\"name\":\"name\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"instruction\",\"type\":\"TEXT\",\"not_null\":true},"
   "{\"name\":\"enabled\",\"type\":\"INTEGER\",\"not_null\":true}"
   "]";

const string CMT5DatabaseSchema::SYSTEM_INSTRUCTIONS_UNIQUE =
   "["
   "{"
   "\"name\":\"SystemInstructions_Name_uq\","
   "\"columns\":[\"name\"]"
   "}"
   "]";



const string CMT5DatabaseSchema::SYSTEM_INSTRUCTIONS_INSERT =
   "["

   "{\"name\":\"MADS_ROLE_HEADER\",\"instruction\":\"You are acting as {ROLE} in the MT5 Adversarial Deliberation System (MADS).\",\"enabled\":1},"

   "{\"name\":\"MADS_COMMON\",\"instruction\":\"Use the shared knowledge and the complete debate history provided to you.\\nYou may also use your general knowledge and reasoning. Distinguish market data from assumptions and general knowledge.\",\"enabled\":1},"

   "{\"name\":\"MADS_HUMAN_TRIGGER_HEADER\",\"instruction\":\"Additional guidance:\",\"enabled\":1},"

   "{\"name\":\"MADS_CONTROLLER_INSTRUCTION\",\"instruction\":\"Instruction from the debate controller:\\n{INSTRUCTION}\",\"enabled\":1},"

   "{\"name\":\"MADS_CRITIC_CONTROL\",\"instruction\":\"CONTROL REQUIREMENT:\\nAfter evaluating the debate, you MUST call MADS-CONTROL to choose the next role or finish the debate.\\nDo not choose the next role only in ordinary text.\\nUse the instruction field to tell the next role what to do. You may specify how many H1 candles the role should request through LLM-SELQ.\\nUse FINISH when the material arguments from both BUYER and SELLER have been evaluated, and no specific unresolved issue is reasonably likely to change or materially improve the conclusion through another speaking turn or data request. State any remaining uncertainty in the final_result.\",\"enabled\":1},"

   "{\"name\":\"MADS_PARTICIPANT_DATA\",\"instruction\":\"DATA REQUIREMENT:\\nYou may request market data using LLM-SELQ.\\nStart with a relatively small number of recent H1 candles sufficient for your initial analysis. Do not request all available candles at once.\\nAfter examining the returned data, if you need more historical context, you may make another request for additional candles, up to the maximum number available in the H1 candle table.\\nAfter receiving the tool result, continue your analysis using both the returned data and your general knowledge.\\nWhen your analysis is complete, write your full response, including your analysis and conclusion, in standard Markdown. Use Markdown headings, bullet lists, numbered lists, and bold emphasis where appropriate. Use standard Markdown tables when presenting tabular comparisons. Do not use HTML or non-standard formatting.\",\"enabled\":1},"
   
   "{\"name\":\"MADS_HISTORY_HEADER\",\"instruction\":\"Current MADS debate history:\",\"enabled\":1},"

   "{\"name\":\"MADS_INITIAL_CRITIC\",\"instruction\":\"You are activated first. Review the shared knowledge and begin the debate by choosing the next role. You MUST give both BUYER and SELLER at least one opportunity to speak before finishing the debate. Do not use FINISH until both BUYER and SELLER have each completed at least one speaking turn. After both have spoken, continue the debate as needed and decide when to finish.\",\"enabled\":1},"

   "{\"name\":\"MADS_SELQ_DESCRIPTION\",\"instruction\":\"Read recent H1 candles and the related H6 candles and successfully mapped SmallBoxes from SQLite. The limit is the number of recent H1 candles.\",\"enabled\":1},"

   "{\"name\":\"MADS_SELQ_LIMIT_DESCRIPTION\",\"instruction\":\"Number of recent H1 candles to retrieve.\",\"enabled\":1},"

   "{\"name\":\"MADS_CONTROL_DESCRIPTION\",\"instruction\":\"CRITIC only: choose the next role or finish the MADS debate. When choosing a role, provide clear instructions for that role.\",\"enabled\":1},"

   "{\"name\":\"MADS_CONTROL_INSTRUCTION_DESCRIPTION\",\"instruction\":\"Instructions for the next role. May specify the number of H1 candles it should request using LLM-SELQ.\",\"enabled\":1},"

   "{\"name\":\"MADS_CONTROL_FINAL_DESCRIPTION\",\"instruction\":\"Final conclusion when action is FINISH.\",\"enabled\":1},"

   "{\"name\":\"MADS_CONTROL_DIRECTION\",\"instruction\":\"CRITIC selected {NEXT_ROLE} as the next role.\\nReason: {REASON}\\nInstructions: {INSTRUCTION}\",\"enabled\":1},"

   "{\"name\":\"MADS_START_EVENT\",\"instruction\":\"MADS orchestration started. CRITIC is activated first. CRITIC must choose the next role using MADS-CONTROL.\",\"enabled\":1},"

   "{\"name\":\"MADS_CRITIC_RETRY_EVENT\",\"instruction\":\"Your previous response contained a control decision in ordinary text or JSON, but it was not submitted as an actual MADS-CONTROL tool call. Your decision has been received; however, it must be delivered through the correct mechanism. Do not repeat your analysis or change your decision. Submit the same decision, with the same arguments, by making an actual MADS-CONTROL tool call now. Writing the tool arguments in ordinary text does not execute the tool.\",\"enabled\":1},"

   "{\"name\":\"MADS_MAX_TURNS_EVENT\",\"instruction\":\"MADS stopped after reaching the maximum of {MAX_TURNS} turns.\",\"enabled\":1},"

   "{\"name\":\"MADS_H1_CANDLE_COUNT_ANNOUNCEMENT\",\"instruction\":\"The H1 candle table currently contains {H1_CANDLE_COUNT} records. You may request up to this number of recent H1 candles through LLM-SELQ.\\n\\nStart by requesting a relatively small number of candles sufficient for your initial analysis. Do not request all available candles at once. After examining the returned data, if you determine that more historical context is necessary, you may make another request for additional candles. Each request may retrieve up to {H1_CANDLE_COUNT} candles.\",\"enabled\":1}"
   
   "]";









//+------------------------------------------------------------------+
#endif // MT5_DATABASE_SCHEMA_MQH


