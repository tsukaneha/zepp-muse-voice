// Minimal ES2019-compatible JA/EN localization helper for Zepp OS (QuickJS) & Settings App.

// Zepp OS @zos/settings getLanguage() numeric code for ja-JP.
export const ZEPP_LANG_JA = 11;

const MESSAGES = {
  ja: {
    phase_IDLE: "待機中",
    phase_RECORDING: "録音中",
    phase_CHECKING_FILE: "ファイル確認中",
    phase_TRANSFERRING: "スマホへ転送中",
    phase_WAITING_MUSE: "Muse 処理中",
    phase_RESULT: "応答受信",
    phase_PLAYING_AUDIO: "音声再生中",
    phase_ERROR: "エラー",
    phase_COOLDOWN: "冷却待機中",

    btn_start_rec: "録音開始",
    btn_stop_send: "停止して送信",
    btn_checking: "確認中…",
    btn_transferring: "転送中…",
    btn_cancel: "キャンセル",
    btn_processing: "処理中…",
    btn_stop_audio: "再生停止",
    btn_back: "戻る",
    btn_wait_sec: "待機 {sec}s",

    detail_tap_start: "タップして録音開始",
    detail_preparing: "録音準備中…",
    detail_checking_size: "サイズ検証中",
    detail_reading_bytes: "{bytes} bytes 読込中",
    detail_transcribing: "文字起こし中 {sec}s…",
    detail_elapsed: "経過 {sec}s",
    detail_reconnecting: "再接続中 {sec}s…",
    detail_synthesizing: "音声生成中…",
    detail_audio_ready: "音声再生準備完了",
    detail_audio_playing: "スピーカー再生中",
    detail_audio_done: "再生完了",
    detail_audio_prepare_fail: "再生準備に失敗しました",
    detail_audio_play_fail: "音声再生できませんでした",
    detail_audio_skipped: "音声取得をスキップしました",
    detail_empty_voice: "音声未検出",
    detail_checking_perm: "マイク権限を確認中…",
    detail_cooldown_sec: "再録音まで {sec}秒",

    body_idle: "マイクボタンで話し始め、もう一度タップで送信します。\n（最大30秒）",
    body_recording: "音声を録音中です…\n話し終わったら「停止して送信」をタップしてください。",
    body_checking: "録音ファイルを検証しています…",
    body_transferring: "スマホ側 Side Service へ音声を転送しています…",
    body_transcribing: "音声を文字起こししています…",
    body_no_reply: "(応答なし)",
    body_empty_voice: "音声を認識できませんでした。",
    body_cooldown: "マイクロック防止のため、次の録音まで少しお待ちください。",
    body_perm_denied: "マイク権限が許可されていません",

    prefix_transcript: "認識: {text}",
    prefix_status: "状態: {text}",
    audio_playing_label: "🔊 スピーカー再生中",
    audio_play_label: "🔊 音声再生",
    next_page: "次ページ ({curr}/{total})",

    settings_title: "zepp-muse-voice 接続設定",
    settings_desc: "Linux / WSL2 上の bridge-server の接続情報を入力してください。",
    settings_url_label: "ブリッジサーバー URL（例: http://100.x.y.z:8000）",
    settings_token_label: "認証トークン（Bearer Token）",
    settings_token_placeholder: "BRIDGE_AUTH_TOKEN と同じ値を入力",
    settings_tts_label: "ウォッチで音声回答を再生する（TTS）",
    settings_lang_label: "言語 / Language",
    settings_lang_auto: "自動（端末設定）",
    settings_lang_ja: "日本語",
    settings_lang_en: "English",
    settings_note: "※ URL とトークンは端末の settingsStorage に保存され、アプリコードへはハードコードされません。",
  },
  en: {
    phase_IDLE: "Ready",
    phase_RECORDING: "Recording",
    phase_CHECKING_FILE: "Checking file",
    phase_TRANSFERRING: "Sending to phone",
    phase_WAITING_MUSE: "Muse working",
    phase_RESULT: "Reply received",
    phase_PLAYING_AUDIO: "Playing audio",
    phase_ERROR: "Error",
    phase_COOLDOWN: "Cooling down",

    btn_start_rec: "Record",
    btn_stop_send: "Stop & Send",
    btn_checking: "Checking…",
    btn_transferring: "Sending…",
    btn_cancel: "Cancel",
    btn_processing: "Working…",
    btn_stop_audio: "Stop Audio",
    btn_back: "Back",
    btn_wait_sec: "Wait {sec}s",

    detail_tap_start: "Tap to record",
    detail_preparing: "Preparing mic…",
    detail_checking_size: "Verifying size",
    detail_reading_bytes: "Reading {bytes} B",
    detail_transcribing: "Transcribing {sec}s…",
    detail_elapsed: "Elapsed {sec}s",
    detail_reconnecting: "Reconnecting {sec}s…",
    detail_synthesizing: "Generating audio…",
    detail_audio_ready: "Audio ready",
    detail_audio_playing: "Playing on speaker",
    detail_audio_done: "Playback done",
    detail_audio_prepare_fail: "Audio prepare failed",
    detail_audio_play_fail: "Could not play audio",
    detail_audio_skipped: "Audio skipped",
    detail_empty_voice: "No speech detected",
    detail_checking_perm: "Checking mic permission…",
    detail_cooldown_sec: "Ready in {sec}s",

    body_idle: "Tap Record to start speaking, then tap again to send.\n(Max 30s)",
    body_recording: "Recording audio…\nTap 'Stop & Send' when finished.",
    body_checking: "Verifying the recorded audio file…",
    body_transferring: "Transferring audio to the phone Side Service…",
    body_transcribing: "Transcribing your voice…",
    body_no_reply: "(No reply)",
    body_empty_voice: "Could not recognize speech.",
    body_cooldown: "Please wait briefly before recording again to protect the microphone.",
    body_perm_denied: "Microphone permission was denied",

    prefix_transcript: "You: {text}",
    prefix_status: "Status: {text}",
    audio_playing_label: "🔊 Playing reply",
    audio_play_label: "🔊 Play reply",
    next_page: "Next ({curr}/{total})",

    settings_title: "zepp-muse-voice Connection",
    settings_desc: "Enter connection details for your Linux / WSL2 bridge-server.",
    settings_url_label: "Bridge Server URL (e.g. http://100.x.y.z:8000)",
    settings_token_label: "Auth Token (Bearer Token)",
    settings_token_placeholder: "Same value as BRIDGE_AUTH_TOKEN",
    settings_tts_label: "Play voice replies on watch (TTS)",
    settings_lang_label: "Language / 言語",
    settings_lang_auto: "Auto (device language)",
    settings_lang_ja: "日本語",
    settings_lang_en: "English",
    settings_note: "Note: URL and token are stored in settingsStorage and never hardcoded in app code.",
  },
};

const ACTIVITY_LABELS = {
  ja: {
    thinking: "考え中",
    researching: "調査中",
    planning: "計画中",
    working: "作業中",
    processing: "処理中",
    executing: "実行中",
    generating: "生成中",
    responding: "応答作成中",
    speaking: "応答中",
    listening: "待機中",
  },
  en: {
    thinking: "Thinking",
    researching: "Researching",
    planning: "Planning",
    working: "Working",
    processing: "Processing",
    executing: "Executing",
    generating: "Generating",
    responding: "Responding",
    speaking: "Speaking",
    listening: "Listening",
  },
};

export function detectWatchLanguage(getLanguageFn) {
  try {
    if (typeof getLanguageFn === "function") {
      const code = getLanguageFn();
      if (typeof code === "number") {
        return code === ZEPP_LANG_JA ? "ja" : "en";
      }
    }
  } catch (_err) {
    // Fallback to Japanese when runtime lacks getLanguage()
  }
  return "ja";
}

export function normalizeLanguageSetting(raw) {
  let value = raw;
  if (value === null || value === undefined) {
    return "auto";
  }
  if (typeof value === "string") {
    let str = value.trim();
    if (
      (str.startsWith('"') && str.endsWith('"')) ||
      (str.startsWith("[") && str.endsWith("]"))
    ) {
      try {
        value = JSON.parse(str);
      } catch (_err) {
        value = str.replace(/^"|"$/g, "");
      }
    } else {
      value = str;
    }
  }
  if (Array.isArray(value)) {
    value = value.length > 0 ? value[0] : "auto";
  }
  const normalized = String(value || "").trim().toLowerCase();
  if (normalized === "ja" || normalized === "en" || normalized === "auto") {
    return normalized;
  }
  return "auto";
}

export function detectPhoneLanguage(savedRaw) {
  const pref = normalizeLanguageSetting(savedRaw);
  if (pref === "ja" || pref === "en") {
    return pref;
  }
  try {
    if (typeof navigator !== "undefined" && navigator && typeof navigator.language === "string") {
      return navigator.language.toLowerCase().indexOf("ja") === 0 ? "ja" : "en";
    }
  } catch (_err) {
    // Ignore missing navigator
  }
  return "ja";
}

export function t(lang, key, vars) {
  const table = lang === "en" ? MESSAGES.en : MESSAGES.ja;
  let text = table[key];
  if (typeof text !== "string") {
    text = MESSAGES.ja[key] || key;
  }
  if (vars && typeof vars === "object") {
    const keys = Object.keys(vars);
    for (let i = 0; i < keys.length; i += 1) {
      const k = keys[i];
      text = text.replace(new RegExp(`\\{${k}\\}`, "g"), String(vars[k]));
    }
  }
  return text;
}

export function getActivityLabel(lang, activityCode, fallbackLabel) {
  const code = typeof activityCode === "string" ? activityCode.trim().toLowerCase() : "";
  const table = lang === "en" ? ACTIVITY_LABELS.en : ACTIVITY_LABELS.ja;
  if (code && table[code]) {
    return table[code];
  }
  if (fallbackLabel && typeof fallbackLabel === "string") {
    return fallbackLabel;
  }
  return lang === "en" ? "Working" : "動作中";
}
