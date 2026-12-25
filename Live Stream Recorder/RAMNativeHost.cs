using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

internal static class RAMNativeHost
{
    private const string Token = "LSR-local-prototype-token-v1";
    private const string BaseUrl = "http://127.0.0.1:8765";
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 8 * 1024 * 1024 };

    private static int ReadInt32LE(byte[] b)
    {
        return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24);
    }
    private static byte[] ReadExact(Stream stream, int count)
    {
        byte[] buffer = new byte[count]; int offset = 0;
        while (offset < count)
        {
            int n = stream.Read(buffer, offset, count - offset);
            if (n <= 0) throw new EndOfStreamException("Native Messaging input ended early");
            offset += n;
        }
        return buffer;
    }
    private static void WriteMessage(string json)
    {
        byte[] body = Encoding.UTF8.GetBytes(json ?? "{}");
        byte[] header = BitConverter.GetBytes(body.Length);
        Stream output = Console.OpenStandardOutput();
        output.Write(header, 0, 4); output.Write(body, 0, body.Length); output.Flush();
    }
    private static bool IsAppReady()
    {
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(BaseUrl + "/health");
            request.Method = "GET"; request.Timeout = 700; request.ReadWriteTimeout = 700;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
            {
                string body = reader.ReadToEnd();
                return (int)response.StatusCode == 200 && body.IndexOf("\"ui_ready\": true", StringComparison.OrdinalIgnoreCase) >= 0;
            }
        }
        catch { return false; }
    }
    // Returns true when an already-running app was reused; false when this host
    // had to launch it and restore the tab's session-cached detections.
    private static bool EnsureAppRunning(bool backgroundPrewarm = false)
    {
        if (IsAppReady()) return true;
        string appDir = AppDomain.CurrentDomain.BaseDirectory;
        string launcher = Path.Combine(appDir, "run_hidden.vbs");
        if (!File.Exists(launcher)) throw new FileNotFoundException("run_hidden.vbs를 찾을 수 없습니다", launcher);
        string launcherArgs = "//nologo \"" + launcher + "\"" + (backgroundPrewarm ? " --prewarm" : "");
        var psi = new ProcessStartInfo("wscript.exe", launcherArgs);
        psi.WorkingDirectory = appDir; psi.CreateNoWindow = true; psi.UseShellExecute = false;
        Process.Start(psi);
        DateTime deadline = DateTime.UtcNow.AddSeconds(35);
        while (DateTime.UtcNow < deadline)
        {
            if (IsAppReady()) return false;
            Thread.Sleep(400);
        }
        throw new TimeoutException("LiveStream Recorder 로컬 서버가 35초 안에 준비되지 않았습니다");
    }
    private static string PostJson(string path, IDictionary<string, object> payload, int timeoutMs)
    {
        var request = (HttpWebRequest)WebRequest.Create(BaseUrl + path);
        request.Method = "POST"; request.ContentType = "text/plain;charset=UTF-8";
        request.Timeout = timeoutMs; request.ReadWriteTimeout = timeoutMs;
        byte[] body = Encoding.UTF8.GetBytes(Json.Serialize(payload));
        if (body.Length > 65536) throw new InvalidDataException("로컬 요청이 64KB 제한을 초과했습니다");
        request.ContentLength = body.Length;
        try
        {
            using (Stream output = request.GetRequestStream()) output.Write(body, 0, body.Length);
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var input = response.GetResponseStream())
            using (var reader = new StreamReader(input, Encoding.UTF8)) return reader.ReadToEnd();
        }
        catch (WebException ex)
        {
            var response = ex.Response as HttpWebResponse;
            if (response != null)
            {
                using (response)
                using (var input = response.GetResponseStream())
                using (var reader = new StreamReader(input, Encoding.UTF8)) return reader.ReadToEnd();
            }
            throw;
        }
    }
    private static Dictionary<string, object> AsDict(object value)
    {
        return value as Dictionary<string, object> ?? new Dictionary<string, object>();
    }
    private static int AsInt(object value, int fallback)
    {
        try { return Convert.ToInt32(value); } catch { return fallback; }
    }
    private static string AsString(object value, int max)
    {
        string s = value == null ? "" : Convert.ToString(value);
        return s.Length > max ? s.Substring(0, max) : s;
    }
    private static Dictionary<string, object> MakeLocalPayload(Dictionary<string, object> candidate, int tabId)
    {
        var p = new Dictionary<string, object>(candidate);
        p["token"] = Token;
        p["tab_id"] = tabId;
        if (!p.ContainsKey("frame_id")) p["frame_id"] = -1;
        return p;
    }
    private static int DeliverCandidates(object rawCandidates, int tabId)
    {
        int delivered = 0;
        var candidates = rawCandidates as object[];
        if (candidates == null) return delivered;
        int start = Math.Max(0, candidates.Length - 16);
        for (int i = start; i < candidates.Length; i++)
        {
            var candidate = AsDict(candidates[i]);
            string url = AsString(candidate.ContainsKey("url") ? candidate["url"] : null, 4096);
            if (!(url.StartsWith("http://", StringComparison.OrdinalIgnoreCase) ||
                  url.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ||
                  url.StartsWith("webrtc://", StringComparison.OrdinalIgnoreCase))) continue;
            try
            {
                PostJson("/detected", MakeLocalPayload(candidate, tabId), 2500);
                delivered++;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("candidate delivery skipped: " + ex.Message);
            }
        }
        return delivered;
    }
    private static string Handle(string input)
    {
        var request = AsDict(Json.DeserializeObject(input));
        string command = AsString(request.ContainsKey("command") ? request["command"] : null, 32);
        int tabId = AsInt(request.ContainsKey("tab_id") ? request["tab_id"] : null, -1);
        if (tabId < 0) throw new InvalidDataException("유효하지 않은 탭 번호입니다");
        string pageUrl = AsString(request.ContainsKey("page_url") ? request["page_url"] : null, 4096);
        if (!(pageUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || pageUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("유효하지 않은 페이지 주소입니다");

        if (command == "youtube_prewarm")
        {
            bool reused = EnsureAppRunning(true);
            var detected = new Dictionary<string, object> {
                {"token", Token}, {"protocol", "youtube"}, {"url", pageUrl},
                {"page_url", pageUrl}, {"referer", pageUrl},
                {"title", AsString(request.ContainsKey("title") ? request["title"] : null, 200)},
                {"youtube_page_type", AsString(request.ContainsKey("youtube_page_type") ? request["youtube_page_type"] : null, 24)},
                {"detection_source", "native-youtube-prewarm"}, {"tab_id", tabId}, {"frame_id", 0}
            };
            PostJson("/detected", detected, 7000);
            return Json.Serialize(new Dictionary<string, object> {
                {"ok", true}, {"prewarmed", true}, {"reused_running_app", reused}
            });
        }
        if (command == "youtube_disk_start")
        {
            bool reusedYoutubeApp = EnsureAppRunning();
            object rawYoutubeCandidates;
            request.TryGetValue("detected_candidates", out rawYoutubeCandidates);
            int youtubeDelivered = DeliverCandidates(rawYoutubeCandidates, tabId);
            var youtubePayload = new Dictionary<string, object> {
                {"token", Token}, {"tab_id", tabId}, {"page_url", pageUrl},
                {"title", AsString(request.ContainsKey("title") ? request["title"] : null, 200)},
                {"cached_candidates_delivered", youtubeDelivered},
                {"reused_running_app", reusedYoutubeApp}, {"disk_only", true}
            };
            string youtubeResponse = PostJson("/extension_youtube_disk_start", youtubePayload, 17000);
            var youtubeResponseObject = AsDict(Json.DeserializeObject(youtubeResponse));
            bool youtubeOk = youtubeResponseObject.ContainsKey("ok") && Convert.ToBoolean(youtubeResponseObject["ok"]);
            string youtubeError = AsString(youtubeResponseObject.ContainsKey("error") ? youtubeResponseObject["error"] : null, 240);
            if (!youtubeOk && youtubeError.IndexOf("현재 탭에서 감지된 YouTube 영상 항목", StringComparison.Ordinal) >= 0)
            {
                youtubeDelivered += DeliverCandidates(rawYoutubeCandidates, tabId);
                youtubePayload["cached_candidates_delivered"] = youtubeDelivered;
                youtubePayload["fallback_candidate_restore"] = true;
                youtubeResponse = PostJson("/extension_youtube_disk_start", youtubePayload, 17000);
            }
            return youtubeResponse;
        }
        if (command != "ram_start") throw new InvalidDataException("지원하지 않는 Native Messaging 명령입니다");
        bool reusedRunningApp = EnsureAppRunning();

        // If the app was closed when media was detected, replay the current tab's bounded
        // session-memory candidates through the exact same /detected endpoint first.
        object rawCandidates;
        request.TryGetValue("detected_candidates", out rawCandidates);
        int delivered = reusedRunningApp ? 0 : DeliverCandidates(rawCandidates, tabId);
        var startPayload = new Dictionary<string, object> {
            {"token", Token}, {"tab_id", tabId}, {"page_url", pageUrl},
            {"title", AsString(request.ContainsKey("title") ? request["title"] : null, 200)},
            {"cached_candidates_delivered", delivered},
            {"reused_running_app", reusedRunningApp}
        };
        string response = PostJson("/extension_ram_start", startPayload, 17000);

        // The browser detection POST can be in flight when the user clicks the
        // toolbar. If an already-running app has not received it yet, restore the
        // bounded session candidates once and retry the action (without creating a
        // second row when the first request already completed).
        var responseObject = AsDict(Json.DeserializeObject(response));
        bool ok = responseObject.ContainsKey("ok") && Convert.ToBoolean(responseObject["ok"]);
        string error = AsString(responseObject.ContainsKey("error") ? responseObject["error"] : null, 240);
        if (reusedRunningApp && !ok && error.IndexOf("현재 탭에서 감지된 영상 항목", StringComparison.Ordinal) >= 0)
        {
            delivered = DeliverCandidates(rawCandidates, tabId);
            startPayload["cached_candidates_delivered"] = delivered;
            startPayload["fallback_candidate_restore"] = true;
            response = PostJson("/extension_ram_start", startPayload, 17000);
        }
        return response;
    }
    public static void Main()
    {
        try
        {
            byte[] header = ReadExact(Console.OpenStandardInput(), 4);
            int length = ReadInt32LE(header);
            if (length <= 0 || length > 1024 * 1024) throw new InvalidDataException("Native Messaging 입력 크기가 잘못되었습니다");
            string input = Encoding.UTF8.GetString(ReadExact(Console.OpenStandardInput(), length));
            string result = Handle(input);
            WriteMessage(result);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            string safe = ex.Message ?? "Native host error";
            if (safe.Length > 240) safe = safe.Substring(0, 240);
            WriteMessage(Json.Serialize(new Dictionary<string, object> {{"ok", false}, {"error", safe}}));
        }
    }
}
