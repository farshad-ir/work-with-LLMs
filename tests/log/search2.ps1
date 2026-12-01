param([string])
 = Get-Content  -Encoding UTF8
for(=0;  -lt .Count; ++) {
  if([] -match 'InitializeLLMDebate|InitializeLLMTables|InitializeLLMHumanIntervention|HasOpinionForLastCandle|ProcessSimulationSendNext|ReadLatestOpinion|OnTimer|HandleCabinOrder|request_id|pending|ExecuteRequest|ReadLastResponse') {
    '{0}: {1}' -f (+1), []
  }
}
