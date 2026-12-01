using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Web.Script.Serialization;

namespace Z8BotController
{
    public class ApiClient
    {
        public static string CloudUrl = "https://z8-jv1z.onrender.com";
        public static string LocalUrl = "http://127.0.0.1:5005";
        public static string BaseUrl = CloudUrl; // Ưu tiên Render Cloud mặc định

        public static string AdminPassword = "123456";
        public static string AuthToken = "";

        private static readonly JavaScriptSerializer Serializer = new JavaScriptSerializer() { MaxJsonLength = int.MaxValue };

        static ApiClient()
        {
            // Bật hỗ trợ TLS 1.2, TLS 1.1 và tăng giới hạn kết nối đồng thời
            try
            {
                ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | SecurityProtocolType.Tls12 | SecurityProtocolType.Tls;
                ServicePointManager.DefaultConnectionLimit = 50; // Tránh nghẽn connection pool
                ServicePointManager.Expect100Continue = false;
                ServicePointManager.CheckCertificateRevocationList = false;
                ServicePointManager.ServerCertificateValidationCallback = delegate { return true; };
            }
            catch { }
        }

        public static bool Login(string password)
        {
            if (!string.IsNullOrEmpty(password))
            {
                AdminPassword = password;
            }
            var payload = new Dictionary<string, object> { { "password", AdminPassword } };
            var res = Post("/api/bot/login", payload, 8000);
            if (res != null && res.ContainsKey("token") && res["token"] != null)
            {
                AuthToken = res["token"].ToString();
                return true;
            }
            return false;
        }

        private static void ApplyAuthHeaders(HttpWebRequest request)
        {
            if (!string.IsNullOrEmpty(AuthToken))
            {
                request.Headers["Authorization"] = "Bearer " + AuthToken;
            }
            if (!string.IsNullOrEmpty(AdminPassword))
            {
                request.Headers["X-Admin-Password"] = AdminPassword;
            }
        }

        public static Dictionary<string, object> Get(string endpoint, int timeoutMs = 15000)
        {
            try
            {
                string url = BaseUrl.TrimEnd('/') + endpoint;
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.Method = "GET";
                request.Timeout = timeoutMs;
                request.ReadWriteTimeout = timeoutMs;
                request.UserAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Z8BotController/2.0";
                request.Accept = "application/json, text/plain, */*";
                request.KeepAlive = true;
                request.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
                ApplyAuthHeaders(request);

                using (var response = (HttpWebResponse)request.GetResponse())
                using (var stream = response.GetResponseStream())
                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    string json = reader.ReadToEnd();
                    return Serializer.Deserialize<Dictionary<string, object>>(json);
                }
            }
            catch (Exception ex)
            {
                var err = new Dictionary<string, object>();
                err["success"] = false;
                err["error"] = ex.Message;
                return err;
            }
        }

        public static Dictionary<string, object> Post(string endpoint, object data, int timeoutMs = 20000)
        {
            return RequestWithBody("POST", endpoint, data, timeoutMs);
        }

        public static Dictionary<string, object> Delete(string endpoint, object data, int timeoutMs = 20000)
        {
            return RequestWithBody("DELETE", endpoint, data, timeoutMs);
        }

        private static Dictionary<string, object> RequestWithBody(string method, string endpoint, object data, int timeoutMs)
        {
            try
            {
                string url = BaseUrl.TrimEnd('/') + endpoint;
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.Method = method;
                request.ContentType = "application/json; charset=utf-8";
                request.Timeout = timeoutMs;
                request.ReadWriteTimeout = timeoutMs;
                request.UserAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Z8BotController/2.0";
                request.Accept = "application/json, text/plain, */*";
                request.KeepAlive = true;
                request.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
                ApplyAuthHeaders(request);

                string jsonPayload = Serializer.Serialize(data ?? new object());
                byte[] bytes = Encoding.UTF8.GetBytes(jsonPayload);
                request.ContentLength = bytes.Length;

                using (var reqStream = request.GetRequestStream())
                {
                    reqStream.Write(bytes, 0, bytes.Length);
                }

                using (var response = (HttpWebResponse)request.GetResponse())
                using (var respStream = response.GetResponseStream())
                using (var reader = new StreamReader(respStream, Encoding.UTF8))
                {
                    string json = reader.ReadToEnd();
                    return Serializer.Deserialize<Dictionary<string, object>>(json);
                }
            }
            catch (WebException wex)
            {
                var err = new Dictionary<string, object>();
                err["success"] = false;
                if (wex.Response != null)
                {
                    try
                    {
                        using (var respStream = wex.Response.GetResponseStream())
                        using (var reader = new StreamReader(respStream, Encoding.UTF8))
                        {
                            string json = reader.ReadToEnd();
                            var dict = Serializer.Deserialize<Dictionary<string, object>>(json);
                            if (dict != null) return dict;
                        }
                    }
                    catch { }
                }
                err["error"] = wex.Message;
                return err;
            }
            catch (Exception ex)
            {
                var err = new Dictionary<string, object>();
                err["success"] = false;
                err["error"] = ex.Message;
                return err;
            }
        }
    }
}
