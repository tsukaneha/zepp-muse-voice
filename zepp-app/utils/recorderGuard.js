import {
  AUDIO_SWITCH_COOLDOWN_MS,
  ERROR_CODES,
  MAX_RECORDING_MS,
  RECORDER_COOLDOWN_MS,
} from "./constants";

/**
 * Guard helper mitigating BALANCE_RECORDER_0BYTE_LOCK on Amazfit Balance.
 * Enforces:
 * - Post-stop cooldown before allowing a new recording (@guard:RECORDER_COOLDOWN)
 * - Strict mutual exclusion between id.PLAYER playback and id.RECORDER
 * - Pre-transfer 0-byte file verification via statSync (@guard:RECORDER_ZERO_BYTE_CHECK)
 * - Maximum recording duration cap (default 30s)
 */
export function createRecorderGuard(options = {}) {
  const cooldownMs =
    typeof options.cooldownMs === "number" ? options.cooldownMs : RECORDER_COOLDOWN_MS;
  const audioCooldownMs =
    typeof options.audioCooldownMs === "number" ? options.audioCooldownMs : AUDIO_SWITCH_COOLDOWN_MS;
  const maxDurationMs =
    typeof options.maxDurationMs === "number" ? options.maxDurationMs : MAX_RECORDING_MS;

  let lastStopTime = 0;
  let lastAudioStopTime = 0;
  let playingAudio = false;
  let startedAt = 0;

  return {
    cooldownMs,
    audioCooldownMs,
    maxDurationMs,

    markStarted(now = Date.now()) {
      startedAt = now;
    },

    markStopped(now = Date.now()) {
      // @guard:RECORDER_COOLDOWN
      lastStopTime = now;
      startedAt = 0;
    },

    setPlayingAudio(active) {
      playingAudio = Boolean(active);
    },

    isPlayingAudio() {
      return playingAudio;
    },

    markAudioStopped(now = Date.now()) {
      playingAudio = false;
      lastAudioStopTime = now;
    },

    getElapsedMs(now = Date.now()) {
      if (!startedAt) return 0;
      return Math.max(0, now - startedAt);
    },

    isMaxDurationReached(now = Date.now()) {
      return startedAt > 0 && this.getElapsedMs(now) >= maxDurationMs;
    },

    getCooldownRemainingMs(now = Date.now()) {
      const recRem = lastStopTime ? Math.max(0, cooldownMs - (now - lastStopTime)) : 0;
      const audRem = lastAudioStopTime ? Math.max(0, audioCooldownMs - (now - lastAudioStopTime)) : 0;
      return Math.max(recRem, audRem);
    },

    getCooldownRemainingSec(now = Date.now()) {
      return Math.ceil(this.getCooldownRemainingMs(now) / 1000);
    },

    canRecord(now = Date.now()) {
      if (playingAudio) return false;
      return this.getCooldownRemainingMs(now) <= 0;
    },
  };
}

/**
 * Inspect recorded OPUS file size via @zos/fs statSync (relative path, no data://).
 */
export function verifyRecordedFile(statFn, fsPath) {
  // @guard:RECORDER_ZERO_BYTE_CHECK
  let stat = null;
  try {
    stat = statFn({ path: fsPath });
  } catch (err) {
    return {
      ok: false,
      errorCode: ERROR_CODES.ZERO_BYTE_LOCK,
      size: 0,
      detail: err && err.message ? String(err.message) : "stat failed",
    };
  }
  const size = stat && typeof stat.size === "number" ? stat.size : 0;
  if (!stat || size <= 0) {
    return {
      ok: false,
      errorCode: ERROR_CODES.ZERO_BYTE_LOCK,
      size: 0,
      detail: "0 bytes",
    };
  }
  return {
    ok: true,
    errorCode: null,
    size,
    detail: "",
  };
}
