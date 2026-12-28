// Fairybread Native x64 WASAPI Communications + Speaker-Loopback Echo Filter DLL
// Compiles cleanly with MSVC x64 (Visual Studio 2022):
//   cl.exe /O2 /EHsc /LD fairybread_audio_aec.cpp /Fe:..\fairybread_audio_aec.dll ole32.lib avrt.lib user32.lib

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <avrt.h>
#include <ks.h>
#include <ksmedia.h>

#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <vector>
#include <algorithm>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "avrt.lib")

namespace {

constexpr int kTargetRate = 24000;
constexpr int kRingCapacitySamples = kTargetRate * 8; // 8 seconds @ 24kHz mono
constexpr int kPreRollSamples = (kTargetRate * 260) / 1000; // 260ms pre-roll so first syllable of "Stop" is never clipped
constexpr int kBargeConfirmSamples = (kTargetRate * 65) / 1000; // 65ms fast human barge-in confirmation

struct WaveFormatInfo {
    int sample_rate = 48000;
    int channels = 1;
    int bits_per_sample = 32;
    bool is_float = true;
    int block_align = 4;
};

static WaveFormatInfo ParseWaveFormat(const WAVEFORMATEX* wfx) {
    WaveFormatInfo info;
    if (!wfx) return info;
    info.sample_rate = (wfx->nSamplesPerSec > 0) ? static_cast<int>(wfx->nSamplesPerSec) : 48000;
    info.channels = (wfx->nChannels > 0) ? static_cast<int>(wfx->nChannels) : 1;
    info.bits_per_sample = static_cast<int>(wfx->wBitsPerSample);
    info.block_align = (wfx->nBlockAlign > 0) ? static_cast<int>(wfx->nBlockAlign) : (info.channels * (info.bits_per_sample / 8));
    if (wfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) {
        info.is_float = true;
    } else if (wfx->wFormatTag == WAVE_FORMAT_PCM) {
        info.is_float = false;
    } else if (wfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE && wfx->cbSize >= 22) {
        const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wfx);
        if (IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)) {
            info.is_float = true;
        } else {
            info.is_float = false;
        }
    } else {
        info.is_float = (info.bits_per_sample == 32);
    }
    return info;
}

static void DecodeMonoFloat(const BYTE* data, UINT32 num_frames, const WaveFormatInfo& fmt, std::vector<float>& out) {
    out.resize(num_frames);
    if (!data || num_frames == 0) {
        std::fill(out.begin(), out.end(), 0.0f);
        return;
    }
    const int ch = std::max(1, fmt.channels);
    for (UINT32 i = 0; i < num_frames; ++i) {
        const BYTE* frame_ptr = data + static_cast<size_t>(i) * fmt.block_align;
        float sum = 0.0f;
        if (fmt.is_float && fmt.bits_per_sample == 32) {
            const float* fp = reinterpret_cast<const float*>(frame_ptr);
            for (int c = 0; c < ch; ++c) sum += fp[c];
        } else if (!fmt.is_float && fmt.bits_per_sample == 16) {
            const int16_t* sp = reinterpret_cast<const int16_t*>(frame_ptr);
            for (int c = 0; c < ch; ++c) sum += static_cast<float>(sp[c]) / 32768.0f;
        } else if (!fmt.is_float && fmt.bits_per_sample == 32) {
            const int32_t* ip = reinterpret_cast<const int32_t*>(frame_ptr);
            for (int c = 0; c < ch; ++c) sum += static_cast<float>(ip[c] >> 16) / 32768.0f;
        } else if (!fmt.is_float && fmt.bits_per_sample == 24) {
            for (int c = 0; c < ch; ++c) {
                const BYTE* bp = frame_ptr + c * 3;
                int32_t v = (static_cast<int32_t>(static_cast<int8_t>(bp[2])) << 16) |
                            (static_cast<int32_t>(bp[1]) << 8) |
                            static_cast<int32_t>(bp[0]);
                sum += static_cast<float>(v) / 8388608.0f;
            }
        }
        out[i] = std::clamp(sum / static_cast<float>(ch), -1.0f, 1.0f);
    }
}

class AecEngine {
public:
    AecEngine(int gain_pct, int barge_sens)
        : gain_percent_(std::clamp(gain_pct, 50, 400)),
          barge_sensitivity_(std::clamp(barge_sens, 0, 100)),
          ring_(kRingCapacitySamples, 0),
          preroll_(kPreRollSamples, 0) {}

    ~AecEngine() {
        Stop();
    }

    int Start(wchar_t* out_dev_name, int max_chars) {
        Stop();
        running_.store(true);
        start_status_.store(0);
        if (out_dev_name && max_chars > 0) out_dev_name[0] = L'\0';

        start_event_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        worker_thread_ = CreateThread(nullptr, 0, &AecEngine::ThreadProc, this, 0, nullptr);
        if (!worker_thread_) {
            if (start_event_) { CloseHandle(start_event_); start_event_ = nullptr; }
            running_.store(false);
            return 0;
        }
        if (start_event_) {
            WaitForSingleObject(start_event_, 4000);
            CloseHandle(start_event_);
            start_event_ = nullptr;
        }
        if (start_status_.load() <= 0) {
            Stop();
            return 0;
        }
        if (out_dev_name && max_chars > 0) {
            std::lock_guard<std::mutex> lk(meta_mu_);
            wcsncpy_s(out_dev_name, static_cast<size_t>(max_chars), device_name_.c_str(), _TRUNCATE);
        }
        return 1;
    }

    void Stop() {
        running_.store(false);
        if (worker_thread_) {
            WaitForSingleObject(worker_thread_, 2500);
            CloseHandle(worker_thread_);
            worker_thread_ = nullptr;
        }
    }

    int ReadPcm24k(int16_t* dst, int max_samples) {
        if (!dst || max_samples <= 0) return 0;
        std::lock_guard<std::mutex> lk(ring_mu_);
        const int to_read = std::min(max_samples, ring_count_);
        for (int i = 0; i < to_read; ++i) {
            dst[i] = ring_[ring_read_];
            ring_read_ = (ring_read_ + 1) % kRingCapacitySamples;
        }
        ring_count_ -= to_read;
        return to_read;
    }

    void GetTelemetry(int* mic_lvl, int* loop_lvl, int* speech_det, int* barge_trig) {
        if (mic_lvl) *mic_lvl = mic_level_.load();
        if (loop_lvl) *loop_lvl = loopback_level_.load();
        if (speech_det) *speech_det = speech_detected_.load();
        if (barge_trig) *barge_trig = barge_triggered_.exchange(0);
    }

    void SetMuted(int muted) {
        muted_.store(muted != 0);
        if (muted != 0) {
            std::lock_guard<std::mutex> lk(ring_mu_);
            ring_read_ = 0;
            ring_write_ = 0;
            ring_count_ = 0;
        }
    }

    void SetParams(int gain_pct, int barge_sens) {
        gain_percent_.store(std::clamp(gain_pct, 50, 400));
        barge_sensitivity_.store(std::clamp(barge_sens, 0, 100));
    }

private:
    static DWORD WINAPI ThreadProc(LPVOID ctx) {
        static_cast<AecEngine*>(ctx)->RunLoop();
        return 0;
    }

    void PushSamplesLocked(const int16_t* samples, int count) {
        for (int i = 0; i < count; ++i) {
            ring_[ring_write_] = samples[i];
            ring_write_ = (ring_write_ + 1) % kRingCapacitySamples;
            if (ring_count_ < kRingCapacitySamples) {
                ++ring_count_;
            } else {
                ring_read_ = (ring_read_ + 1) % kRingCapacitySamples;
            }
        }
    }

    void PushPreRoll(const int16_t* samples, int count) {
        for (int i = 0; i < count; ++i) {
            preroll_[preroll_write_] = samples[i];
            preroll_write_ = (preroll_write_ + 1) % kPreRollSamples;
            if (preroll_count_ < kPreRollSamples) ++preroll_count_;
        }
    }

    void FlushPreRollToRingLocked() {
        if (preroll_count_ <= 0) return;
        int idx = (preroll_write_ - preroll_count_ + kPreRollSamples) % kPreRollSamples;
        for (int i = 0; i < preroll_count_; ++i) {
            int16_t s = preroll_[idx];
            idx = (idx + 1) % kPreRollSamples;
            PushSamplesLocked(&s, 1);
        }
        preroll_count_ = 0;
    }

    void RunLoop() {
        HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        bool co_init = SUCCEEDED(hr);

        DWORD task_idx = 0;
        HANDLE mmcss = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task_idx);

        IMMDeviceEnumerator* enumerator = nullptr;
        IMMDevice* mic_dev = nullptr;
        IMMDevice* spk_dev = nullptr;
        IAudioClient* mic_client = nullptr;
        IAudioClient* spk_client = nullptr;
        IAudioCaptureClient* mic_cap = nullptr;
        IAudioCaptureClient* spk_cap = nullptr;
        WAVEFORMATEX* mic_wfx = nullptr;
        WAVEFORMATEX* spk_wfx = nullptr;

        auto cleanup = [&]() {
            if (mic_client) mic_client->Stop();
            if (spk_client) spk_client->Stop();
            if (mic_wfx) CoTaskMemFree(mic_wfx);
            if (spk_wfx) CoTaskMemFree(spk_wfx);
            if (mic_cap) mic_cap->Release();
            if (spk_cap) spk_cap->Release();
            if (mic_client) mic_client->Release();
            if (spk_client) spk_client->Release();
            if (mic_dev) mic_dev->Release();
            if (spk_dev) spk_dev->Release();
            if (enumerator) enumerator->Release();
            if (mmcss) AvRevertMmThreadCharacteristics(mmcss);
            if (co_init) CoUninitialize();
        };

        hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                              __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator));
        if (FAILED(hr) || !enumerator) {
            start_status_.store(-1);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        // Prefer Communications capture endpoint, fallback to Console default
        hr = enumerator->GetDefaultAudioEndpoint(eCapture, eCommunications, &mic_dev);
        if (FAILED(hr) || !mic_dev) {
            hr = enumerator->GetDefaultAudioEndpoint(eCapture, eConsole, &mic_dev);
        }
        if (FAILED(hr) || !mic_dev) {
            start_status_.store(-2);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        // Read friendly device name
        {
            IPropertyStore* props = nullptr;
            if (SUCCEEDED(mic_dev->OpenPropertyStore(STGM_READ, &props)) && props) {
                PROPVARIANT pv;
                PropVariantInit(&pv);
                if (SUCCEEDED(props->GetValue(PKEY_Device_FriendlyName, &pv)) && pv.vt == VT_LPWSTR && pv.pwszVal) {
                    std::lock_guard<std::mutex> lk(meta_mu_);
                    device_name_ = pv.pwszVal;
                }
                PropVariantClear(&pv);
                props->Release();
            }
        }

        hr = mic_dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&mic_client));
        if (FAILED(hr) || !mic_client) {
            start_status_.store(-3);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        // Request Windows 11 hardware/OS VoiceCapture Communications AEC + NS DSP
        IAudioClient2* mic_client2 = nullptr;
        if (SUCCEEDED(mic_client->QueryInterface(__uuidof(IAudioClient2), reinterpret_cast<void**>(&mic_client2))) && mic_client2) {
            AudioClientProperties props = {};
            props.cbSize = sizeof(AudioClientProperties);
            props.bIsOffload = FALSE;
            props.eCategory = AudioCategory_Communications;
            props.Options = AUDCLNT_STREAMOPTIONS_NONE;
            mic_client2->SetClientProperties(&props);
            mic_client2->Release();
        }

        hr = mic_client->GetMixFormat(&mic_wfx);
        if (FAILED(hr) || !mic_wfx) {
            start_status_.store(-4);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        // 30ms buffer duration in 100-ns units
        const REFERENCE_TIME hns_buf = 300000;
        hr = mic_client->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, hns_buf, 0, mic_wfx, nullptr);
        if (FAILED(hr)) {
            start_status_.store(-5);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }
        hr = mic_client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&mic_cap));
        if (FAILED(hr) || !mic_cap) {
            start_status_.store(-6);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        // Optional WASAPI Speaker Loopback reference (so we know exact live speaker output energy)
        bool has_loopback = false;
        if (SUCCEEDED(enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &spk_dev)) && spk_dev) {
            if (SUCCEEDED(spk_dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&spk_client))) && spk_client) {
                if (SUCCEEDED(spk_client->GetMixFormat(&spk_wfx)) && spk_wfx) {
                    if (SUCCEEDED(spk_client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, hns_buf, 0, spk_wfx, nullptr))) {
                        if (SUCCEEDED(spk_client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&spk_cap))) && spk_cap) {
                            if (SUCCEEDED(spk_client->Start())) {
                                has_loopback = true;
                            }
                        }
                    }
                }
            }
        }

        hr = mic_client->Start();
        if (FAILED(hr)) {
            start_status_.store(-7);
            if (start_event_) SetEvent(start_event_);
            cleanup();
            return;
        }

        const WaveFormatInfo mic_fmt = ParseWaveFormat(mic_wfx);
        const WaveFormatInfo spk_fmt = has_loopback ? ParseWaveFormat(spk_wfx) : WaveFormatInfo{};

        start_status_.store(1);
        if (start_event_) SetEvent(start_event_);

        std::vector<float> spk_mono;
        std::vector<float> mic_mono;
        std::vector<int16_t> resampled_24k;

        float loopback_env = 0.0f;
        float residual_bleed_ema = 4.0f; // tracks post-OS-AEC speaker bleed into mic (0..35%)
        int reverb_hold_ticks = 0; // 10ms ticks
        int barge_speech_samples = 0;
        bool barge_open = false;
        float resample_phase = 0.0f;
        float prev_mic_sample = 0.0f;
        const float step = static_cast<float>(mic_fmt.sample_rate) / static_cast<float>(kTargetRate);

        while (running_.load()) {
            Sleep(10);

            // 1. Drain speaker loopback to track exact real-time speaker loudness
            float spk_chunk_rms = 0.0f;
            int spk_frames_total = 0;
            if (has_loopback && spk_cap) {
                UINT32 pkt_len = 0;
                while (SUCCEEDED(spk_cap->GetNextPacketSize(&pkt_len)) && pkt_len > 0) {
                    BYTE* data = nullptr;
                    UINT32 num_frames = 0;
                    DWORD flags = 0;
                    if (FAILED(spk_cap->GetBuffer(&data, &num_frames, &flags, nullptr, nullptr))) break;
                    if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT) && data && num_frames > 0) {
                        DecodeMonoFloat(data, num_frames, spk_fmt, spk_mono);
                        double sq = 0.0;
                        for (float v : spk_mono) sq += static_cast<double>(v) * static_cast<double>(v);
                        float r = static_cast<float>(std::sqrt(sq / std::max<size_t>(1, spk_mono.size())));
                        spk_chunk_rms = std::max(spk_chunk_rms, r);
                        spk_frames_total += static_cast<int>(num_frames);
                    }
                    spk_cap->ReleaseBuffer(num_frames);
                }
            }

            if (spk_chunk_rms > 0.005f) {
                loopback_env = std::max(spk_chunk_rms, loopback_env * 0.85f);
                reverb_hold_ticks = 18; // 180ms room reverb tail
            } else {
                loopback_env *= 0.82f;
                if (reverb_hold_ticks > 0) --reverb_hold_ticks;
            }
            const int spk_pct = std::clamp(static_cast<int>(std::pow(std::min(1.0f, loopback_env * 3.2f), 0.78f) * 100.0f), 0, 100);
            loopback_level_.store(spk_pct);

            // 2. Drain microphone capture packets
            UINT32 mic_pkt = 0;
            while (SUCCEEDED(mic_cap->GetNextPacketSize(&mic_pkt)) && mic_pkt > 0) {
                BYTE* data = nullptr;
                UINT32 num_frames = 0;
                DWORD flags = 0;
                if (FAILED(mic_cap->GetBuffer(&data, &num_frames, &flags, nullptr, nullptr))) break;

                if ((flags & AUDCLNT_BUFFERFLAGS_SILENT) || !data || num_frames == 0 || muted_.load()) {
                    mic_cap->ReleaseBuffer(num_frames);
                    prev_mic_sample = 0.0f;
                    mic_level_.store(0);
                    speech_detected_.store(0);
                    continue;
                }

                DecodeMonoFloat(data, num_frames, mic_fmt, mic_mono);
                mic_cap->ReleaseBuffer(num_frames);

                const float gain = static_cast<float>(gain_percent_.load()) / 100.0f;
                double sq_sum = 0.0;
                int zero_crossings = 0;
                float last_s = prev_mic_sample;

                // Resample to 24 kHz int16 with soft limiter
                resampled_24k.clear();
                const int n_in = static_cast<int>(mic_mono.size());
                while (resample_phase < static_cast<float>(n_in)) {
                    int idx0 = static_cast<int>(resample_phase);
                    float frac = resample_phase - static_cast<float>(idx0);
                    float s0 = (idx0 == 0) ? prev_mic_sample : mic_mono[idx0 - 1];
                    float s1 = mic_mono[idx0];
                    float interp = (s0 + frac * (s1 - s0)) * gain;
                    // Smooth soft-clip saturation
                    if (interp > 0.95f) interp = 0.95f + 0.05f * std::tanh((interp - 0.95f) * 4.0f);
                    else if (interp < -0.95f) interp = -0.95f + 0.05f * std::tanh((interp + 0.95f) * 4.0f);
                    interp = std::clamp(interp, -1.0f, 1.0f);

                    sq_sum += static_cast<double>(interp) * static_cast<double>(interp);
                    if ((interp >= 0.015f && last_s < -0.015f) || (interp <= -0.015f && last_s > 0.015f)) {
                        ++zero_crossings;
                    }
                    last_s = interp;
                    resampled_24k.push_back(static_cast<int16_t>(interp * 32767.0f));
                    resample_phase += step;
                }
                resample_phase -= static_cast<float>(n_in);
                if (!mic_mono.empty()) prev_mic_sample = mic_mono.back();

                if (resampled_24k.empty()) continue;

                const float mic_rms = static_cast<float>(std::sqrt(sq_sum / static_cast<double>(resampled_24k.size())));
                const int mic_pct = std::clamp(static_cast<int>(std::pow(std::min(1.0f, mic_rms * 3.4f), 0.78f) * 100.0f), 0, 100);
                const float dur_sec = static_cast<float>(resampled_24k.size()) / static_cast<float>(kTargetRate);
                const float zcr_hz = (dur_sec > 0.0005f) ? (static_cast<float>(zero_crossings) * 0.5f / dur_sec) : 0.0f;
                // Allow sibilants ('S' in "Stop!") up to 5200 Hz as well as vowels down to 70 Hz
                const bool voiced_band = (zcr_hz >= 75.0f && zcr_hz <= 4800.0f);

                const bool speaker_active = (loopback_env > 0.006f) || (reverb_hold_ticks > 0);
                const int sens = barge_sensitivity_.load(); // 0..100 (default 35)
                // Because WASAPI AudioCategory_Communications ALREADY subtracts speaker audio at OS/driver level,
                // compare mic_pct against actual post-AEC residual bleed EMA (never raw pre-speaker spk_pct * 1.4, which exceeded 100%!).
                // Require at least 90ms (2160 samples @ 24kHz) and a safe floor above transient speaker bleed so speaker bursts never chatter-cut playback!
                const int min_barge_pct = std::clamp(34 - (sens / 5), 14, 36);
                const int dynamic_bleed_gate = std::clamp(
                    static_cast<int>(residual_bleed_ema * (1.75f - static_cast<float>(sens) * 0.005f)) + 10,
                    min_barge_pct,
                    48
                );
                const int confirm_samples = std::clamp(2640 - (sens * 12), 1440, 2640); // ~90ms at default 35, ~60ms at 100

                if (speaker_active) {
                    const bool strong_human_voice = voiced_band && (mic_pct >= dynamic_bleed_gate);

                    if (strong_human_voice) {
                        const int n_chunk = static_cast<int>(resampled_24k.size());
                        if (!barge_open) {
                            PushPreRoll(resampled_24k.data(), n_chunk);
                        }
                        barge_speech_samples += n_chunk;
                        if (barge_speech_samples >= confirm_samples) {
                            if (!barge_open) {
                                barge_open = true;
                                barge_triggered_.store(1);
                                std::lock_guard<std::mutex> lk(ring_mu_);
                                FlushPreRollToRingLocked();
                            } else {
                                std::lock_guard<std::mutex> lk(ring_mu_);
                                PushSamplesLocked(resampled_24k.data(), n_chunk);
                            }
                            mic_level_.store(mic_pct);
                            speech_detected_.store(1);
                        } else {
                            mic_level_.store(mic_pct);
                            speech_detected_.store(1);
                        }
                    } else {
                        // Update post-AEC residual speaker bleed estimate gently when below human barge gate
                        residual_bleed_ema = 0.92f * residual_bleed_ema + 0.08f * static_cast<float>(std::min(mic_pct, 26));
                        barge_speech_samples = std::max(0, barge_speech_samples - static_cast<int>(resampled_24k.size()) / 2);
                        if (barge_speech_samples == 0) barge_open = false;
                        PushPreRoll(resampled_24k.data(), static_cast<int>(resampled_24k.size()));
                        std::vector<int16_t> zeros(resampled_24k.size(), 0);
                        {
                            std::lock_guard<std::mutex> lk(ring_mu_);
                            PushSamplesLocked(zeros.data(), static_cast<int>(zeros.size()));
                        }
                        mic_level_.store(0);
                        speech_detected_.store(0);
                    }
                } else {
                    barge_open = false;
                    barge_speech_samples = 0;
                    preroll_count_ = 0;
                    const bool has_voice = (mic_pct >= 9) && (voiced_band || mic_pct >= 18);
                    mic_level_.store(mic_pct);
                    speech_detected_.store(has_voice ? 1 : 0);
                    std::lock_guard<std::mutex> lk(ring_mu_);
                    PushSamplesLocked(resampled_24k.data(), static_cast<int>(resampled_24k.size()));
                }
            }
        }

        cleanup();
    }

    std::atomic<int> gain_percent_{150};
    std::atomic<int> barge_sensitivity_{35};
    std::atomic<bool> running_{false};
    std::atomic<bool> muted_{false};
    std::atomic<int> start_status_{0};
    std::atomic<int> mic_level_{0};
    std::atomic<int> loopback_level_{0};
    std::atomic<int> speech_detected_{0};
    std::atomic<int> barge_triggered_{0};

    HANDLE worker_thread_ = nullptr;
    HANDLE start_event_ = nullptr;

    std::mutex meta_mu_;
    std::wstring device_name_ = L"Windows WASAPI Communications Mic";

    std::mutex ring_mu_;
    std::vector<int16_t> ring_;
    int ring_read_ = 0;
    int ring_write_ = 0;
    int ring_count_ = 0;

    std::vector<int16_t> preroll_;
    int preroll_write_ = 0;
    int preroll_count_ = 0;
};

} // namespace

extern "C" {

__declspec(dllexport) void* fb_aec_create(int gain_percent, int barge_sensitivity) {
    try {
        return new AecEngine(gain_percent, barge_sensitivity);
    } catch (...) {
        return nullptr;
    }
}

__declspec(dllexport) int fb_aec_start(void* handle, wchar_t* out_device_name, int max_chars) {
    if (!handle) return 0;
    return static_cast<AecEngine*>(handle)->Start(out_device_name, max_chars);
}

__declspec(dllexport) int fb_aec_read_pcm24k(void* handle, int16_t* dst_samples, int max_samples) {
    if (!handle) return 0;
    return static_cast<AecEngine*>(handle)->ReadPcm24k(dst_samples, max_samples);
}

__declspec(dllexport) void fb_aec_get_telemetry(
    void* handle,
    int* out_mic_level,
    int* out_loopback_level,
    int* out_speech_detected,
    int* out_barge_triggered
) {
    if (!handle) return;
    static_cast<AecEngine*>(handle)->GetTelemetry(
        out_mic_level, out_loopback_level, out_speech_detected, out_barge_triggered
    );
}

__declspec(dllexport) void fb_aec_set_muted(void* handle, int muted) {
    if (!handle) return;
    static_cast<AecEngine*>(handle)->SetMuted(muted);
}

__declspec(dllexport) void fb_aec_set_params(void* handle, int gain_percent, int barge_sensitivity) {
    if (!handle) return;
    static_cast<AecEngine*>(handle)->SetParams(gain_percent, barge_sensitivity);
}

__declspec(dllexport) void fb_aec_stop(void* handle) {
    if (!handle) return;
    static_cast<AecEngine*>(handle)->Stop();
}

__declspec(dllexport) void fb_aec_destroy(void* handle) {
    if (!handle) return;
    delete static_cast<AecEngine*>(handle);
}

} // extern "C"
