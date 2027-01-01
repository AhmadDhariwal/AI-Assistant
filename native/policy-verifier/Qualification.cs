using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography.Pkcs;
using System.Security.Principal;
using System.Text;

namespace Assistant.PolicyVerifier
{
    internal static partial class Qualification
    {
        private const uint ReadOnly = 0xa01200a9;
        private const int CommonAppDataWithoutVerification = 0x4023;
        private const string SystemDrivePrefix = @"%SystemDrive%\";
        private static readonly SecurityIdentifier Administrators =
            new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
        private static readonly SecurityIdentifier LocalSystem =
            new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHGetFolderPath(IntPtr window, int folder, IntPtr token,
            uint flags, StringBuilder path);

        private static string Root()
        {
            var directory = new StringBuilder(260);
            // Resolve the machine location even with the launcher's scrubbed environment.
            if (SHGetFolderPath(IntPtr.Zero, CommonAppDataWithoutVerification, IntPtr.Zero, 0, directory) != 0 ||
                directory.Length == 0)
                throw new Denied("POLICY_LOCATION_UNAVAILABLE");
            string path = directory.ToString();
            if (path.StartsWith(SystemDrivePrefix, StringComparison.OrdinalIgnoreCase)) {
                string drive = Path.GetPathRoot(Environment.SystemDirectory);
                if (String.IsNullOrEmpty(drive)) throw new Denied("POLICY_LOCATION_UNAVAILABLE");
                path = Path.Combine(drive, path.Substring(SystemDrivePrefix.Length));
            }
            if (path.IndexOf('%') >= 0) throw new Denied("POLICY_LOCATION_UNAVAILABLE");
            return Path.Combine(path, "AI-Assistant", "Policy");
        }

        private static void ProtectedAcl(FileSystemSecurity security)
        {
            var descriptor = new RawSecurityDescriptor(security.GetSecurityDescriptorBinaryForm(), 0);
            if (!Privileged(descriptor.Owner) || descriptor.DiscretionaryAcl == null)
                throw new Denied("TRUST_STORE_UNPROTECTED");
            foreach (GenericAce entry in descriptor.DiscretionaryAcl) {
                var ace = entry as CommonAce;
                if (ace == null || ace.IsCallback) throw new Denied("TRUST_STORE_UNPROTECTED");
                if (ace.AceQualifier == AceQualifier.AccessDenied) continue;
                if (ace.AceQualifier != AceQualifier.AccessAllowed ||
                    (!Privileged(ace.SecurityIdentifier) && (unchecked((uint)ace.AccessMask) & ~ReadOnly) != 0))
                    throw new Denied("TRUST_STORE_UNPROTECTED");
            }
        }

        private static bool Privileged(SecurityIdentifier sid)
        {
            return Administrators.Equals(sid) || LocalSystem.Equals(sid);
        }

        private static byte[] ReadProtected(string name, int limit)
        {
            string root = Root();
            string path = Path.Combine(root, name);
            using (var stream = WindowsInspection.OpenPinned(path, limit)) {
                ProtectedAcl(Directory.GetAccessControl(Path.GetDirectoryName(root)));
                ProtectedAcl(Directory.GetAccessControl(root));
                if (name.StartsWith(@"evidence\", StringComparison.Ordinal))
                    ProtectedAcl(Directory.GetAccessControl(Path.GetDirectoryName(path)));
                ProtectedAcl(stream.GetAccessControl());
                return Program.ReadLimited(stream, limit);
            }
        }

        private static Dictionary<string, object> ReadDecision(Dictionary<string, object> query)
        {
            string operation = Program.Text(query, "operation", 32);
            string subject = Program.Text(query, "subject");
            string slot = operation + "-" + WindowsInspection.Hash(Program.Utf8.GetBytes(subject)) + ".p7m";
            var trustedCertificate = ReadProtected("owner.cer", 16384);
            var signature = new SignedCms();
            try {
                signature.Decode(ReadProtected(slot, 262144));
                if (signature.SignerInfos.Count != 1) throw new Denied("OWNER_SIGNATURE_INVALID");
                var signer = signature.SignerInfos[0].Certificate;
                if (signer == null || !signer.RawData.SequenceEqual(trustedCertificate) ||
                    signer.NotBefore.ToUniversalTime() > DateTime.UtcNow ||
                    signer.NotAfter.ToUniversalTime() <= DateTime.UtcNow)
                    throw new Denied("OWNER_SIGNATURE_INVALID");
                signature.CheckSignature(true);
            } catch (System.Security.Cryptography.CryptographicException) {
                throw new Denied("OWNER_SIGNATURE_INVALID");
            }
            return Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(signature.ContentInfo.Content)));
        }

        private static void BindDecision(Dictionary<string, object> query, Dictionary<string, object> approval, string hostId)
        {
            if (Program.Number(approval, "schema") != 1 ||
                Program.Digest(approval, "host") != hostId ||
                Program.Text(approval, "operation") != Program.Text(query, "operation") ||
                Program.Text(approval, "subject") != Program.Text(query, "subject") ||
                Program.Digest(approval, "configuration") != Program.Digest(query, "digest"))
                throw new Denied("OWNER_SCOPE_CHANGED");
            DateTimeOffset issued, expires;
            if (!DateTimeOffset.TryParseExact(Program.Text(approval, "issued_at"), "yyyy-MM-dd'T'HH:mm:ss'Z'",
                    CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out issued) ||
                !DateTimeOffset.TryParseExact(Program.Text(approval, "expires_at"), "yyyy-MM-dd'T'HH:mm:ss'Z'",
                    CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out expires) ||
                issued > DateTimeOffset.UtcNow || expires <= DateTimeOffset.UtcNow ||
                expires - issued > TimeSpan.FromDays(7))
                throw new Denied("OWNER_DECISION_EXPIRED");
        }

        private static void RequireReports(Dictionary<string, object> query, Dictionary<string, object> approval)
        {
            var kinds = new List<string> { "owner_decision", "local_net_01_report", "local_net_02_report" };
            string operation = Program.Text(query, "operation");
            if (operation == "direct_isolation") {
                if (Program.Text(approval, "mode") == "chat") kinds.Add("hw_01_report");
            } else {
                if (operation == "ollama" || operation == "direct_chat_manifest") kinds.Add("hw_01_report");
                if (operation == "voice_ready" || operation == "voice_child") kinds.Add("voice_02_report");
            }
            foreach (var kind in kinds) {
                string digest = Program.Digest(approval, kind);
                byte[] reportBytes = ReadProtected(@"evidence\" + digest + ".json", 262144);
                if (WindowsInspection.Hash(reportBytes) != digest)
                    throw new Denied("REPORT_CHANGED");
                if (kind == "hw_01_report" && (operation == "direct_chat_manifest" || operation == "direct_isolation")) {
                    ValidateDirectQualification(reportBytes);
                    var envelope = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(reportBytes)));
                    var evidence = Program.Object(Program.Object(envelope["report"])["direct_contract"]);
                    var manifest = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(ReadProtected("direct.json", 16384))));
                    if (Program.Digest(evidence, "worker_sha256") != Program.Digest(manifest, "executable") ||
                        Program.Digest(evidence, "model_sha256") != Program.Digest(manifest, "weights") ||
                        Program.Text(evidence, "production_lpac_sid") != Program.Text(manifest, "lpac_sid") ||
                        Program.Digest(evidence, "host_sha256") != WindowsInspection.HostId())
                        throw new Denied("DIRECT_QUALIFICATION_IDENTITY_CHANGED");
                }
            }
            if (kinds.Select(kind => Program.Digest(approval, kind)).Distinct().Count() != kinds.Count)
                throw new Denied("REPORT_INVALID");
        }

        private static string VerifyArtifact(Dictionary<string, object> artifact)
        {
            string path = Program.Text(artifact, "path");
            var actual = WindowsInspection.HashFile(path);
            if (actual.length != Program.Number(artifact, "length") ||
                actual.sha256 != Program.Digest(artifact, "sha256"))
                throw new Denied("ARTIFACT_CHANGED");
            return path;
        }

        private static string VerifyInventory(Dictionary<string, object> approval, string model)
        {
            string modelStore = Program.Text(approval, "model_store");
            string[] tag = model.Split(':');
            string manifestPath = Path.Combine(modelStore, "manifests", "registry.ollama.ai", "library", tag[0], tag[1]);
            byte[] manifest;
            using (var stream = WindowsInspection.OpenPinned(manifestPath, 262144))
                manifest = Program.ReadLimited(stream, 262144);
            string manifestDigest = Program.Digest(approval, "manifest_sha256");
            if (WindowsInspection.Hash(manifest) != manifestDigest)
                throw new Denied("MANIFEST_CHANGED");
            var parsed = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(manifest)));
            if (!parsed.ContainsKey("schemaVersion") || !parsed.ContainsKey("mediaType") ||
                !parsed.ContainsKey("config") || !parsed.ContainsKey("layers") ||
                Program.Number(parsed, "schemaVersion") != 2 ||
                Program.Text(parsed, "mediaType") != "application/vnd.docker.distribution.manifest.v2+json")
                throw new Denied("MANIFEST_INVALID");
            foreach (string key in parsed.Keys) {
                if (key == "schemaVersion" || key == "mediaType" || key == "config" || key == "layers")
                    continue;
                if (key != "runner" && key != "format")
                    throw new Denied("MANIFEST_INVALID");
                var extraVal = parsed[key] as string;
                if (extraVal == null ||
                    !System.Text.RegularExpressions.Regex.IsMatch(extraVal, @"\A[A-Za-z0-9_.-]{1,64}\z"))
                    throw new Denied("MANIFEST_INVALID");
            }
            var layers = Program.ArrayField(parsed, "layers", 24);
            var modelDigests = new List<string>();
            var blobEntries = new List<object[]>();
            foreach (var item in new[] { parsed["config"] }.Concat(layers)) {
                var layer = Program.Object(item);
                if (!layer.ContainsKey("mediaType") || !layer.ContainsKey("digest") || !layer.ContainsKey("size"))
                    throw new Denied("MANIFEST_INVALID");
                foreach (string lkey in layer.Keys) {
                    if (lkey == "mediaType" || lkey == "digest" || lkey == "size")
                        continue;
                    if (lkey != "from")
                        throw new Denied("MANIFEST_INVALID");
                    var fromVal = layer[lkey] as string;
                    if (fromVal == null ||
                        fromVal.IndexOf("://", StringComparison.Ordinal) >= 0 ||
                        fromVal.IndexOf("..", StringComparison.Ordinal) >= 0 ||
                        !System.Text.RegularExpressions.Regex.IsMatch(fromVal, @"\A[A-Za-z0-9_./:-]{1,256}\z"))
                        throw new Denied("MANIFEST_INVALID");
                }
                string reference = Program.Text(layer, "digest", 71);
                if (!System.Text.RegularExpressions.Regex.IsMatch(reference, @"\Asha256:[a-f0-9]{64}\z"))
                    throw new Denied("MANIFEST_INVALID");
                var blob = WindowsInspection.HashFile(Path.Combine(modelStore, "blobs", reference.Replace(':', '-')));
                if (blob.length != Program.Number(layer, "size") || blob.sha256 != reference.Substring(7))
                    throw new Denied("MODEL_BLOB_CHANGED");
                blobEntries.Add(new object[] { blob.sha256, blob.length });
                if (Program.Text(layer, "mediaType") == "application/vnd.ollama.image.model")
                    modelDigests.Add(blob.sha256);
            }
            if (modelDigests.Count != 1 || modelDigests[0] != Program.Digest(approval, "model_artifact"))
                throw new Denied("MODEL_BLOB_CHANGED");
            string inventoryDigest = WindowsInspection.Hash(Program.Utf8.GetBytes(Program.Json.Serialize(blobEntries)));
            if (Program.Digest(approval, "inventory") != inventoryDigest)
                throw new Denied("INVENTORY_CHANGED");
            return inventoryDigest;
        }

        private static Dictionary<string, object> VerifyOllama(
            Dictionary<string, object> query,
            Dictionary<string, object> approval,
            string hostId,
            string networkPolicyDigest,
            long policyInstallTime)
        {
            int listener = WindowsInspection.OllamaListener();
            if (listener != Program.Number(approval, "process_id")) throw new Denied("LISTENER_CHANGED");
            var process = WindowsInspection.ObserveProcess(listener);
            if (process.created <= policyInstallTime) throw new Denied("PROCESS_PRECEDES_POLICY");
            var executable = Program.Object(approval["executable"]);
            string exeSha256 = Program.Digest(executable, "sha256");
            if (process.created != Program.Number(approval, "process_created") ||
                !String.Equals(process.Image, Program.Text(executable, "path"), StringComparison.OrdinalIgnoreCase) ||
                process.image_sha256 != exeSha256 ||
                process.Length != Program.Number(executable, "length") ||
                WindowsInspection.CommandDigest(listener) != Program.Digest(approval, "command_sha256"))
                throw new Denied("PROCESS_CHANGED");
            var parents = WindowsInspection.ProcessParents();
            var descendants = new HashSet<int>();
            var remaining = new Queue<int>();
            remaining.Enqueue(listener);
            while (remaining.Count != 0) {
                int parent = remaining.Dequeue();
                foreach (var candidate in parents.Where(item => item.Value == parent)) {
                    if (candidate.Key == listener || !descendants.Add(candidate.Key) || descendants.Count > 8)
                        throw new Denied("RUNNER_TREE_CHANGED");
                    remaining.Enqueue(candidate.Key);
                }
            }
            var runnerViews = new List<object>();
            var activePids = new HashSet<int> { listener };
            foreach (var item in Program.ArrayField(approval, "runners", 8)) {
                var expected = Program.Object(item);
                int pid = checked((int)Program.Number(expected, "process_id"));
                if (!descendants.Remove(pid)) throw new Denied("RUNNER_TREE_CHANGED");
                var runner = WindowsInspection.ObserveProcess(pid);
                if (runner.created <= policyInstallTime) throw new Denied("PROCESS_PRECEDES_POLICY");
                string runnerSha = Program.Digest(expected, "sha256");
                if (runner.created != Program.Number(expected, "process_created") ||
                    runner.image_sha256 != runnerSha ||
                    !String.Equals(runner.Image, Program.Text(expected, "path"), StringComparison.OrdinalIgnoreCase) ||
                    WindowsInspection.CommandDigest(pid) != Program.Digest(expected, "command_sha256"))
                    throw new Denied("RUNNER_CHANGED");
                activePids.Add(pid);
                runnerViews.Add(new Dictionary<string, object> {
                    { "pid", runner.pid },
                    { "created", runner.created },
                    { "image", runner.Image.ToLowerInvariant() },
                    { "executable_sha256", runner.image_sha256 }
                });
            }
            if (descendants.Count != 0) throw new Denied("RUNNER_TREE_CHANGED");
            WindowsInspection.VerifyProcessSockets(activePids, listener);
            string inventoryDigest = VerifyInventory(approval, Program.Text(query, "subject"));

            var runtimeIdentity = new Dictionary<string, object> {
                { "host", hostId },
                { "executable", exeSha256 },
                { "manifest", Program.Digest(approval, "manifest_sha256") },
                { "inventory", inventoryDigest },
                { "model_artifact", Program.Digest(approval, "model_artifact") },
                { "configuration", Program.Digest(query, "digest") },
                { "network_policy", networkPolicyDigest },
                { "process_id", process.pid },
                { "process_created", process.created }
            };
            var approvalOut = new Dictionary<string, object> {
                { "identity", runtimeIdentity },
                { "local_net_01_report", Program.Digest(approval, "local_net_01_report") },
                { "local_net_02_report", Program.Digest(approval, "local_net_02_report") },
                { "owner_decision", Program.Digest(approval, "owner_decision") },
                { "issued_at", Program.Text(approval, "issued_at") },
                { "expires_at", Program.Text(approval, "expires_at") }
            };
            string operation = Program.Text(query, "operation");
            if (operation == "ollama")
                approvalOut["hw_01_report"] = Program.Digest(approval, "hw_01_report");

            return new Dictionary<string, object> {
                { "nonce", Program.Digest(query, "nonce") },
                { "operation", operation },
                { "subject", Program.Text(query, "subject") },
                { "digest", Program.Digest(query, "digest") },
                { "observed", runtimeIdentity },
                { "observed_at", DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture) },
                { "listener_image", process.Image.ToLowerInvariant() },
                { "runners", runnerViews.ToArray() },
                { "approval", approvalOut }
            };
        }

        private static Dictionary<string, object> VerifyVoice(
            Dictionary<string, object> query,
            Dictionary<string, object> approval)
        {
            byte[] raw = ReadProtected("voice-enrollment.json", 16384);
            if (WindowsInspection.Hash(raw) != Program.Digest(query, "digest"))
                throw new Denied("VOICE_ENROLLMENT_CHANGED");
            var voice = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(raw)));
            string model = Program.Text(voice, "model");
            if (Program.Text(voice, "whisper_release") != "v1.8.4" ||
                (model != "ggml-tiny.en.bin" && model != "ggml-base.en.bin"))
                throw new Denied("VOICE_ENROLLMENT_INVALID");
            string root = Program.Text(voice, "artifact_directory");
            object modelDirectory;
            string modelRoot = voice.TryGetValue("model_directory", out modelDirectory) &&
                modelDirectory != null ? Program.Text(voice, "model_directory") : root;
            string whisper = Path.Combine(root, "whisper-cli.exe");
            if (WindowsInspection.HashFile(whisper).sha256 != Program.Digest(voice, "executable_sha256") ||
                WindowsInspection.HashFile(Path.Combine(modelRoot, model)).sha256 != Program.Digest(voice, "model_sha256"))
                throw new Denied("VOICE_ARTIFACT_CHANGED");
            var expected = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var item in Program.ArrayField(voice, "dll_sha256", 32)) {
                var dll = item as object[];
                if (dll == null || dll.Length != 2 || !(dll[0] is string) || !(dll[1] is string))
                    throw new Denied("VOICE_ENROLLMENT_INVALID");
                string name = (string)dll[0];
                if (!System.Text.RegularExpressions.Regex.IsMatch(name, @"\A[A-Za-z0-9_.-]+\.dll\z",
                    System.Text.RegularExpressions.RegexOptions.IgnoreCase) || !expected.Add(name) ||
                    WindowsInspection.HashFile(Path.Combine(root, name)).sha256 != (string)dll[1])
                    throw new Denied("VOICE_ARTIFACT_CHANGED");
            }
            if (!expected.SetEquals(Directory.GetFiles(root, "*.dll").Select(Path.GetFileName)))
                throw new Denied("VOICE_ARTIFACT_CHANGED");

            object sapiExeObj;
            string sapiHostPath = null;
            if (voice.TryGetValue("sapi_host_executable", out sapiExeObj) && sapiExeObj != null) {
                sapiHostPath = Program.Text(voice, "sapi_host_executable");
                if (WindowsInspection.HashFile(sapiHostPath).sha256 != Program.Digest(voice, "sapi_host_sha256"))
                    throw new Denied("VOICE_ARTIFACT_CHANGED");
            }

            string enrolledExecutable = VerifyArtifact(Program.Object(approval["executable"]));
            string operation = Program.Text(query, "operation");
            if (operation == "voice_child") {
                string target = Program.Text(query, "subject");
                bool matchesWhisper = String.Equals(target, whisper, StringComparison.OrdinalIgnoreCase);
                bool matchesSapiHost = sapiHostPath != null &&
                    String.Equals(target, sapiHostPath, StringComparison.OrdinalIgnoreCase);
                if ((!matchesWhisper && !matchesSapiHost) ||
                    !String.Equals(enrolledExecutable, target, StringComparison.OrdinalIgnoreCase))
                    throw new Denied("VOICE_CHILD_UNENROLLED");
            } else if (!String.Equals(enrolledExecutable, whisper, StringComparison.OrdinalIgnoreCase)) {
                throw new Denied("VOICE_CHILD_UNENROLLED");
            }

            var result = new Dictionary<string, object> {
                { "nonce", Program.Digest(query, "nonce") },
                { "operation", operation },
                { "subject", Program.Text(query, "subject") },
                { "digest", Program.Digest(query, "digest") },
                { "local_net_01_report", Program.Digest(approval, "local_net_01_report") },
                { "local_net_02_report", Program.Digest(approval, "local_net_02_report") },
                { "owner_decision", Program.Digest(approval, "owner_decision") },
                { "observed_at", DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture) },
                { "expires_at", Program.Text(approval, "expires_at") }
            };
            if (operation == "voice_ready" || operation == "voice_child")
                result["voice_02_report"] = Program.Digest(approval, "voice_02_report");
            return result;
        }

        private static Dictionary<string, object> VerifyDirectIsolation(Dictionary<string, object> query)
        {
            string pidText = Program.Text(query, "process_id", 16);
            int pid;
            if (!Int32.TryParse(pidText, NumberStyles.None, CultureInfo.InvariantCulture, out pid) || pid <= 0)
                throw new Denied("QUERY_INVALID");
            var decision = ReadDecision(query);
            string hostId = WindowsInspection.HostId();
            string manifestSha = WindowsInspection.Hash(ReadProtected("direct.json", 16384));
            if (Program.Number(decision, "schema") != 1 ||
                Program.Digest(decision, "host") != hostId ||
                Program.Text(decision, "operation") != "direct_isolation" ||
                Program.Text(decision, "subject") != Program.Text(query, "subject") ||
                Program.Digest(decision, "configuration") != manifestSha)
                throw new Denied("OWNER_SCOPE_CHANGED");
            DateTimeOffset issued, expires;
            if (!DateTimeOffset.TryParseExact(Program.Text(decision, "issued_at"), "yyyy-MM-dd'T'HH:mm:ss'Z'",
                    CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out issued) ||
                !DateTimeOffset.TryParseExact(Program.Text(decision, "expires_at"), "yyyy-MM-dd'T'HH:mm:ss'Z'",
                    CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out expires) ||
                issued > DateTimeOffset.UtcNow || expires <= DateTimeOffset.UtcNow ||
                expires - issued > TimeSpan.FromDays(7))
                throw new Denied("OWNER_DECISION_EXPIRED");
            RequireReports(query, decision);

            string mode = Program.Text(decision, "mode", 16);
            bool isChat = mode == "chat";
            if (!isChat && mode != "screen")
                throw new Denied("OWNER_SCOPE_CHANGED");
            long stopGeneration = -1;
            if (isChat) {
                object dGenObj;
                if (!decision.TryGetValue("stop_generation", out dGenObj) ||
                    (!(dGenObj is int) && !(dGenObj is long)))
                    throw new Denied("OWNER_SCOPE_CHANGED");
                stopGeneration = Convert.ToInt64(dGenObj, CultureInfo.InvariantCulture);
                if (stopGeneration < 0) throw new Denied("OWNER_SCOPE_CHANGED");
            }

            byte[] directBytes = ReadProtected("direct.json", 16384);
            var manifest = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(directBytes)));
            string expectedExe = Program.Digest(manifest, "executable");
            string expectedWeights = Program.Digest(manifest, "weights");
            string expectedTemplate = Program.Digest(manifest, "template");
            string expectedSid = Program.Text(manifest, "lpac_sid", 96);
            if (!System.Text.RegularExpressions.Regex.IsMatch(expectedSid, @"\AS-1-15-2-\d+(-\d+){6}\z") ||
                expectedSid != Program.Text(decision, "lpac_sid", 96) ||
                expectedExe != Program.Digest(decision, "executable") ||
                expectedWeights != Program.Digest(decision, "weights") ||
                expectedTemplate != Program.Digest(decision, "template"))
                throw new Denied("DIRECT_CHANGED");
            if (isChat) {
                object mGenObj;
                if (!manifest.TryGetValue("stop_generation", out mGenObj) ||
                    (!(mGenObj is int) && !(mGenObj is long)) ||
                    Convert.ToInt64(mGenObj, CultureInfo.InvariantCulture) != stopGeneration ||
                    Program.Digest(manifest, "owner_sha256") != Program.Digest(decision, "owner_sha256"))
                    throw new Denied("DIRECT_SCOPE");
            }
            string expectedBinding = WindowsInspection.Hash(Program.Utf8.GetBytes(string.Format(
                CultureInfo.InvariantCulture,
                "{0}/{1}/{2}/{3}/{4}",
                manifestSha, pid, expectedSid, isChat ? "True" : "False", stopGeneration)));
            if (expectedBinding != Program.Digest(query, "digest"))
                throw new Denied("OWNER_SCOPE_CHANGED");

            string root = Root();
            string directDir = Path.Combine(root, "DirectQ25");
            string workerPath = Path.Combine(directDir, "DirectWorker.exe");
            string modelPath = Path.Combine(directDir, "model.gguf");
            ProtectedAcl(Directory.GetAccessControl(directDir));
            using (var ws = WindowsInspection.OpenPinned(workerPath, 64 * 1024 * 1024))
                ProtectedAcl(ws.GetAccessControl());
            using (var ms = WindowsInspection.OpenPinned(modelPath, 8L * 1024 * 1024 * 1024))
                ProtectedAcl(ms.GetAccessControl());
            if (WindowsInspection.HashFile(workerPath).sha256 != expectedExe ||
                WindowsInspection.HashFile(modelPath).sha256 != expectedWeights)
                throw new Denied("ARTIFACT_CHANGED");
            string observedTemplate = WindowsInspection.ExtractGgufTemplateSha256(modelPath);
            if (observedTemplate != expectedTemplate)
                throw new Denied("TEMPLATE_CHANGED");

            var procView = WindowsInspection.InspectLpacWorker(pid, expectedSid, workerPath, expectedExe);
            return new Dictionary<string, object> {
                { "nonce", Program.Digest(query, "nonce") },
                { "operation", "direct_isolation" },
                { "subject", Program.Text(query, "subject") },
                { "digest", Program.Digest(query, "digest") },
                { "observed_at", DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture) },
                { "expires_at", Program.Text(decision, "expires_at") },
                { "process_id", procView.pid },
                { "process_created", procView.process_created },
                { "app_container_sid", procView.app_container_sid },
                { "capabilities_count", procView.capabilities_count },
                { "no_child_process", procView.no_child_process },
                { "in_job", procView.in_job },
                { "handle_count", procView.handle_count },
                { "zero_sockets", procView.zero_sockets },
                { "template_sha256", observedTemplate },
                { "lpac_enforced", procView.lpac_enforced },
                { "pre_execution_enforced", true }
            };
        }

        internal static Dictionary<string, object> Observe(Dictionary<string, object> query)
        {
            string operation = Program.Text(query, "operation");
            // This operation authenticates enrollment only. It never admits a process.
            if (operation == "direct_screen_manifest" || operation == "direct_chat_manifest") {
                var decision = ReadDecision(query);
                BindDecision(query, decision, WindowsInspection.HostId());
                RequireReports(query, decision);
                string digest = WindowsInspection.Hash(ReadProtected("direct.json", 16384));
                if (digest != Program.Digest(query, "digest")) throw new Denied("DIRECT_CHANGED");
                var result = new Dictionary<string, object>(query);
                result["expires_at"] = Program.Text(decision, "expires_at");
                return result;
            }
            if (operation == "direct_isolation")
                return VerifyDirectIsolation(query);
            if (operation == "voice_qualification" || operation == "voice_ready" ||
                operation == "voice_child")
                return VerifyStandaloneVoice(query);
            RequireCommissionedIsolation();
            return ObserveAudit(query);
        }

        internal static Dictionary<string, object> Audit(Dictionary<string, object> query)
        {
            string operation = Program.Text(query, "operation");
            if (operation == "direct_isolation")
                return VerifyDirectIsolation(query);
            if (operation == "voice_qualification" || operation == "voice_ready" ||
                operation == "voice_child")
                return VerifyStandaloneVoice(query);
            var observation = ObserveAudit(query);
            RequireCommissionedIsolation();
            return observation;
        }

        private static Dictionary<string, object> VerifyStandaloneVoice(Dictionary<string, object> query)
        {
            string hostId = WindowsInspection.HostId();
            var approval = ReadDecision(query);
            BindDecision(query, approval, hostId);
            RequireReports(query, approval);
            return VerifyVoice(query, approval);
        }

        private static void RequireCommissionedIsolation()
        {
            // Fingerprint equality and process/socket snapshots do not prove confinement.
            // Missing runner AppIds, broad loopback permits and future-child races remain.
            // No receipt, administrator token or audit mode may bypass this release gate.
            throw new Denied("EFFECTIVE_ISOLATION_UNPROVEN");
        }

        private static Dictionary<string, object> ObserveAudit(Dictionary<string, object> query)
        {
            string hostId = WindowsInspection.HostId();
            var approval = ReadDecision(query);
            BindDecision(query, approval, hostId);
            RequireReports(query, approval);
            var filters = Program.ArrayField(approval, "filters", 32);
            if (filters.Length == 0) throw new Denied("WFP_FILTER_UNAVAILABLE");
            var expected = new Dictionary<Guid, string>();
            foreach (var item in filters) {
                var rule = Program.Object(item);
                Guid key;
                if (!Guid.TryParseExact(Program.Text(rule, "key"), "D", out key) || expected.ContainsKey(key))
                    throw new Denied("WFP_ENROLLMENT_INVALID");
                expected.Add(key, Program.Digest(rule, "sha256"));
            }
            SortedDictionary<string, string> observed;
            long installTime = WindowsInspection.VerifyEffectiveWfpIsolation(expected, out observed);
            string policy = WindowsInspection.Hash(Program.Utf8.GetBytes(Program.Json.Serialize(observed)));
            if (policy != Program.Digest(approval, "network_policy"))
                throw new Denied("WFP_POLICY_DRIFT");
            if (Program.Text(query, "operation").StartsWith("ollama", StringComparison.Ordinal))
                return VerifyOllama(query, approval, hostId, policy, installTime);
            return VerifyVoice(query, approval);
        }
    }
}
