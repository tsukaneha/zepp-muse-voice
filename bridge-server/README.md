# zepp-muse-voice Bridge Server

FastAPI bridge service receiving voice recordings from the Zepp OS watch companion, decoding audio with `ffmpeg`, transcribing via `faster-whisper` (configured safely for CUDA GPUs including low-VRAM / non-Tensor-Core cards with `int8_float32`, or CPU), and invoking `musegadget`.

## 1. Native Linux / WSL2 Setup (venv)

Prerequisites: Python 3.10+, `ffmpeg`, and an NVIDIA driver supporting CUDA 12.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt -r requirements-stt.txt -r requirements-dev.txt

# If CUDA 12 / cuDNN 9 shared libraries are not installed system-wide:
pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
export LD_LIBRARY_PATH="$(python3 -c 'import nvidia.cublas.lib, nvidia.cudnn.lib; print(nvidia.cublas.lib.__path__[0] + ":" + nvidia.cudnn.lib.__path__[0])'):${LD_LIBRARY_PATH:-}"

cp .env.example .env
# Edit .env and set a strong BRIDGE_AUTH_TOKEN
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 2. Docker Compose + NVIDIA Container Toolkit

Prerequisites: Docker Engine, Docker Compose v2, and `nvidia-container-toolkit`.

```bash
cp .env.example .env
# Edit .env (set BRIDGE_AUTH_TOKEN and verify MUSE_BACKEND / socket mounts)
docker compose up --build -d
docker compose ps
```

## 3. Running Unit Tests

```bash
pytest -v
```

## 4. Real GPU Smoke Test

Verify `faster-whisper` CUDA initialization, kernel execution, and absence of NaN/corrupted outputs (`int8_float32` and `int8`). Tested on NVIDIA GeForce GTX 1660 SUPER (6GB VRAM):

```bash
python3 scripts/verify_stt_gpu.py --model large-v3-turbo --compute-types int8_float32,int8 --device cuda --language ja
```

Optionally pass `--wav /path/to/sample.wav` to test against a real speech recording instead of the synthesized 2-second test tone.

## 音声応答再生（TTS / Phase 5）

限られた VRAM を `faster-whisper` 用に温存するため、TTS は軽量 CPU 実装を環境変数で切替可能です（既定：`TTS_ENABLED=false`）。

- `TTS_BACKEND=voicevox`（`TTS_VOICEVOX_URL` / `TTS_VOICEVOX_SPEAKER`）
- `TTS_BACKEND=piper`（`TTS_PIPER_BIN` / `TTS_PIPER_MODEL`）
- `TTS_BACKEND=edge_tts`（任意：`pip install edge-tts`、`TTS_EDGE_VOICE`）
- `TTS_BACKEND=mock`（オフライン自動テスト用）

TTS エラー・タイムアウト・サイズ超過（既定 256KB / 200文字）時もテキスト応答は正常返却されます。
