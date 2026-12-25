// One bounded local inference turn. Parent pins model.gguf and owns cancellation via Job.
#include <llama.h>
#include <windows.h>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <io.h>
#include <string>
#include <vector>

static constexpr uint16_t FLAG_NO_THINK = 1;
static constexpr uint16_t FLAG_STOP_AT_LIMIT = 2;
static constexpr uint16_t FLAG_REPEAT_PENALTY = 4;
static double load_ms = 0, prefill_ms = 0, decode_ms = 0;
static int prompt_count = 0, generated_count = 0;
static double clock_ms() {
    LARGE_INTEGER now, frequency;
    QueryPerformanceCounter(&now); QueryPerformanceFrequency(&frequency);
    return double(now.QuadPart) * 1000.0 / double(frequency.QuadPart);
}

static bool frame(const char * data, uint32_t size) {
    return fwrite(&size, 4, 1, stdout) == 1 &&
           fwrite(data, 1, size, stdout) == size && fflush(stdout) == 0;
}

static bool has_forbidden_marker(const std::string & text) {
    return text.find('\0') != std::string::npos ||
           text.find("<|") != std::string::npos ||
           text.find("<start_of_turn>") != std::string::npos ||
           text.find("<end_of_turn>") != std::string::npos;
}

static int generate(
    llama_model * model,
    llama_context * ctx,
    const std::vector<llama_chat_message> & messages,
    uint16_t max_tokens,
    uint16_t flags
) {
    const auto * vocab = llama_model_get_vocab(model);
    const char * tmpl = llama_model_chat_template(model, nullptr);
    if (!tmpl || (!strstr(tmpl, "<|im_start|>") && !strstr(tmpl, "<start_of_turn>"))) return 2;

    int needed = llama_chat_apply_template(tmpl, messages.data(), messages.size(), true, nullptr, 0);
    if (needed <= 0 || needed > 32768) return 3;
    std::vector<char> formatted(size_t(needed) + 1);
    int length = llama_chat_apply_template(tmpl, messages.data(), messages.size(), true, formatted.data(), int(formatted.size()));
    if (length <= 0 || length >= int(formatted.size())) return 3;

    std::string prompt(formatted.data(), size_t(length));
    if ((flags & FLAG_NO_THINK) && strstr(tmpl, "<think>")) {
        prompt.append("<think>\n\n</think>\n\n");
    }
    if (prompt.size() > 32768) return 3;

    const int n_ctx = int(llama_n_ctx(ctx));
    if (max_tokens == 0 || int(max_tokens) >= n_ctx) return 4;
    std::vector<llama_token> tokens(size_t(n_ctx - int(max_tokens)));
    int count = llama_tokenize(
        vocab, prompt.data(), int(prompt.size()), tokens.data(), int(tokens.size()), true, true
    );
    if (count <= 0) return 4;
    prompt_count = count;

    auto batch = llama_batch_get_one(tokens.data(), count);
    llama_token token;
    const int n_vocab = llama_vocab_n_tokens(vocab);
    std::vector<llama_token> recent;
    recent.reserve(64);
    for (int step = 0; step < int(max_tokens); ++step) {
        double started = clock_ms();
        if (llama_decode(ctx, batch) != 0) return 5;
        if (step == 0) prefill_ms += clock_ms() - started;
        else decode_ms += clock_ms() - started;
        auto * logits = llama_get_logits_ith(ctx, -1);
        if (!logits) return 6;
        if ((flags & FLAG_REPEAT_PENALTY) && !recent.empty()) {
            // Apply deterministic repetition penalty once per unique token in the last 64 tokens.
            for (size_t k = 0; k < recent.size(); ++k) {
                llama_token seen = recent[k];
                if (seen < 0 || seen >= n_vocab) continue;
                bool duplicate = false;
                for (size_t prev = 0; prev < k; ++prev) {
                    if (recent[prev] == seen) {
                        duplicate = true;
                        break;
                    }
                }
                if (duplicate) continue;
                logits[seen] = logits[seen] > 0.0f ? (logits[seen] / 1.15f) : (logits[seen] * 1.15f);
            }
        }
        token = 0;
        for (int i = 1; i < n_vocab; ++i)
            if (logits[i] > logits[token]) token = i;
        if (llama_vocab_is_eog(vocab, token)) return frame("", 0) ? 0 : 7;
        ++generated_count;
        if (flags & FLAG_REPEAT_PENALTY) {
            if (recent.size() >= 64) recent.erase(recent.begin());
            recent.push_back(token);
        }
        char piece[128];
        int n = llama_token_to_piece(vocab, token, piece, sizeof piece, 0, false);
        if (n < 0 || n > int(sizeof piece)) return 8;
        if (n > 0 && !frame(piece, uint32_t(n))) return 8;
        batch = llama_batch_get_one(&token, 1);
    }
    if (flags & FLAG_STOP_AT_LIMIT) return frame("", 0) ? 0 : 7;
    return 9; // Truncation is not a completed turn when strict completion is requested.
}

int main() {
    llama_log_set([](ggml_log_level, const char *, void *) {}, nullptr);
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    if (fwrite("RDY1", 1, 4, stdout) != 4 || fflush(stdout)) return 1;

    char magic[4];
    if (fread(magic, 1, 4, stdin) != 4) return 1;

    bool is_dw1b = memcmp(magic, "DW1B", 4) == 0;
    bool chat = is_dw1b || memcmp(magic, "Q25B", 4) == 0;
    if (!chat && memcmp(magic, "Q25A", 4) != 0) return 1;

    uint16_t max_tokens = 128;
    uint16_t flags = 0;
    if (is_dw1b) {
        if (fread(&max_tokens, 2, 1, stdin) != 1 || fread(&flags, 2, 1, stdin) != 1) return 1;
        if (!max_tokens || max_tokens > 512) return 1;
    }

    uint32_t size = 0;
    uint32_t max_body = is_dw1b ? 8192 : 4000;
    if (fread(&size, 4, 1, stdin) != 1 || !size || size > max_body) return 1;
    std::string body(size, ' ');
    if (fread(body.data(), 1, size, stdin) != size || getchar() != EOF || ferror(stdin)) return 1;

    std::vector<std::string> storage;
    storage.reserve(32);
    std::vector<llama_chat_message> messages;
    size_t pos = 0;
    while (pos < size) {
        uint32_t length = size;
        char role = 'U';
        if (chat) {
            if (size - pos < 5 || messages.size() >= 32) return 1;
            role = body[pos++];
            memcpy(&length, body.data() + pos, 4);
            pos += 4;
            char expected = messages.empty() ? 'S' : (messages.size() % 2 ? 'U' : 'A');
            if (role != expected || !length || length > size - pos) return 1;
        }
        storage.emplace_back(body.substr(pos, length));
        const auto & text = storage.back();
        if (has_forbidden_marker(text) ||
            !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), int(length), nullptr, 0)) return 1;
        messages.push_back({role == 'S' ? "system" : role == 'U' ? "user" : "assistant", text.c_str()});
        pos += length;
    }
    if (chat && messages.size() % 2) return 1;

    llama_backend_init();
    auto params = llama_model_default_params();
    params.n_gpu_layers = 0;
    params.use_mmap = false;
    double load_started = clock_ms();
    auto * model = llama_model_load_from_file("model.gguf", params);
    load_ms = clock_ms() - load_started;
    if (!model) {
        llama_backend_free();
        return 10;
    }
    auto options = llama_context_default_params();
    options.n_ctx = options.n_batch = 2048;
    options.n_threads = options.n_threads_batch = 2;
    auto * ctx = llama_init_from_model(model, options);
    int result = ctx ? generate(model, ctx, messages, max_tokens, flags) : 11;
    if (result == 0) {
        fprintf(stderr, "DWT1 {\"model_load_ms\":%.6f,\"prefill_ms\":%.6f,\"decode_ms\":%.6f,\"prompt_tokens\":%d,\"generated_tokens\":%d}\n",
            load_ms, prefill_ms, decode_ms, prompt_count, generated_count);
        fflush(stderr);
    }
    if (ctx) llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
    return result;
}
