
//+------------------------------------------------------------------+
//| MT5-ExecutionController.mqh                                     |
//| Execution tracking and operation logging                        |
//+------------------------------------------------------------------+
#ifndef MT5_EXECUTION_CONTROLLER_MQH
#define MT5_EXECUTION_CONTROLLER_MQH

//+------------------------------------------------------------------+
//| Execution step status                                            |
//+------------------------------------------------------------------+
enum ENUM_EXECUTION_STEP_STATUS
{
   EXEC_STEP_NOT_STARTED,
   EXEC_STEP_RUNNING,
   EXEC_STEP_COMPLETED,
   EXEC_STEP_FAILED,
   EXEC_STEP_UNCERTAIN
};


//+------------------------------------------------------------------+
//| Execution step structure                                         |
//+------------------------------------------------------------------+
struct SExecutionStep
{
   string name;
   string status;
   string requestId;
   string errorCode;
   string errorDescription;
   string startedAt;
   string finishedAt;
};


//+------------------------------------------------------------------+
//| Execution Controller                                             |
//+------------------------------------------------------------------+
class CExecutionController
{
private:

   string m_rootFolder;
   string m_stateFile;
   string m_logFile;

   string m_operationId;
   string m_operationName;
   string m_operationStatus;

   string m_currentStep;

   SExecutionStep m_steps[];

   bool m_initialized;


   //===============================================================
   // Timestamp
   //===============================================================
   string Timestamp()
   {
      return TimeToString(
         TimeLocal(),
         TIME_DATE | TIME_SECONDS
      );
   }


   //===============================================================
   // JSON string escaping
   //===============================================================
   string EscapeJson(const string value)
   {
      string result = value;

      StringReplace(result, "\\", "\\\\");
      StringReplace(result, "\"", "\\\"");
      StringReplace(result, "\r", "\\r");
      StringReplace(result, "\n", "\\n");
      StringReplace(result, "\t", "\\t");

      return result;
   }


   //===============================================================
   // Find step index
   //===============================================================
   int FindStep(const string stepName)
   {
      for(int i = 0; i < ArraySize(m_steps); i++)
      {
         if(m_steps[i].name == stepName)
            return i;
      }

      return -1;
   }

   //===============================================================
   // Folder Exits
   //===============================================================   
   bool FolderExists(const string folder)
   {
      ResetLastError();
   
      bool is_file = FileIsExist(folder, FILE_COMMON);
      int error_code = GetLastError();
   
      return (!is_file && error_code == 5018);
   }
   //===============================================================
   // Convert step status to string
   //===============================================================
   string StepStatusText(
      const ENUM_EXECUTION_STEP_STATUS status
   )
   {
      switch(status)
      {
         case EXEC_STEP_NOT_STARTED:
            return "NOT_STARTED";

         case EXEC_STEP_RUNNING:
            return "RUNNING";

         case EXEC_STEP_COMPLETED:
            return "COMPLETED";

         case EXEC_STEP_FAILED:
            return "FAILED";

         case EXEC_STEP_UNCERTAIN:
            return "UNCERTAIN";
      }

      return "UNKNOWN";
   }


   //===============================================================
   // Write current state to JSON
   //===============================================================
   bool SaveState()
   {
      if(!m_initialized)
         return false;

      string json = "{";

      json += "\"operation_id\":\"";
      json += EscapeJson(m_operationId);
      json += "\",";

      json += "\"operation_name\":\"";
      json += EscapeJson(m_operationName);
      json += "\",";

      json += "\"operation_status\":\"";
      json += EscapeJson(m_operationStatus);
      json += "\",";

      json += "\"current_step\":\"";
      json += EscapeJson(m_currentStep);
      json += "\",";

      json += "\"updated_at\":\"";
      json += Timestamp();
      json += "\",";

      json += "\"steps\":[";

      for(int i = 0; i < ArraySize(m_steps); i++)
      {
         if(i > 0)
            json += ",";

         json += "{";

         json += "\"name\":\"";
         json += EscapeJson(m_steps[i].name);
         json += "\",";

         json += "\"status\":\"";
         json += EscapeJson(m_steps[i].status);
         json += "\",";

         json += "\"request_id\":\"";
         json += EscapeJson(m_steps[i].requestId);
         json += "\",";

         json += "\"error_code\":\"";
         json += EscapeJson(m_steps[i].errorCode);
         json += "\",";

         json += "\"error_description\":\"";
         json += EscapeJson(m_steps[i].errorDescription);
         json += "\",";

         json += "\"started_at\":\"";
         json += EscapeJson(m_steps[i].startedAt);
         json += "\",";

         json += "\"finished_at\":\"";
         json += EscapeJson(m_steps[i].finishedAt);
         json += "\"";

         json += "}";
      }

      json += "]";
      json += "}";

      ResetLastError();

      int handle = FileOpen(
         m_stateFile,
         FILE_WRITE |
         FILE_TXT |
         FILE_COMMON |
         FILE_ANSI
      );

      if(handle == INVALID_HANDLE)
      {
         Print(
            "[EXECUTION] Cannot open state file. Error=",
            GetLastError()
         );

         return false;
      }

      uint written = FileWriteString(handle, json);

      FileFlush(handle);
      FileClose(handle);

      if(written == 0)
      {
         Print("[EXECUTION] State file write failed.");
         return false;
      }

      return true;
   }


   //===============================================================
   // Find or create step
   //===============================================================
   int EnsureStep(const string stepName)
   {
      int index = FindStep(stepName);

      if(index >= 0)
         return index;

      int count = ArraySize(m_steps);

      if(ArrayResize(m_steps, count + 1) != count + 1)
         return -1;

      m_steps[count].name = stepName;
      m_steps[count].status = "NOT_STARTED";
      m_steps[count].requestId = "";
      m_steps[count].errorCode = "";
      m_steps[count].errorDescription = "";
      m_steps[count].startedAt = "";
      m_steps[count].finishedAt = "";

      return count;
   }


   //===============================================================
   // Append event to log
   //===============================================================
   bool AppendLog(const string message)
   {
      if(!m_initialized)
      {
         Print("[EXECUTION] ", message);
         return false;
      }

      bool exists = FileIsExist(m_logFile, FILE_COMMON);

      int flags =
         FILE_TXT |
         FILE_COMMON |
         FILE_ANSI;

      if(exists)
         flags |= FILE_READ | FILE_WRITE;
      else
         flags |= FILE_WRITE;

      int handle = FileOpen(m_logFile, flags);

      if(handle == INVALID_HANDLE)
      {
         Print(
            "[EXECUTION] Cannot open log file. Error=",
            GetLastError()
         );

         return false;
      }

      FileSeek(handle, 0, SEEK_END);

      string line =
         "[" + Timestamp() + "] " +
         message + "\r\n";

      uint written = FileWriteString(handle, line);

      FileFlush(handle);
      FileClose(handle);

      return (written > 0);
   }


public:

   //===============================================================
   // Constructor
   //===============================================================
   CExecutionController()
   {
      m_initialized = false;

      m_operationId = "";
      m_operationName = "";
      m_operationStatus = "IDLE";

      m_currentStep = "";
   }


   //===============================================================
   // Initialize controller
   //===============================================================
   bool Initialize(const string rootFolder)
   {
      m_initialized = false;
   
      if(rootFolder == "")
         return false;
   
      m_rootFolder = rootFolder;
   
      // Gateway has already created the root folder.
      if(!FolderExists(m_rootFolder))
      {
         Print("[EXECUTION] Gateway root folder does not exist: ", m_rootFolder);
         return false;
      }
   
      string executionFolder = m_rootFolder + "/ExecutionController";
   
      if(!FolderExists(executionFolder))
      {
         if(!FolderCreate(executionFolder, FILE_COMMON) &&
            !FolderExists(executionFolder))
         {
            Print("[EXECUTION] Cannot create execution folder: ", executionFolder);
            return false;
         }
      }
   
      m_stateFile = executionFolder + "/execution_state.json";
      m_logFile = executionFolder + "/execution.log";
   
      m_initialized = true;
      AppendLog("EXECUTION_CONTROLLER_INITIALIZED");
   
      return true;
   }


   //===============================================================
   // Begin a new operation
   //===============================================================
   bool BeginOperation(const string operationName)
   {
      if(!m_initialized || operationName == "")
         return false;

      if(m_operationStatus == "RUNNING")
      {
         Print(
            "[EXECUTION] Another operation is still running: ",
            m_operationName
         );

         return false;
      }

      ArrayResize(m_steps, 0);

      m_operationName = operationName;

      m_operationId =
         TimeToString(TimeLocal(), TIME_DATE | TIME_SECONDS) +
         "_" +
         IntegerToString((int)GetTickCount());

      StringReplace(m_operationId, ".", "");
      StringReplace(m_operationId, ":", "");
      StringReplace(m_operationId, " ", "_");

      m_operationStatus = "RUNNING";
      m_currentStep = "";

      AppendLog(
         "OPERATION_STARTED | ID=" +
         m_operationId +
         " | Name=" + operationName
      );

      return SaveState();
   }


   //===============================================================
   // Begin a step
   //===============================================================
   bool BeginStep(const string stepName)
   {
      if(!m_initialized ||
         m_operationStatus != "RUNNING" ||
         stepName == "")
      {
         return false;
      }

      int index = EnsureStep(stepName);

      if(index < 0)
         return false;

      // Never silently restart an existing step.
      if(m_steps[index].status != "NOT_STARTED")
      {
         Print(
            "[EXECUTION] Step already exists: ",
            stepName,
            " | Status=",
            m_steps[index].status
         );

         return false;
      }

      m_steps[index].status = "RUNNING";
      m_steps[index].startedAt = Timestamp();

      m_currentStep = stepName;

      AppendLog(
         "STEP_STARTED | " + stepName
      );

      return SaveState();
   }


   //===============================================================
   // Associate Gateway request ID with a step
   //===============================================================
   bool AssociateRequestId(
      const string stepName,
      const string requestId
   )
   {
      if(requestId == "")
         return false;

      int index = FindStep(stepName);

      if(index < 0)
         return false;

      if(m_steps[index].status != "RUNNING")
         return false;

      m_steps[index].requestId = requestId;

      AppendLog(
         "REQUEST_ASSOCIATED | Step=" +
         stepName +
         " | RequestID=" + requestId
      );

      return SaveState();
   }


   //===============================================================
   // Complete a step
   //===============================================================
   bool CompleteStep(const string stepName)
   {
      int index = FindStep(stepName);

      if(index < 0)
         return false;

      if(m_steps[index].status != "RUNNING")
         return false;

      m_steps[index].status = "COMPLETED";
      m_steps[index].finishedAt = Timestamp();

      if(m_currentStep == stepName)
         m_currentStep = "";

      AppendLog(
         "STEP_COMPLETED | " + stepName
      );

      return SaveState();
   }


   //===============================================================
   // Mark a step as failed
   //===============================================================
   bool FailStep(
      const string stepName,
      const string errorCode,
      const string description
   )
   {
      int index = FindStep(stepName);

      if(index < 0)
         return false;

      m_steps[index].status = "FAILED";
      m_steps[index].errorCode = errorCode;
      m_steps[index].errorDescription = description;
      m_steps[index].finishedAt = Timestamp();

      if(m_currentStep == stepName)
         m_currentStep = "";

      AppendLog(
         "STEP_FAILED | Step=" + stepName +
         " | Error=" + errorCode +
         " | Description=" + description
      );

      return SaveState();
   }


   //===============================================================
   // Mark a step as uncertain
   //===============================================================
   bool MarkUncertain(
      const string stepName,
      const string reason
   )
   {
      int index = FindStep(stepName);

      if(index < 0)
         return false;

      m_steps[index].status = "UNCERTAIN";
      m_steps[index].errorDescription = reason;
      m_steps[index].finishedAt = Timestamp();

      if(m_currentStep == stepName)
         m_currentStep = "";

      AppendLog(
         "STEP_UNCERTAIN | Step=" + stepName +
         " | Reason=" + reason
      );

      return SaveState();
   }


   //===============================================================
   // Check whether a step is completed
   //===============================================================
   bool IsStepCompleted(const string stepName)
   {
      int index = FindStep(stepName);

      if(index < 0)
         return false;

      return (m_steps[index].status == "COMPLETED");
   }

   //===============================================================
   // Mark the current operation as failed
   //===============================================================
   bool FailOperation(const string reason)
   {
      if(!m_initialized || m_operationStatus != "RUNNING")
         return false;
   
      m_operationStatus = "FAILED";
      m_currentStep = "";
   
      AppendLog(
         "OPERATION_FAILED | ID=" + m_operationId +
         " | Reason=" + reason
      );
   
      return SaveState();
   }



   //===============================================================
   // Complete the current operation
   //===============================================================
   bool CompleteOperation()
   {
      if(m_operationStatus != "RUNNING")
         return false;

      for(int i = 0; i < ArraySize(m_steps); i++)
      {
         if(m_steps[i].status != "COMPLETED")
         {
            Print(
               "[EXECUTION] Operation cannot complete. "
               "Unfinished step: ",
               m_steps[i].name
            );

            return false;
         }
      }

      m_operationStatus = "COMPLETED";
      m_currentStep = "";

      AppendLog(
         "OPERATION_COMPLETED | ID=" + m_operationId
      );

      return SaveState();
   }


   //===============================================================
   // General event log
   //===============================================================
   bool Log(const string message)
   {
      return AppendLog(message);
   }


   //===============================================================
   // Get current operation ID
   //===============================================================
   string GetOperationId()
   {
      return m_operationId;
   }


   //===============================================================
   // Get current operation status
   //===============================================================
   string GetOperationStatus()
   {
      return m_operationStatus;
   }


   //===============================================================
   // Get current step
   //===============================================================
   string GetCurrentStep()
   {
      return m_currentStep;
   }
};

#endif // MT5_EXECUTION_CONTROLLER_MQH

//+------------------------------------------------------------------+
