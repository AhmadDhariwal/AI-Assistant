// Native C++ SAPI synthesis and isolated playback host (manifest-free static UCRT x64).
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN

#include <windows.h>
#include <objbase.h>
#include <oleauto.h>
#include <mmreg.h>
#include <sapi.h>

#include <atomic>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <io.h>
#include <string>
#include <thread>
#include <unordered_map>

namespace {

constexpr size_t kMaxRequestBytes = 16384;
constexpr size_t kMaxTextChars = 4000;
constexpr size_t kMaxPcmBytes = 960000;
constexpr GUID kSpdfidWaveFormatEx = {
    0xC31ADBAE, 0x527F, 0x4FF5, {0xA2, 0x30, 0xF6, 0x2B, 0xB6, 0x1F, 0xF7, 0x0C}
};

bool fail_hr(const char * tag, HRESULT hr) {
    std::fprintf(stderr, "%s_0x%08lX\n", tag, static_cast<unsigned long>(hr));
    return false;
}

bool read_line_limited(std::string & out) {
    out.clear();
    char ch = 0;
    while (out.size() <= kMaxRequestBytes) {
        DWORD read_bytes = 0;
        if (!ReadFile(GetStdHandle(STD_INPUT_HANDLE), &ch, 1, &read_bytes, nullptr) ||
            read_bytes == 0) {
            return false;
        }
        if (out.size() >= kMaxRequestBytes) return false;
        out.push_back(ch);
        if (ch == '\n') return true;
    }
    return false;
}

void skip_ws(const std::string & s, size_t & pos) {
    while (pos < s.size() && (s[pos] == ' ' || s[pos] == '\t' || s[pos] == '\r' || s[pos] == '\n')) {
        ++pos;
    }
}

void append_utf8_cp(std::string & dst, uint32_t cp) {
    if (cp <= 0x7F) {
        dst.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
        dst.push_back(static_cast<char>(0xC0 | (cp >> 6)));
        dst.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        dst.push_back(static_cast<char>(0xE0 | (cp >> 12)));
        dst.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        dst.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
        dst.push_back(static_cast<char>(0xF0 | (cp >> 18)));
        dst.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        dst.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        dst.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
}

bool parse_hex4(const std::string & s, size_t & pos, uint32_t & val) {
    if (pos + 4 > s.size()) return false;
    val = 0;
    for (int i = 0; i < 4; ++i) {
        char c = s[pos++];
        val <<= 4;
        if (c >= '0' && c <= '9') val |= uint32_t(c - '0');
        else if (c >= 'a' && c <= 'f') val |= uint32_t(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') val |= uint32_t(c - 'A' + 10);
        else return false;
    }
    return true;
}

bool parse_json_string(const std::string & s, size_t & pos, std::string & out) {
    out.clear();
    if (pos >= s.size() || s[pos] != '"') return false;
    ++pos;
    while (pos < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[pos++]);
        if (c == '"') return true;
        if (c < 0x20 || c == 0x7F) return false;
        if (c != '\\') {
            out.push_back(static_cast<char>(c));
            continue;
        }
        if (pos >= s.size()) return false;
        char esc = s[pos++];
        switch (esc) {
            case '"': out.push_back('"'); break;
            case '\\': out.push_back('\\'); break;
            case '/': out.push_back('/'); break;
            case 'b': out.push_back('\b'); break;
            case 'f': out.push_back('\f'); break;
            case 'n': out.push_back('\n'); break;
            case 'r': out.push_back('\r'); break;
            case 't': out.push_back('\t'); break;
            case 'u': {
                uint32_t cp = 0;
                if (!parse_hex4(s, pos, cp)) return false;
                if (cp >= 0xD800 && cp <= 0xDBFF) {
                    if (pos + 2 > s.size() || s[pos] != '\\' || s[pos + 1] != 'u') return false;
                    pos += 2;
                    uint32_t low = 0;
                    if (!parse_hex4(s, pos, low) || low < 0xDC00 || low > 0xDFFF) return false;
                    cp = 0x10000 + (((cp - 0xD800) << 10) | (low - 0xDC00));
                } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                    return false;
                }
                append_utf8_cp(out, cp);
                break;
            }
            default: return false;
        }
    }
    return false;
}

bool parse_request(
    const std::string & line, std::unordered_map<std::string, std::string> & fields
) {
    size_t pos = 0;
    skip_ws(line, pos);
    if (pos >= line.size() || line[pos] != '{') return false;
    ++pos;
    skip_ws(line, pos);
    if (pos < line.size() && line[pos] == '}') return false;
    while (pos < line.size()) {
        std::string key;
        std::string val;
        if (!parse_json_string(line, pos, key)) return false;
        if (key != "voice" && key != "output" && key != "text" && key != "mode") return false;
        if (fields.count(key) != 0) return false;
        skip_ws(line, pos);
        if (pos >= line.size() || line[pos] != ':') return false;
        ++pos;
        skip_ws(line, pos);
        if (!parse_json_string(line, pos, val)) return false;
        fields.emplace(std::move(key), std::move(val));
        skip_ws(line, pos);
        if (pos >= line.size()) return false;
        if (line[pos] == '}') {
            ++pos;
            break;
        }
        if (line[pos] != ',') return false;
        ++pos;
        skip_ws(line, pos);
    }
    skip_ws(line, pos);
    return pos == line.size();
}

bool to_wide_strict(const std::string & utf8, std::wstring & wide) {
    if (utf8.empty()) return false;
    int needed = MultiByteToWideChar(
        CP_UTF8, MB_ERR_INVALID_CHARS, utf8.data(), static_cast<int>(utf8.size()), nullptr, 0
    );
    if (needed <= 0) return false;
    wide.resize(static_cast<size_t>(needed));
    int converted = MultiByteToWideChar(
        CP_UTF8,
        MB_ERR_INVALID_CHARS,
        utf8.data(),
        static_cast<int>(utf8.size()),
        &wide[0],
        needed
    );
    return converted == needed;
}

bool ascii_iequals_prefix(const std::string & s, const char * prefix) {
    size_t plen = std::strlen(prefix);
    if (s.size() <= plen) return false;
    for (size_t i = 0; i < plen; ++i) {
        char a = s[i];
        char b = prefix[i];
        if (a >= 'A' && a <= 'Z') a = char(a - 'A' + 'a');
        if (b >= 'A' && b <= 'Z') b = char(b - 'A' + 'a');
        if (a != b) return false;
    }
    return true;
}

bool valid_token_id(const std::string & value, const char * kind) {
    if (value.empty() || value.size() > 256) return false;
    std::string prefix = std::string("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\") + kind + "\\";
    if (!ascii_iequals_prefix(value, prefix.c_str())) return false;
    for (size_t i = prefix.size(); i < value.size(); ++i) {
        char c = value[i];
        bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                  c == '_' || c == '{' || c == '}' || c == ' ' || c == '.' || c == '\\' || c == '-';
        if (!ok) return false;
    }
    return true;
}

bool valid_speech_text(const std::string & utf8, std::wstring & wide) {
    if (utf8.empty()) return false;
    for (unsigned char c : utf8) {
        if ((c <= 0x08) || c == 0x0B || c == 0x0C || (c >= 0x0E && c <= 0x1F) || c == 0x7F) {
            return false;
        }
    }
    if (!to_wide_strict(utf8, wide)) return false;
    return !wide.empty() && wide.size() <= kMaxTextChars;
}

bool write_all_stdout(const void * data, size_t size) {
    const auto * ptr = static_cast<const char *>(data);
    size_t sent = 0;
    while (sent < size) {
        DWORD chunk = 0;
        DWORD remaining = static_cast<DWORD>(
            size - sent > 65536 ? 65536 : size - sent
        );
        if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), ptr + sent, remaining, &chunk, nullptr) ||
            chunk == 0) {
            return false;
        }
        sent += chunk;
    }
    return true;
}

}  // namespace

int main(int argc, char **) {
    if (argc != 1 || _isatty(_fileno(stdin))) {
        std::fprintf(stderr, "ERR_ARGS\n");
        return 1;
    }
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);

    std::string raw_line;
    if (!read_line_limited(raw_line)) {
        std::fprintf(stderr, "ERR_STDIN\n");
        return 1;
    }

    std::unordered_map<std::string, std::string> fields;
    if (!parse_request(raw_line, fields)) {
        std::fprintf(stderr, "ERR_JSON\n");
        return 1;
    }
    auto it_voice = fields.find("voice");
    auto it_output = fields.find("output");
    auto it_text = fields.find("text");
    if (it_voice == fields.end() || it_output == fields.end() || it_text == fields.end()) {
        std::fprintf(stderr, "ERR_FIELDS\n");
        return 1;
    }
    std::string mode = "play";
    auto it_mode = fields.find("mode");
    if (it_mode != fields.end()) {
        mode = it_mode->second;
        if (mode != "play" && mode != "synth_pcm") {
            std::fprintf(stderr, "ERR_MODE\n");
            return 1;
        }
    }

    if (!valid_token_id(it_voice->second, "Voices")) {
        std::fprintf(stderr, "ERR_VOICE_TOKEN\n");
        return 1;
    }
    bool synth_pcm = (mode == "synth_pcm");
    if (synth_pcm) {
        if (it_output->second != "memory") {
            std::fprintf(stderr, "ERR_OUTPUT_TOKEN\n");
            return 1;
        }
    } else if (!valid_token_id(it_output->second, "AudioOutput")) {
        std::fprintf(stderr, "ERR_OUTPUT_TOKEN\n");
        return 1;
    }

    std::wstring voice_w, output_w, text_w;
    if (!to_wide_strict(it_voice->second, voice_w) ||
        !valid_speech_text(it_text->second, text_w) ||
        (!synth_pcm && !to_wide_strict(it_output->second, output_w))) {
        std::fprintf(stderr, "ERR_UTF8\n");
        return 1;
    }

    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) {
        fail_hr("ERR_COINIT", hr);
        return 1;
    }

    int exit_code = 1;
    ISpVoice * speaker = nullptr;
    ISpObjectToken * voice_token = nullptr;
    ISpObjectToken * output_token = nullptr;
    ISpStream * mem_sp_stream = nullptr;
    IStream * raw_stream = nullptr;

    do {
        hr = CoCreateInstance(
            CLSID_SpVoice, nullptr, CLSCTX_ALL, IID_ISpVoice, reinterpret_cast<void **>(&speaker)
        );
        if (FAILED(hr) || !speaker) {
            fail_hr("ERR_SPVOICE", hr);
            break;
        }

        hr = CoCreateInstance(
            CLSID_SpObjectToken,
            nullptr,
            CLSCTX_ALL,
            IID_ISpObjectToken,
            reinterpret_cast<void **>(&voice_token)
        );
        if (FAILED(hr) || !voice_token) {
            fail_hr("ERR_TOKEN_VOICE", hr);
            break;
        }
        hr = voice_token->SetId(nullptr, voice_w.c_str(), FALSE);
        if (FAILED(hr)) {
            fail_hr("ERR_SETID_VOICE", hr);
            break;
        }
        hr = speaker->SetVoice(voice_token);
        if (FAILED(hr)) {
            fail_hr("ERR_SETVOICE", hr);
            break;
        }

        if (synth_pcm) {
            hr = CreateStreamOnHGlobal(nullptr, TRUE, &raw_stream);
            if (FAILED(hr) || !raw_stream) {
                fail_hr("ERR_HGLOBAL_STREAM", hr);
                break;
            }
            hr = CoCreateInstance(
                CLSID_SpStream,
                nullptr,
                CLSCTX_ALL,
                IID_ISpStream,
                reinterpret_cast<void **>(&mem_sp_stream)
            );
            if (FAILED(hr) || !mem_sp_stream) {
                fail_hr("ERR_SPSTREAM", hr);
                break;
            }
            WAVEFORMATEX wfx = {};
            wfx.wFormatTag = WAVE_FORMAT_PCM;
            wfx.nChannels = 1;
            wfx.nSamplesPerSec = 16000;
            wfx.wBitsPerSample = 16;
            wfx.nBlockAlign = 2;
            wfx.nAvgBytesPerSec = 32000;
            hr = mem_sp_stream->SetBaseStream(raw_stream, kSpdfidWaveFormatEx, &wfx);
            if (FAILED(hr)) {
                fail_hr("ERR_SETBASESTREAM", hr);
                break;
            }
            hr = speaker->SetOutput(mem_sp_stream, FALSE);
            if (FAILED(hr)) {
                fail_hr("ERR_SETOUTPUT_MEM", hr);
                break;
            }
        } else {
            hr = CoCreateInstance(
                CLSID_SpObjectToken,
                nullptr,
                CLSCTX_ALL,
                IID_ISpObjectToken,
                reinterpret_cast<void **>(&output_token)
            );
            if (FAILED(hr) || !output_token) {
                fail_hr("ERR_TOKEN_OUTPUT", hr);
                break;
            }
            hr = output_token->SetId(nullptr, output_w.c_str(), FALSE);
            if (FAILED(hr)) {
                fail_hr("ERR_SETID_OUTPUT", hr);
                break;
            }
            hr = speaker->SetOutput(output_token, FALSE);
            if (FAILED(hr)) {
                fail_hr("ERR_SETOUTPUT_DEV", hr);
                break;
            }
        }

        std::atomic<bool> stopped{false};
        HANDLE h_stdin = GetStdHandle(STD_INPUT_HANDLE);
        std::thread watcher([&]() {
            char junk = 0;
            DWORD n = 0;
            while (!stopped.load()) {
                if (!ReadFile(h_stdin, &junk, 1, &n, nullptr) || n == 0) {
                    stopped.store(true);
                    break;
                }
            }
        });
        watcher.detach();

        if (stopped.load()) {
            exit_code = 0;
            break;
        }
        hr = speaker->Speak(text_w.c_str(), SPF_ASYNC | SPF_IS_NOT_XML, nullptr);
        if (FAILED(hr)) {
            fail_hr("ERR_SPEAK", hr);
            break;
        }
        ULONGLONG deadline = GetTickCount64() + 28000ULL;
        bool finished = false;
        while (!stopped.load() && GetTickCount64() < deadline) {
            hr = speaker->WaitUntilDone(50);
            if (hr == S_OK) {
                finished = true;
                break;
            }
        }
        if (!finished) {
            speaker->Speak(L"", SPF_ASYNC | SPF_PURGEBEFORESPEAK | SPF_IS_NOT_XML, nullptr);
            speaker->WaitUntilDone(500);
            if (stopped.load()) {
                exit_code = 0;
            } else {
                std::fprintf(stderr, "ERR_TIMEOUT\n");
                exit_code = 1;
            }
            break;
        }

        if (synth_pcm) {
            speaker->SetOutput(nullptr, FALSE);
            HGLOBAL h_mem = nullptr;
            hr = GetHGlobalFromStream(raw_stream, &h_mem);
            if (FAILED(hr) || !h_mem) {
                fail_hr("ERR_GETHGLOBAL", hr);
                break;
            }
            STATSTG stat = {};
            hr = raw_stream->Stat(&stat, STATFLAG_NONAME);
            if (FAILED(hr)) {
                fail_hr("ERR_STREAM_STAT", hr);
                break;
            }
            uint64_t pcm_size = stat.cbSize.QuadPart;
            if (pcm_size == 0 || (pcm_size & 1ULL) != 0 || pcm_size > kMaxPcmBytes) {
                std::fprintf(stderr, "ERR_PCM_BOUNDS\n");
                break;
            }
            void * locked = GlobalLock(h_mem);
            if (!locked) {
                std::fprintf(stderr, "ERR_GLOBALLOCK\n");
                break;
            }
            bool wrote = write_all_stdout(locked, static_cast<size_t>(pcm_size));
            GlobalUnlock(h_mem);
            if (!wrote) {
                std::fprintf(stderr, "ERR_STDOUT\n");
                break;
            }
        }
        exit_code = 0;
    } while (false);

    if (mem_sp_stream) mem_sp_stream->Release();
    if (raw_stream) raw_stream->Release();
    if (output_token) output_token->Release();
    if (voice_token) voice_token->Release();
    if (speaker) speaker->Release();
    CoUninitialize();
    return exit_code;
}
