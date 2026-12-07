#ifndef __MT5_LOGGER_MQH__
#define __MT5_LOGGER_MQH__

#define LOGGER_MAX_FILE_SIZE (5 * 1024 * 1024)

#include "MT5-Gateway.mqh"

class CMT5Logger
{
private:

   CMT5Gateway gateway;
   
   
   
   
   string m_logDir;
   string m_simulationDir;
   string m_infrastructureDir;
   string m_tradeDir;
   string m_debatesDir;

   bool m_initialized;


   // ---------------------------------------------------------
   // Build numbered filename
   // ---------------------------------------------------------
   string BuildFileName(
      const string directory,
      const int sequence,
      const string extension
   )
   {
      return directory + "/HassanAgha_" +
             StringFormat("%06d", sequence) +
             extension;
   }


   // ---------------------------------------------------------
   // Get existing file size
   // ---------------------------------------------------------
   ulong GetFileSize(const string path)
   {
      int h = FileOpen(
         path,
         FILE_READ |
         FILE_TXT |
         FILE_COMMON |
         FILE_UNICODE |
         FILE_SHARE_READ |
         FILE_SHARE_WRITE
      );

      if(h == INVALID_HANDLE)
         return 0;

      ulong size = FileSize(h);

      FileClose(h);

      return size;
   }


   // ---------------------------------------------------------
   // Find latest available file
   // ---------------------------------------------------------
   bool SelectFile(
      const string directory,
      const string extension,
      const string content,
      string &selectedPath
   )
   {
      int sequence = 1;

      ulong estimatedSize = (ulong)(StringLen(content) * 2);

      while(sequence > 0)
      {
         string path = BuildFileName(
            directory,
            sequence,
            extension
         );

         if(!FileIsExist(path, FILE_COMMON))
         {
            selectedPath = path;
            return true;
         }

         ulong currentSize = GetFileSize(path);

         if(currentSize + estimatedSize <= LOGGER_MAX_FILE_SIZE)
         {
            selectedPath = path;
            return true;
         }

         sequence++;
      }

      return false;
   }


   // ---------------------------------------------------------
   // Append Unicode content
   // ---------------------------------------------------------
   bool AppendFile(
      const string path,
      const string content
   )
   {
      bool exists = FileIsExist(path, FILE_COMMON);

      int flags =
         FILE_TXT |
         FILE_COMMON |
         FILE_UNICODE |
         FILE_SHARE_READ |
         FILE_SHARE_WRITE;

      if(exists)
         flags |= FILE_READ | FILE_WRITE;
      else
         flags |= FILE_WRITE;

      ResetLastError();

      int h = FileOpen(path, flags);

      if(h == INVALID_HANDLE)
      {
         Print(
            "[LOGGER] Cannot open file: ",
            path,
            " | Error=",
            GetLastError()
         );

         return false;
      }

      FileSeek(h, 0, SEEK_END);

      uint written = FileWriteString(h, content);

      FileFlush(h);
      FileClose(h);

      if(written == 0)
      {
         Print("[LOGGER] File write failed: ", path);
         return false;
      }

      return true;
   }


   // ---------------------------------------------------------
   // Write rotating file
   // ---------------------------------------------------------
   bool WriteRotating(
      const string directory,
      const string extension,
      const string content
   )
   {
      if(!m_initialized)
      {
         Print("[LOGGER] Logger is not initialized.");
         return false;
      }

      string path;

      if(!SelectFile(
         directory,
         extension,
         content,
         path
      ))
      {
         Print("[LOGGER] Cannot select output file.");
         return false;
      }

      return AppendFile(path, content);
   }

   // ---------------------------------------------------------
   // Write each debate into a separate new file
   // No append and no size limit
   // ---------------------------------------------------------
   bool WriteNewDebateFile(const string content)
   {
      if(!m_initialized)
      {
         Print("[LOGGER] Logger is not initialized.");
         return false;
      }

      string datePart = TimeToString(
         TimeLocal(),
         TIME_DATE
      );

      string timePart = TimeToString(
         TimeLocal(),
         TIME_SECONDS
      );

      StringReplace(datePart, ".", "-");
      StringReplace(timePart, ":", "-");

      string timestamp = datePart + "_" + timePart;

      string path = "";

      for(int sequence = 1; sequence < 1000000; sequence++)
      {
         path = m_debatesDir +
                "/Debate_" +
                timestamp +
                "_" +
                StringFormat("%03d", sequence) +
                ".md";

         if(!FileIsExist(path, FILE_COMMON))
            break;

         path = "";
      }

      if(path == "")
      {
         Print("[LOGGER] Cannot create a unique debate filename.");
         return false;
      }

      ResetLastError();

      int h = FileOpen(
         path,
         FILE_WRITE |
         FILE_TXT |
         FILE_COMMON |
         FILE_UNICODE
      );

      if(h == INVALID_HANDLE)
      {
         Print(
            "[LOGGER] Cannot create debate file: ",
            path,
            " | Error=",
            GetLastError()
         );

         return false;
      }

      uint written = FileWriteString(h, content);

      FileFlush(h);
      FileClose(h);

      if(written == 0)
      {
         Print("[LOGGER] Debate file write failed: ", path);
         return false;
      }

      return true;
   }

   // ---------------------------------------------------------
   // Build timestamp
   // ---------------------------------------------------------
   string GetTimestamp()
   {
      return TimeToString(
         TimeLocal(),
         TIME_DATE | TIME_SECONDS
      );
   }


   // ---------------------------------------------------------
   // Build ordinary log line
   // ---------------------------------------------------------
   string BuildLogLine(const string message)
   {
      return "[" + GetTimestamp() + "] " +
             message + "\r\n";
   }


public:

   void SetGateway(CMT5Gateway &instance)
   {
      gateway = GetPointer(instance);
   }
   // ---------------------------------------------------------
   // Initialize from Gateway directories
   // Gateway must be initialized first.
   // ---------------------------------------------------------
   
   bool Initialize()
   {
      m_initialized = false;

      m_logDir = gateway.GetLogDirectory();

      m_simulationDir =
         gateway.GetSimulationLogDirectory();

      m_infrastructureDir =
         gateway.GetInfrastructureLogDirectory();

      m_tradeDir =
         gateway.GetTradeLogDirectory();

      m_debatesDir =
         gateway.GetDebatesDirectory();

      if(m_logDir == "" ||
         m_simulationDir == "" ||
         m_infrastructureDir == "" ||
         m_tradeDir == "" ||
         m_debatesDir == "")
      {
         Print("[LOGGER] Invalid Gateway directories.");
         return false;
      }

      m_initialized = true;

      return true;
   }
   

   // ---------------------------------------------------------
   // General log
   // ---------------------------------------------------------
   bool General(const string message)
   {
      return WriteRotating(
         m_logDir,
         ".log",
         BuildLogLine(message)
      );
   }


   // ---------------------------------------------------------
   // Simulation log
   // ---------------------------------------------------------
   bool Simulation(const string message)
   {
      return WriteRotating(
         m_simulationDir,
         ".log",
         BuildLogLine(message)
      );
   }


   // ---------------------------------------------------------
   // Infrastructure log
   // ---------------------------------------------------------
   bool Infrastructure(const string message)
   {
      return WriteRotating(
         m_infrastructureDir,
         ".log",
         BuildLogLine(message)
      );
   }


   // ---------------------------------------------------------
   // Trade log
   // ---------------------------------------------------------
   bool Trade(const string message)
   {
      return WriteRotating(
         m_tradeDir,
         ".log",
         BuildLogLine(message)
      );
   }


   // ---------------------------------------------------------
   // Debate Markdown archive
   // Each debate is saved in a separate file
   // ---------------------------------------------------------
   bool Debate(const string markdown)
   {
      if(markdown == "")
         return false;

      return WriteNewDebateFile(markdown);
   }

};


// -------------------------------------------------------------
// Global logger instance
// -------------------------------------------------------------

CMT5Logger g_logger;


// -------------------------------------------------------------
// Global logging functions
// -------------------------------------------------------------

bool g_log(const string message)
{
   return g_logger.General(message);
}

bool g_log_sim(const string message)
{
   return g_logger.Simulation(message);
}

bool g_log_inf(const string message)
{
   return g_logger.Infrastructure(message);
}

bool g_log_trd(const string message)
{
   return g_logger.Trade(message);
}

bool g_log_dbt(const string markdown)
{
   return g_logger.Debate(markdown);
}

#endif
