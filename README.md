# zepp-muse-voice

Amazfit Balance（初代 / Zepp OS `API_LEVEL 3.7`）向けの Push-to-Talk 型 Meta Muse 音声クライアントと、Linux（ネイティブ / WSL2、CUDA 対応 GPU または CPU）上で動作する FastAPI 中継ブリッジサーバーのモノレポです。

> **English Overview**
> `zepp-muse-voice` is a Push-to-Talk voice client for **Amazfit Balance (1st Gen, Zepp OS API_LEVEL 3.7)** paired with a FastAPI bridge server running on Linux/WSL2 (**faster-whisper** on CUDA GPU or CPU + **meta/muse-gadget-sdk** + CPU **edge-tts**). Features auto-start chime recording, live Muse status streaming, text-first reply delivery with trailing TTS audio, and Japanese/English (JA/EN) localization.

---

## 主な機能

- **Zepp Flow 風のクイック起動**: アプリ起動時にチャイム音（`start_beep.mp3`）と短い振動を鳴らして自動で録音モードへ遷移。物理ボタン長押しへの割り当てで即座に話しかけられます。
- **Muse リアルタイムステータス表示**: 非同期ジョブ（`POST /api/v1/voice-command/async` + `GET /api/v1/jobs/{job_id}`）と `musegadget.sock` の `subscribe_chat` により、認識テキストと `考え中 / 調査中 / 応答作成中`（英語時は `Thinking / Researching / Responding`）をウォッチ上にリアルタイム表示。
- **高速応答 & テキスト先行表示**:
  - `faster-whisper`（`large-v3-turbo` / `int8_float32` / `beam_size=1`）を起動時プリロードして常駐化（初回 +5s 以上のロード待ちを解消）。
  - Muse 応答完了直後にテキストを先行表示し、後続ポーリングで 16kbps mono MP3 の音声回答を自動再生。
  - 適応ポーリング（開始 10 秒以内・TTS 待ちは `700ms`、それ以降は `1500ms`）。
- **日英多言語対応（i18n）**:
  - ウォッチ側はシステム言語（`@zos/settings` `getLanguage()`）に連動して自動切替。
  - スマホ設定画面の **言語 / Language**（`auto` / `ja` / `en`）で音声認識・TTS 音声（`ja-JP-NanamiNeural` / `en-US-AriaNeural`）・設定画面言語を切替可能。
- **Amazfit Balance 制約対策**:
  - `SYSTEM_KEYBOARD` / `inputType.VOICE`（API 4.0+）を使わず、`@zos/media` `create(id.RECORDER)`（OPUS）で録音。
  - 連続録音による 0 バイト化・マイクロック不具合（`BALANCE_RECORDER_0BYTE_LOCK`）対策としてクールダウン制御と `statSync` 0 バイト検知、再生↔録音排他制御を実装。

---

## システム構成

```text
Amazfit Balance (zepp-app/page/index.js)
  │  @zos/media RECORDER (opus_demo) / PLAYER (start_beep.mp3, reply.mp3)
  ▼  @zeppos/zml (0.0.43)
Zepp App Side Service (zepp-app/app-side/index.js)
  │  Single-object fetch({ url, method, headers, body }) over HTTPS (e.g. Tailscale)
  ▼
bridge-server (FastAPI, Linux / WSL2 + Docker GPU)
  ├── AudioDecoder (Zepp opus_demo -> Ogg-Opus -> ffmpeg 16kHz mono WAV)
  ├── STTManager (faster-whisper large-v3-turbo, int8_float32, CUDA resident)
  ├── MuseGadgetAdapter (/run/musegadget/musegadget.sock dual connection)
  └── TTSService (edge-tts 16kHz mono 16kbps MP3 / piper / voicevox / mock)
```

---

## ディレクトリ構成

```text
zepp-muse-voice/
├── zepp-app/               # Zepp OS Device App + Side Service + Settings App
├── bridge-server/          # Python FastAPI 中継サーバー（Docker / ネイティブ）
│   ├── app/                # API・音声変換・STT/Muse/TTS アダプタ・ジョブ管理
│   ├── scripts/            # verify_stt_gpu.py / benchmark_pipeline.py
│   └── tests/              # pytest 単体・結合テスト
├── docs/
│   └── setup.md            # 利用者向けセットアップ・接続・実機転送ガイド
└── tests/
    └── test_zepp_app_static.py  # Zepp App 静的整合テスト
```

---

## クイックスタート

### 1. `bridge-server`（Linux / WSL2 + Docker）

```bash
cd bridge-server
cp .env.example .env
# .env の BRIDGE_AUTH_TOKEN をランダムな強固な値に変更してください
docker compose up -d --build
curl -fsS http://127.0.0.1:8000/health
```

- 詳しいペアリング・Tailscale HTTPS 公開・TTS 切替手順は [docs/setup.md](./docs/setup.md) を参照してください。
- HTTP API スキーマはサーバー起動中の `http://127.0.0.1:8000/docs`（FastAPI Swagger UI）で確認できます。
- 一部 GPU（Tensor Core 非搭載の Turing / GTX 16 系など）では `float16` による出力崩壊が起きるため、デフォルトを `int8_float32` としています。RTX 系 GPU 等で `float16` を使用したい場合は `STT_ALLOW_UNSAFE_FLOAT16=true` と `STT_COMPUTE_TYPE=float16` を明示指定してください。
- CPU のみで運用する場合は `STT_DEVICE=cpu`・`STT_COMPUTE_TYPE=int8`・`STT_MODEL_SIZE=small`（または `base`）への切替を推奨します。

### 動作確認済み環境（Tested Environment）

| 項目 | 構成 |
| :--- | :--- |
| スマートウォッチ | Amazfit Balance（初代 / Zepp OS 4.0 / `API_LEVEL 3.7`） |
| サーバー OS | Linux（WSL2 `Ubuntu-24.04`）+ Docker / NVIDIA Container Toolkit |
| GPU | NVIDIA GeForce GTX 1660 SUPER（VRAM 6GB） |
| STT 設定 | `faster-whisper` / `large-v3-turbo` / `int8_float32` / `beam_size=1`（常駐時 VRAM 約 1.9 GiB） |
| TTS 設定 | `edge-tts`（16kHz mono 16kbps MP3） |

### 2. `zepp-app`（ビルド & 実機転送）

```bash
cd zepp-app
npm install
zeus build     # Windows PowerShell では npm.cmd / zeus.cmd を使用
zeus preview   # QR コードを Zepp アプリの開発者モードで読み取り転送
```

- `@zeppos/zml` は QuickJS (`qjsc`) 互換のため **`0.0.43`** に固定しています（`0.0.50` 以降は ES2022 class fields でビルドエラーになります）。
- 転送後、スマホの **Zepp アプリ → 開発者モード → zepp-muse-voice 設定** でブリッジサーバー URL と `BRIDGE_AUTH_TOKEN` を入力します。
- ウォッチの **設定 → 環境設定 → ショートカットボタン** で上ボタン長押し／下ボタンへ割り当てると、1 操作で起動チャイム＋自動録音が始まります。

---

## テスト & ベンチマーク

```bash
# bridge-server pytest（Python venv）
pytest -q bridge-server/tests

# zepp-app 静的整合テスト（標準ライブラリのみ）
python -m unittest tests/test_zepp_app_static.py -v

# コンテナ内パイプライン実測ベンチマーク（Decode / STT / TTS / Muse RTT）
docker exec -i bridge-server-bridge-server-1 python3 - < bridge-server/scripts/benchmark_pipeline.py
```

---

## ドキュメント

- [docs/setup.md](./docs/setup.md) — `musegadget` ペアリング・Docker 起動・HTTPS 公開・実機転送・TTS 切替ガイド
- [bridge-server/README.md](./bridge-server/README.md) — ブリッジサーバー単体リファレンス
- FastAPI Swagger UI — サーバー起動中に `http://127.0.0.1:8000/docs` で最新 API スキーマを確認可能

---

## ライセンス & 免責事項（License & Disclaimer）

- 本リポジトリは **[MIT License](./LICENSE)** の下で公開されています（Copyright (c) 2026 tsukaneha）。
- **非公式・商標免責**: 本プロジェクトは非公式の個人開発ツールであり、Zepp Health（Amazfit / Zepp OS）および Meta（Meta Muse）とは一切関係ありません。This is an unofficial personal project not affiliated with Zepp Health (Amazfit / Zepp OS) or Meta (Meta Muse).
- **任意 TTS バックエンドについて**: `edge-tts`（LGPL-3.0）は実行時に利用する任意バックエンドです。環境やポリシーに応じてローカル TTS（`piper` / `voicevox`）または無効化（`TTS_ENABLED=false`）へ切り替えて利用できます。
