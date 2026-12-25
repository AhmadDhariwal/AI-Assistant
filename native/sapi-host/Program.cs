using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

namespace Assistant.SapiHost
{
    internal static class Program
    {
        private const int SvsFlagsAsync = 1;
        private const int SvsfPurgeBeforeSpeak = 2;
        private const int SvsfIsNotXml = 16;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer {
            MaxJsonLength = 32768, RecursionLimit = 4
        };
        private static readonly Regex VoicePattern = new Regex(
            @"\AHKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices\\[A-Za-z0-9_{} .\\-]+\z",
            RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);
        private static readonly Regex OutputPattern = new Regex(
            @"\AHKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\AudioOutput\\[A-Za-z0-9_{} .\\-]+\z",
            RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);

        private static string ReadLineLimited(Stream stream, int limit)
        {
            using (var buffer = new MemoryStream()) {
                int b;
                while ((b = stream.ReadByte()) != -1) {
                    if (buffer.Length >= limit) return null;
                    buffer.WriteByte((byte)b);
                    if (b == '\n') break;
                }
                if (buffer.Length == 0 || buffer.GetBuffer()[buffer.Length - 1] != '\n')
                    return null;
                return Utf8.GetString(buffer.GetBuffer(), 0, (int)buffer.Length);
            }
        }

        private static string ValidField(Dictionary<string, object> data, string name, Regex pattern, int maxLength)
        {
            object raw;
            var value = data.TryGetValue(name, out raw) ? raw as string : null;
            if (String.IsNullOrEmpty(value) || value.Length > maxLength ||
                (pattern != null && !pattern.IsMatch(value)))
                return null;
            return value;
        }

        private static int Main(string[] args)
        {
            if (args.Length != 0 || !Console.IsInputRedirected) return 1;
            try {
                string line;
                Stream stdin = Console.OpenStandardInput();
                line = ReadLineLimited(stdin, 16384);
                if (line == null) return 1;

                var request = Json.DeserializeObject(line) as Dictionary<string, object>;
                if (request == null || request.Count != 3) return 1;
                string voiceId = ValidField(request, "voice", VoicePattern, 256);
                string outputId = ValidField(request, "output", OutputPattern, 256);
                string text = ValidField(request, "text", null, 4000);
                if (voiceId == null || outputId == null || text == null ||
                    Regex.IsMatch(text, "[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]"))
                    return 1;

                Type spVoiceType = Type.GetTypeFromProgID("SAPI.SpVoice", true);
                Type spTokenType = Type.GetTypeFromProgID("SAPI.SpObjectToken", true);
                dynamic speaker = Activator.CreateInstance(spVoiceType);
                dynamic voice = Activator.CreateInstance(spTokenType);
                dynamic output = Activator.CreateInstance(spTokenType);
                try {
                    voice.SetId(voiceId, "", false);
                    output.SetId(outputId, "", false);
                    speaker.Voice = voice;
                    speaker.AudioOutput = output;

                    var stopped = new ManualResetEventSlim(false);
                    var watcher = new Thread(() => {
                        try {
                            var junk = new byte[1];
                            stdin.Read(junk, 0, 1);
                        } catch {
                        } finally {
                            stopped.Set();
                        }
                    }) { IsBackground = true };
                    watcher.Start();

                    if (stopped.IsSet) return 0;
                    speaker.Speak(text, SvsFlagsAsync | SvsfIsNotXml);
                    try {
                        DateTime deadline = DateTime.UtcNow.AddSeconds(28);
                        while (!stopped.IsSet && DateTime.UtcNow < deadline) {
                            if ((bool)speaker.WaitUntilDone(50)) return 0;
                        }
                        return stopped.IsSet ? 0 : 1;
                    } finally {
                        try {
                            speaker.Speak("", SvsFlagsAsync | SvsfPurgeBeforeSpeak | SvsfIsNotXml);
                        } catch {}
                    }
                } finally {
                    Marshal.FinalReleaseComObject(output);
                    Marshal.FinalReleaseComObject(voice);
                    Marshal.FinalReleaseComObject(speaker);
                }
            } catch {
                return 1;
            }
        }
    }
}
