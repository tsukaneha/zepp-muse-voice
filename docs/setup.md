# セットアップガイド（`zepp-muse-voice`）

利用者向けの導入・実機接続手順をまとめたガイドです。

> **Tested Environment（動作確認済みリファレンス環境）**
> - Watch: Amazfit Balance（初代 / Zepp OS 4.0 / `API_LEVEL 3.7`）
> - Host: Linux（WSL2 `Ubuntu-24.04`）+ Docker / NVIDIA Container Toolkit + NVIDIA GeForce GTX 1660 SUPER（VRAM 6GB）
> ※ 他の CUDA 対応 GPU や CPU のみ環境でも `.env` の `STT_DEVICE` / `STT_COMPUTE_TYPE` / `STT_MODEL_SIZE` を調整して利用できます。

---

## 1. Meta Muse Gadget SDK の導入 & ペアリング

`sudo musegadget pair` は **BLE（Bluetooth Low Energy）** を使用します。Bluetooth 対応 Linux ホスト、または USB Bluetooth ドングルをパススルー（WSL2 なら `usbipd-win` 等）した環境が必要です。

1. `https://gadgets.muse.ai` の **Settings > SDK tokens** でトークン（`mgst_...`）を発行します。
2. Linux 側で SDK を導入し、ペアリングと起動確認を行います：
   ```bash
   git clone https://github.com/facebookincubator/muse-gadget-sdk.git
   cd muse-gadget-sdk/linux
   ./install.sh --sdk-token <MGST_TOKEN>
   sudo musegadget pair
   ```
3. デーモン稼働とソケット生成を確認します：
   ```bash
   ls -la /run/musegadget/musegadget.sock
   musegadget doctor
   ```

---

## 2. `bridge-server` の設定 & 起動

### `.env` の作成
```bash
cd bridge-server
cp .env.example .env
```
最低限、以下を設定してください：
- `BRIDGE_AUTH_TOKEN`: ランダムな強固な値（例: `openssl rand -hex 24`）
- `STT_DEVICE`: `cuda`（GPU 利用時）または `cpu`
- `STT_COMPUTE_TYPE`: `int8_float32`（推奨・高互換）または `int8`（CPU 時）。RTX 系 GPU で `float16` を使う場合は `STT_ALLOW_UNSAFE_FLOAT16=true` を明示指定。
- `MUSE_BACKEND`: `musegadget`（未ペアリング時の先行疎通は `mock`）

### Docker Compose で起動（推奨）
```bash
docker compose up -d --build
curl -fsS http://127.0.0.1:8000/health
```
- 起動後は `http://127.0.0.1:8000/docs`（Swagger UI）で最新の HTTP API スキーマを確認できます。
- 既定では `127.0.0.1:8000` のみにバインドされます（リバースプロキシ前提）。LAN から直接接続したい場合のみ `.env` に `BRIDGE_BIND_IP=0.0.0.0` を指定してください。

### GPU スモークテスト（任意）
```bash
docker exec -i bridge-server-bridge-server-1 python3 scripts/verify_stt_gpu.py \
  --model large-v3-turbo --compute-types int8_float32,int8 --device cuda --language ja
```

### ネイティブ Linux / WSL2（venv）で起動する場合
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-stt.txt
# CUDA 12 / cuDNN 9 がシステム未導入の場合のみ:
# pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
set -a && source .env && set +a
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## 3. HTTPS 公開例（Tailscale Serve）

Zepp OS Side Service から安全に到達できるよう、HTTPS 終端を経由して公開します。Tailscale を利用する例：

```bash
tailscale serve --bg http://127.0.0.1:8000
```

表示された `https://<your-host>.ts.net` に対し、別端末（スマホ等）から疎通を確認します：

```bash
# ヘルスチェック（認証不要）
curl -fsS https://<your-host>.ts.net/health

# 認証なし -> HTTP 401 を確認
curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<your-host>.ts.net/api/v1/text-command \
  -H "Content-Type: application/json" -d '{"text":"test"}'
```

---

## 4. `zepp-app` のビルド・実機転送・初期設定

```bash
cd zepp-app
npm install
zeus build     # Windows PowerShell では npm.cmd / zeus.cmd を使用
zeus preview   # QR コードを Zepp アプリの開発者モードでスキャンして転送
```

1. **Zepp アプリ開発者モード**: プロフィール → 設定 → バージョンを連打して有効化（または開発者設定から起動）。
2. **接続設定**: スマホの **Zepp アプリ → 開発者モード → zepp-muse-voice 設定** で以下を入力：
   - ブリッジサーバー URL（例: `https://<your-host>.ts.net`）
   - 認証トークン（`.env` の `BRIDGE_AUTH_TOKEN` と同じ値）
   - 音声回答（TTS）ON/OFF
   - 言語 / Language（`auto` / `ja` / `en`）
3. **ショートカット起動（おすすめ）**: ウォッチの **設定 → 環境設定 → ショートカットボタン** で上ボタン長押し／下ボタンに `zepp-muse-voice` を割り当てると、起動チャイム＋自動録音で即座に使えます。

---

## 5. 音声回答（TTS）バックエンドの切替（任意）

`.env` で以下を設定して `bridge-server` を再起動します（既定: `TTS_ENABLED=false`）。

- **`edge_tts`**: `TTS_ENABLED=true`, `TTS_BACKEND=edge_tts`, `TTS_EDGE_VOICE=ja-JP-NanamiNeural`, `TTS_EDGE_VOICE_EN=en-US-AriaNeural`
- **`voicevox`**: `TTS_ENABLED=true`, `TTS_BACKEND=voicevox`, `TTS_VOICEVOX_URL=http://127.0.0.1:50021`, `TTS_VOICEVOX_SPEAKER=1`
- **`piper`**: `TTS_ENABLED=true`, `TTS_BACKEND=piper`, `TTS_PIPER_BIN=piper`, `TTS_PIPER_MODEL=/models/ja_JP-voice.onnx`

TTS 側でエラー・タイムアウト・サイズ超過が発生しても、テキスト応答はウォッチ画面へ正常に表示されます。
