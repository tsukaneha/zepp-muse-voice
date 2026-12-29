export const APP_STATES = {
  IDLE: "IDLE",
  RECORDING: "RECORDING",
  CHECKING_FILE: "CHECKING_FILE",
  TRANSFERRING: "TRANSFERRING",
  WAITING_MUSE: "WAITING_MUSE",
  RESULT: "RESULT",
  PLAYING_AUDIO: "PLAYING_AUDIO",
  ERROR: "ERROR",
  COOLDOWN: "COOLDOWN",
};

// Path quirk on Zepp OS API_LEVEL 3.7:
// - @zos/media setFormat()/setSource() and @zos/ble/TransferFile require "data://" URI.
// - @zos/fs statSync()/rmSync() require relative path WITHOUT "data://".
export const RECORDER_TARGET_URI = "data://voice_cmd.opus";
export const RECORDER_FS_PATH = "voice_cmd.opus";
export const REPLY_AUDIO_URI = "data://reply.mp3";
export const REPLY_AUDIO_FS_PATH = "reply.mp3";
export const START_CHIME_ASSET_PATH = "start_beep.mp3";
export const START_CHIME_HANDOFF_MS = 150;
export const START_CHIME_TIMEOUT_MS = 1200;
export const AUTO_START_DELAY_MS = 120;

// Amazfit Balance BALANCE_RECORDER_0BYTE_LOCK guard constants
export const RECORDER_COOLDOWN_MS = 2500;
export const AUDIO_SWITCH_COOLDOWN_MS = 1500;
export const MAX_RECORDING_MS = 30000;
export const REQUEST_TIMEOUT_MS = 180000;
export const START_REQUEST_TIMEOUT_MS = 60000;
export const POLL_REQUEST_TIMEOUT_MS = 15000;
export const POLL_INTERVAL_FAST_MS = 700;
export const POLL_INTERVAL_SLOW_MS = 1500;
export const POLL_SLOW_THRESHOLD_MS = 10000;
export const POLL_INTERVAL_MS = 700;
export const MAX_POLL_DURATION_MS = 330000;
export const KEEP_AWAKE_MS = 300000;

export const SETTINGS_KEYS = {
  BRIDGE_BASE_URL: "bridgeBaseUrl",
  BRIDGE_AUTH_TOKEN: "bridgeAuthToken",
  TTS_ENABLED: "ttsEnabled",
  APP_LANGUAGE: "appLanguage",
};

export const ERROR_CODES = {
  ZERO_BYTE_LOCK: "ZERO_BYTE_LOCK",
  MISSING_CONFIG: "MISSING_CONFIG",
  TRANSFER_FAILED: "TRANSFER_FAILED",
  NETWORK_UNREACHABLE: "NETWORK_UNREACHABLE",
  TIMEOUT: "TIMEOUT",
  AUTH_FAILED: "AUTH_FAILED",
  INVALID_AUDIO: "INVALID_AUDIO",
  STT_ERROR: "STT_ERROR",
  MUSE_ERROR: "MUSE_ERROR",
  SERVER_ERROR: "SERVER_ERROR",
  RECORDER_ERROR: "RECORDER_ERROR",
};

export const ERROR_MESSAGES_JA = {
  [ERROR_CODES.ZERO_BYTE_LOCK]:
    "0バイト録音を検知したため送信を中止しました。数秒待っても改善しない場合はウォッチを再起動してください。",
  [ERROR_CODES.MISSING_CONFIG]:
    "Zeppアプリの設定画面でブリッジサーバーURLとトークンを設定してください。",
  [ERROR_CODES.TRANSFER_FAILED]:
    "スマホへの音声ファイル転送に失敗しました。Bluetooth接続を確認してください。",
  [ERROR_CODES.NETWORK_UNREACHABLE]:
    "ブリッジサーバーへ接続できません。Tailscale/LAN接続とURLを確認してください。",
  [ERROR_CODES.TIMEOUT]:
    "応答がタイムアウトしました。サーバーの負荷・稼働状態を確認してください。",
  [ERROR_CODES.AUTH_FAILED]:
    "認証に失敗しました。設定画面のBearer Tokenを確認してください。",
  [ERROR_CODES.INVALID_AUDIO]:
    "音声データが不正です。もう一度録音してください。",
  [ERROR_CODES.STT_ERROR]:
    "音声文字起こしでエラーが発生しました。",
  [ERROR_CODES.MUSE_ERROR]:
    "Museへの問い合わせでエラーが発生しました。",
  [ERROR_CODES.SERVER_ERROR]:
    "ブリッジサーバーでエラーが発生しました。",
  [ERROR_CODES.RECORDER_ERROR]:
    "録音を開始・停止できませんでした。少し待ってから再試行してください。",
};

export const ERROR_MESSAGES_EN = {
  [ERROR_CODES.ZERO_BYTE_LOCK]:
    "Stopped sending because a 0-byte recording was detected. Wait a few seconds or restart the watch if it persists.",
  [ERROR_CODES.MISSING_CONFIG]:
    "Please configure the bridge server URL and Bearer Token in the Zepp app settings.",
  [ERROR_CODES.TRANSFER_FAILED]:
    "Failed to transfer audio to the phone. Please check the Bluetooth connection.",
  [ERROR_CODES.NETWORK_UNREACHABLE]:
    "Cannot reach the bridge server. Check your Tailscale/LAN connection and URL.",
  [ERROR_CODES.TIMEOUT]:
    "The request timed out. Check bridge server load and status.",
  [ERROR_CODES.AUTH_FAILED]:
    "Authentication failed. Verify your Bearer Token in settings.",
  [ERROR_CODES.INVALID_AUDIO]:
    "Invalid audio data. Please record again.",
  [ERROR_CODES.STT_ERROR]:
    "Speech recognition failed on the bridge server.",
  [ERROR_CODES.MUSE_ERROR]:
    "Failed to query Muse on the bridge server.",
  [ERROR_CODES.SERVER_ERROR]:
    "Bridge server returned an error.",
  [ERROR_CODES.RECORDER_ERROR]:
    "Could not start or stop recording. Please wait a moment and try again.",
};

export function getErrorMessage(code, fallbackDetail, lang) {
  const table = lang === "en" ? ERROR_MESSAGES_EN : ERROR_MESSAGES_JA;
  const base = table[code] || table[ERROR_CODES.SERVER_ERROR];
  if (fallbackDetail && typeof fallbackDetail === "string") {
    return `${base}\n(${fallbackDetail.slice(0, 80)})`;
  }
  return base;
}
