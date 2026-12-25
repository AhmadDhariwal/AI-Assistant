using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace Assistant.PolicyVerifier
{
    internal sealed class Denied : Exception
    {
        internal Denied(string code) : base(code) {}
    }

    internal static class Program
    {
        internal static readonly JavaScriptSerializer Json = new JavaScriptSerializer {
            MaxJsonLength = 262144, RecursionLimit = 12
        };
        internal static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private static readonly Regex Field = new Regex(
            "\\G\\s*\"([a-z_]+)\"\\s*:\\s*(\"(?:[^\"\\\\\\x00-\\x1f]|\\\\[\"\\\\/bfnrt]|\\\\u[0-9a-fA-F]{4})*\")\\s*",
            RegexOptions.CultureInvariant);

        internal static byte[] ReadLimited(Stream stream, int limit)
        {
            using (var output = new MemoryStream()) {
                var buffer = new byte[4096];
                while (output.Length <= limit) {
                    int count = stream.Read(buffer, 0, Math.Min(buffer.Length, limit + 1 - (int)output.Length));
                    if (count == 0) return output.ToArray();
                    output.Write(buffer, 0, count);
                }
            }
            throw new Denied("INPUT_LIMIT");
        }

        internal static Dictionary<string, object> Object(object value)
        {
            var data = value as Dictionary<string, object>;
            if (data == null) throw new Denied("RECORD_INVALID");
            return data;
        }

        internal static string Text(Dictionary<string, object> data, string name, int maximum = 512)
        {
            object value;
            var text = data.TryGetValue(name, out value) ? value as string : null;
            if (String.IsNullOrEmpty(text) || text.Length > maximum || Regex.IsMatch(text, "[\\x00-\\x1f]"))
                throw new Denied("RECORD_INVALID");
            return text;
        }

        internal static string Digest(Dictionary<string, object> data, string name)
        {
            var text = Text(data, name, 64);
            if (!Regex.IsMatch(text, @"\A[a-f0-9]{64}\z")) throw new Denied("RECORD_INVALID");
            return text;
        }

        internal static long Number(Dictionary<string, object> data, string name)
        {
            object value;
            if (!data.TryGetValue(name, out value) || (!(value is int) && !(value is long)))
                throw new Denied("RECORD_INVALID");
            long number = Convert.ToInt64(value, CultureInfo.InvariantCulture);
            if (number < 1) throw new Denied("RECORD_INVALID");
            return number;
        }

        internal static object[] ArrayField(Dictionary<string, object> data, string name, int limit)
        {
            object value;
            var list = data.TryGetValue(name, out value) ? value as object[] : null;
            if (list == null || list.Length > limit) throw new Denied("RECORD_INVALID");
            return list;
        }

        internal static Dictionary<string, object> ParseQuery(string input)
        {
            input = input.Trim();
            if (!input.StartsWith("{", StringComparison.Ordinal) ||
                !input.EndsWith("}", StringComparison.Ordinal))
                throw new Denied("QUERY_INVALID");
            var fields = new Dictionary<string, object>(StringComparer.Ordinal);
            int offset = 1;
            while (offset < input.Length - 1) {
                var field = Field.Match(input, offset);
                if (!field.Success || fields.ContainsKey(field.Groups[1].Value))
                    throw new Denied("QUERY_INVALID");
                fields.Add(field.Groups[1].Value, Json.Deserialize<string>(field.Groups[2].Value));
                offset += field.Length;
                if (offset == input.Length - 1) break;
                if (input[offset++] != ',' || offset == input.Length - 1)
                    throw new Denied("QUERY_INVALID");
            }
            if (offset != input.Length - 1 || (fields.Count != 4 && fields.Count != 5))
                throw new Denied("QUERY_INVALID");
            Digest(fields, "nonce");
            Digest(fields, "digest");
            string operation = Text(fields, "operation", 32);
            string subject = Text(fields, "subject");
            if (fields.Count == 5 && operation != "direct_isolation")
                throw new Denied("QUERY_INVALID");
            switch (operation) {
                case "direct_screen_manifest":
                case "direct_chat_manifest":
                    if (subject != "qwen2.5:1.5b-instruct-q4_K_M") throw new Denied("QUERY_INVALID");
                    break;
                case "direct_isolation":
                    if (subject != "qwen2.5:1.5b-instruct-q4_K_M") throw new Denied("QUERY_INVALID");
                    string pidField = Text(fields, "process_id", 16);
                    if (!Regex.IsMatch(pidField, @"\A[1-9][0-9]{0,9}\z"))
                        throw new Denied("QUERY_INVALID");
                    break;
                case "ollama":
                case "ollama_screening":
                    if (!Regex.IsMatch(subject, @"\A[a-zA-Z0-9][a-zA-Z0-9_.-]*:[a-zA-Z0-9_.-]+\z") ||
                        subject.IndexOf("cloud", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        subject.Contains(".."))
                        throw new Denied("QUERY_INVALID");
                    break;
                case "voice_ready":
                case "voice_qualification":
                    if (subject != "voice") throw new Denied("QUERY_INVALID");
                    break;
                case "voice_child":
                    WindowsInspection.ValidatePath(subject);
                    break;
                default:
                    throw new Denied("QUERY_INVALID");
            }
            return fields;
        }

        private static void Output(object data)
        {
            byte[] body = Utf8.GetBytes(Json.Serialize(data) + "\n");
            if (body.Length > 16384) throw new Denied("OUTPUT_LIMIT");
            using (var stream = Console.OpenStandardOutput()) stream.Write(body, 0, body.Length);
        }

        private static int Main(string[] args)
        {
            Dictionary<string, object> query = null;
            try {
                if (args.Length == 1 && args[0] == "--host-id-v1") {
                    Output(new { host = WindowsInspection.HostId() });
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--validate-direct-qualification-v1") {
                    using (var file = WindowsInspection.OpenPinned(args[1], 262144))
                        Qualification.ValidateDirectQualification(ReadLimited(file, 262144));
                    Output(new { validated = true, admission = false });
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--hash-file-v1") {
                    Output(WindowsInspection.HashFile(args[1]));
                    return 0;
                }
                if (args.Length == 3 && args[0] == "--inspect-lpac-process-v1") {
                    int pid;
                    if (!Int32.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out pid))
                        throw new Denied("QUERY_INVALID");
                    Output(WindowsInspection.InspectLpacWorker(pid, args[2], "", ""));
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--gguf-template-v1") {
                    Output(new { template_sha256 = WindowsInspection.ExtractGgufTemplateSha256(args[1]) });
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--inspect-process-v1") {
                    int pid;
                    if (!Int32.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out pid))
                        throw new Denied("QUERY_INVALID");
                    Output(WindowsInspection.ObserveProcess(pid));
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--command-digest-v1") {
                    int pid;
                    if (!Int32.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out pid) || pid <= 0)
                        throw new Denied("QUERY_INVALID");
                    Output(new { command_sha256 = WindowsInspection.CommandDigest(pid) });
                    return 0;
                }
                if (args.Length == 2 && args[0] == "--inspect-filter-v1") {
                    Guid key;
                    if (!Guid.TryParseExact(args[1], "D", out key)) throw new Denied("QUERY_INVALID");
                    Output(WindowsInspection.Filter(key));
                    return 0;
                }
                if (args.Length != 1 ||
                    (args[0] != "--verify-stdin-v1" && args[0] != "--audit-stdin-v1"))
                    throw new Denied("QUERY_INVALID");
                using (var stdin = Console.OpenStandardInput())
                    query = ParseQuery(Utf8.GetString(ReadLimited(stdin, 2048)));
                Output(args[0] == "--audit-stdin-v1"
                    ? Qualification.Audit(query) : Qualification.Observe(query));
                return 0;
            } catch (Exception failure) {
                var reason = failure as Denied;
                string code = reason != null ? reason.Message : failure is FileNotFoundException ||
                    failure is DirectoryNotFoundException ? "COMMISSIONING_ARTIFACT_MISSING" : "OBSERVATION_UNAVAILABLE";
                if (query != null) {
                    query["denied"] = code;
                    Output(query);
                } else {
                    Console.Error.WriteLine(code);
                }
                return 1;
            }
        }
    }
}
