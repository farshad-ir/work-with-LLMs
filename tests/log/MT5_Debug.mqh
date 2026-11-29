#ifndef __MT5_DEBUG_MQH__
#define __MT5_DEBUG_MQH__

#define DEBUG_GATEWAY   false
#define DEBUG_EXPERT    false
#define DEBUG_JSON     false

void DebugGateway(const string message)
{
   if(DEBUG_GATEWAY)
      Print(message);
}

void DebugExpert(const string message)
{
   if(DEBUG_EXPERT)
      Print(message);
}

void DebugJson(const string message)
{
   if(DEBUG_JSON)
      Print(message);
}

#endif
