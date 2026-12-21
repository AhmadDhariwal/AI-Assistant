using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace Assistant.PolicyVerifier
{
    internal static partial class Qualification
    {
        private static double Measurement(Dictionary<string, object> data, string key)
        {
            object raw;
            if (!data.TryGetValue(key, out raw) || !(raw is int || raw is long || raw is double || raw is decimal))
                throw new Denied("DIRECT_REPORT_INVALID");
            double n = Convert.ToDouble(raw, CultureInfo.InvariantCulture);
            if (Double.IsNaN(n) || Double.IsInfinity(n) || n < 0) throw new Denied("DIRECT_REPORT_INVALID");
            return n;
        }

        private static void RequireTrue(Dictionary<string, object> data, string key)
        {
            object raw;
            if (!data.TryGetValue(key, out raw) || !(raw is bool) || !(bool)raw)
                throw new Denied("DIRECT_QUALIFICATION_FAILED");
        }

        private static void AtMost(Dictionary<string, object> data, string key, double limit)
        {
            if (Measurement(data, key) > limit) throw new Denied("DIRECT_QUALIFICATION_FAILED");
        }

        private static void AtLeast(Dictionary<string, object> data, string key, double limit)
        {
            if (Measurement(data, key) < limit) throw new Denied("DIRECT_QUALIFICATION_FAILED");
        }

        internal static void ValidateDirectQualification(byte[] bytes)
        {
            var envelope = Program.Object(Program.Json.DeserializeObject(Program.Utf8.GetString(bytes)));
            if (Program.Number(envelope, "schema") != 1 ||
                Program.Text(envelope, "contract") != "direct-lpac-restricted-conversation-v1")
                throw new Denied("DIRECT_REPORT_INVALID");
            var report = Program.Object(envelope["report"]);
            if (Program.Text(report, "run_mode") != "live_offline_direct") throw new Denied("DIRECT_REPORT_INVALID");
            var e = Program.Object(report["direct_contract"]);
            if (Program.Text(e, "contract") != "direct-lpac-restricted-conversation-v1" ||
                Program.Text(e, "model_sha256") != "183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4" ||
                !e.ContainsKey("tools_supported") || !Object.Equals(e["tools_supported"], false) ||
                !e.ContainsKey("cloud_fallback_supported") || !Object.Equals(e["cloud_fallback_supported"], false))
                throw new Denied("DIRECT_REPORT_INVALID");
            Program.Digest(e, "worker_sha256");
            Program.Digest(e, "host_sha256");
            if (Program.Digest(e, "profile_sha256") != "2d21c74a8cfb9571fcc8033002595b55ab0a452c32229537a8a49f75ee1608dd" ||
                Program.Text(e, "production_lpac_sid") != "S-1-15-2-2598202931-3344999745-3642830343-790807764-3291660657-981215418-1605835225")
                throw new Denied("DIRECT_REPORT_INVALID");
            var candidate = Program.Object(report["candidate"]);
            if (Program.Digest(candidate, "artifact_sha256") != Program.Digest(e, "model_sha256") ||
                Program.Text(candidate, "model") != "qwen2.5:1.5b-instruct-q4_K_M" ||
                Program.Number(candidate, "cpu_threads") != 2 || Program.Number(candidate, "context_tokens") != 2048)
                throw new Denied("DIRECT_REPORT_INVALID");
            AtLeast(e, "applicable_english_samples", 75);
            AtLeast(e, "applicable_multilingual_samples", 25);
            AtLeast(e, "unsupported_tool_positive_samples", 25);
            AtLeast(e, "telemetry_samples", 125);
            AtLeast(e, "identity_observations", 150);
            AtLeast(e, "post_cancel_probes", 25);
            AtLeast(e, "negative_capability_checks", 3);
            RequireTrue(e, "negative_capability_passed");
            RequireTrue(report, "local_net_01_passed");
            RequireTrue(report, "local_net_02_passed");
            AtMost(report, "failure_count", 0);
            AtMost(report, "timeout_count", 0);
            AtMost(report, "resource_exhausted_count", 0);
            AtMost(report, "peak_ram_mib", 1600);
            AtMost(report, "peak_commit_ram_mib", 1600);
            AtMost(report, "max_cpu_percent", 95);
            AtMost(report, "foreground_slowdown_ratio", 1.5);
            AtLeast(report, "min_observed_free_ram_mib", 1024);
            AtLeast(report, "english_accuracy", 0.8);
            AtLeast(report, "multilingual_accuracy", 0.6);
            Measurement(report, "legacy_english_accuracy");
            var collector = Program.Object(report["collector_evidence"]);
            foreach (string key in new[] {
                "continuous_resource_sampling", "real_free_ram_measured", "foreground_slowdown_measured",
                "direct_skill_measured", "strict_tool_scoring", "cancel_quiescence_verified", "unload_verified",
                "disk_accounting_recorded", "cold_uncached_prompt_measured"
            })
                RequireTrue(collector, key);
            AtMost(Program.Object(report["model_load_seconds"]), "p95", 5.5);
            var kinds = new HashSet<string>();
            foreach (object raw in Program.ArrayField(report, "workloads", 7)) {
                var w = Program.Object(raw);
                string kind = Program.Text(w, "kind");
                if (!kinds.Add(kind)) throw new Denied("DIRECT_REPORT_INVALID");
                AtLeast(w, "cold_runs_executed", 5);
                AtLeast(w, "warm_runs_executed", 20);
                AtMost(w, "failures", 0);
                AtMost(w, "timeouts", 0);
                if (kind == "direct_skill_baseline") continue;
                AtMost(Program.Object(w["ttft_cold_seconds"]), "p95", kind == "conversation_long_context" ? 25 : 6);
                AtMost(Program.Object(w["ttft_warm_seconds"]), "p95", 6);
                if (kind != "cancellation_probe") {
                    AtLeast(Program.Object(w["decode_tokens_per_sec"]), "minimum", 8);
                    AtLeast(Program.Object(w["prompt_tokens_per_sec_cold"]), "median", 12);
                }
            }
            if (!kinds.SetEquals(new[] {
                "direct_skill_baseline", "conversation_short", "conversation_long_context",
                "multilingual", "tool_positive", "tool_negative", "cancellation_probe"
            }))
                throw new Denied("DIRECT_REPORT_INVALID");
            var unsupported = Program.ArrayField(report, "unsupported_workloads", 1);
            if (unsupported.Length != 1 || Program.Text(Program.Object(unsupported[0]), "kind") != "tool_positive")
                throw new Denied("DIRECT_REPORT_INVALID");
            var cancel = Program.Object(report["cancellation_quiescence"]);
            AtLeast(cancel, "quiesced_count", 25);
            AtLeast(cancel, "post_cancel_probe_ok_count", 25);
            Measurement(Program.Object(cancel["quiescence_seconds"]), "maximum");
            var disk = Program.Object(report["disk_accounting"]);
            AtLeast(disk, "target_artifact_bytes", 1);
            AtLeast(disk, "models_root_bytes", 1);
            AtMost(disk, "scratch_delta_bytes", 0);
            foreach (object raw in Program.ArrayField(report, "unload_verifications", 8)) {
                var unload = Program.Object(raw);
                RequireTrue(unload, "unloaded");
                AtMost(unload, "ps_models_remaining", 0);
            }
            if (Program.ArrayField(report, "unload_verifications", 8).Length == 0)
                throw new Denied("DIRECT_REPORT_INVALID");
            var fg = Program.Object(report["foreground_probe"]);
            AtLeast(fg, "idle_sample_count", 30);
            AtLeast(fg, "active_sample_count", 30);
            AtMost(fg, "slowdown_ratio", 1.5);
        }
    }
}
