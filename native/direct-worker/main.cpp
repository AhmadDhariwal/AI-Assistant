// One Qwen2.5 screening turn. Parent pins model.gguf and owns cancellation via Job.
#include <llama.h>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <io.h>
#include <string>
#include <vector>

static bool frame(const char * data, uint32_t size) {
    return fwrite(&size, 4, 1, stdout) == 1 &&
           fwrite(data, 1, size, stdout) == size && fflush(stdout) == 0;
}

static int generate(llama_model * model, llama_context * ctx, const std::string & prompt) {
    const auto * vocab = llama_model_get_vocab(model);
    const char * tmpl = llama_model_chat_template(model, nullptr);
    if (!tmpl || !strstr(tmpl, "<|im_start|>")) return 2;
    llama_chat_message message{"user", prompt.c_str()};
    char formatted[8192];
    int length = llama_chat_apply_template(tmpl, &message, 1, true, formatted, sizeof formatted);
    if (length <= 0 || length > int(sizeof formatted)) return 3;
    std::vector<llama_token> tokens(2048 - 128);
    int count = llama_tokenize(vocab, formatted, length, tokens.data(), int(tokens.size()), true, true);
    if (count <= 0) return 4;
    auto batch = llama_batch_get_one(tokens.data(), count);
    llama_token token;
    for (int step = 0; step < 128; ++step) {
        if (llama_decode(ctx, batch) != 0) return 5;
        auto * logits = llama_get_logits_ith(ctx, -1);
        if (!logits) return 6;
        token = 0;
        for (int i = 1; i < llama_vocab_n_tokens(vocab); ++i)
            if (logits[i] > logits[token]) token = i;
        if (llama_vocab_is_eog(vocab, token)) return frame("", 0) ? 0 : 7;
        char piece[128];
        int n = llama_token_to_piece(vocab, token, piece, sizeof piece, 0, false);
        if (n <= 0 || n > int(sizeof piece) || !frame(piece, n)) return 8;
        batch = llama_batch_get_one(&token, 1);
    }
    return 9; // Truncation is not a completed turn.
}

int main() {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    char magic[4];
    uint32_t size;
    if (fread(magic, 1, 4, stdin) != 4 || memcmp(magic, "Q25A", 4) ||
        fread(&size, 4, 1, stdin) != 1 || !size || size > 4000) return 1;
    std::string prompt(size, ' ');
    if (fread(prompt.data(), 1, size, stdin) != size || getchar() != EOF ||
        prompt.find('\0') != std::string::npos || prompt.find("<|") != std::string::npos) return 1;
    llama_backend_init();
    auto params = llama_model_default_params();
    params.n_gpu_layers = 0;
    params.use_mmap = false;
    auto * model = llama_model_load_from_file("model.gguf", params);
    if (!model) return 10;
    auto options = llama_context_default_params();
    options.n_ctx = options.n_batch = 2048;
    options.n_threads = options.n_threads_batch = 2;
    auto * ctx = llama_init_from_model(model, options);
    int result = ctx ? generate(model, ctx, prompt) : 11;
    if (ctx) llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
    return result;
}
