import { BaseSideService } from "@zeppos/zml/base-side";
import {
  ERROR_CODES,
  POLL_REQUEST_TIMEOUT_MS,
  REQUEST_TIMEOUT_MS,
  SETTINGS_KEYS,
  START_REQUEST_TIMEOUT_MS,
} from "../utils/constants";
import { normalizeLanguageSetting } from "../utils/i18n";

function getSettingsStorage() {
  if (typeof settings !== "undefined" && settings && settings.settingsStorage) {
    return settings.settingsStorage;
  }
  return null;
}

function sanitizeSettingString(raw) {
  let str = String(raw === null || raw === undefined ? "" : raw).trim();
  if (str.length >= 2 && str.startsWith('"') && str.endsWith('"')) {
    try {
      const parsed = JSON.parse(str);
      if (typeof parsed === "string") {
        str = parsed.trim();
      }
    } catch (_err) {
      str = str.slice(1, -1).trim();
    }
  }
  return str;
}

function normalizeBaseUrl(rawUrl) {
  return sanitizeSettingString(rawUrl).replace(/\/+$/, "");
}

function readBridgeConfig() {
  const storage = getSettingsStorage();
  if (!storage || typeof storage.getItem !== "function") {
    return { baseUrl: "", authToken: "", ttsEnabled: true, appLanguage: "auto" };
  }
  const baseUrl = normalizeBaseUrl(storage.getItem(SETTINGS_KEYS.BRIDGE_BASE_URL));
  const authToken = sanitizeSettingString(storage.getItem(SETTINGS_KEYS.BRIDGE_AUTH_TOKEN));
  const rawTts = sanitizeSettingString(storage.getItem(SETTINGS_KEYS.TTS_ENABLED));
  const ttsEnabled = rawTts === "" ? true : rawTts === "true";
  const appLanguage = normalizeLanguageSetting(storage.getItem(SETTINGS_KEYS.APP_LANGUAGE));
  return { baseUrl, authToken, ttsEnabled, appLanguage };
}

function parseJsonBody(body) {
  if (body && typeof body === "object") return body;
  if (typeof body === "string") {
    try {
      return JSON.parse(body);
    } catch (_err) {
      return null;
    }
  }
  return null;
}

function mapHttpError(status, parsed) {
  if (parsed && parsed.error_code) {
    return {
      error_code: parsed.error_code,
      error_message: parsed.error_message || `HTTP ${status}`,
    };
  }
  if (status === 401 || status === 403) {
    return { error_code: ERROR_CODES.AUTH_FAILED, error_message: `HTTP ${status}` };
  }
  if (status === 400 || status === 413) {
    return { error_code: ERROR_CODES.INVALID_AUDIO, error_message: `HTTP ${status}` };
  }
  if (status === 504) {
    return { error_code: ERROR_CODES.TIMEOUT, error_message: `HTTP ${status}` };
  }
  return { error_code: ERROR_CODES.SERVER_ERROR, error_message: `HTTP ${status}` };
}

function fetchWithTimeout(requestObj, timeoutMs) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject({ code: ERROR_CODES.TIMEOUT, message: `timeout ${timeoutMs}ms` });
      }
    }, timeoutMs);

    // Strictly single-object Zepp OS fetch({ url, method, headers, body }) signature
    fetch(requestObj)
      .then((res) => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          resolve(res);
        }
      })
      .catch((err) => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(err);
        }
      });
  });
}

function formatCompletedPayload(parsed, ttsEnabled) {
  const includeAudio = Boolean(
    ttsEnabled && parsed.tts_status === "ok" && parsed.reply_audio_base64
  );
  return {
    status: parsed.status || "ok",
    transcript: parsed.transcript || "",
    muse_reply: parsed.muse_reply || "",
    display_text: parsed.display_text || "",
    chunks: Array.isArray(parsed.chunks) ? parsed.chunks : [],
    truncated: Boolean(parsed.truncated),
    tts_status: parsed.tts_status || "disabled",
    has_audio: includeAudio,
    reply_audio_base64: includeAudio ? parsed.reply_audio_base64 : null,
    reply_audio_format: includeAudio ? parsed.reply_audio_format || "mp3" : null,
  };
}

function buildVoicePayload(params, ttsEnabled, appLanguage) {
  const preferredLang =
    appLanguage === "ja" || appLanguage === "en"
      ? appLanguage
      : (params && params.language) || "ja";
  return {
    audio_base64: params && params.audio_base64 ? String(params.audio_base64) : "",
    format: (params && params.format) || "opus",
    filename: (params && params.filename) || "voice_cmd.opus",
    language: preferredLang,
    tts: ttsEnabled,
  };
}

async function handleVoiceCommand(params) {
  const { baseUrl, authToken, ttsEnabled, appLanguage } = readBridgeConfig();
  if (!baseUrl || !authToken) {
    return {
      status: "error",
      error_code: ERROR_CODES.MISSING_CONFIG,
      error_message: "bridgeBaseUrl or bridgeAuthToken is empty",
    };
  }

  const payload = buildVoicePayload(params, ttsEnabled, appLanguage);
  if (!payload.audio_base64) {
    return {
      status: "error",
      error_code: ERROR_CODES.INVALID_AUDIO,
      error_message: "audio_base64 is empty",
    };
  }

  try {
    const res = await fetchWithTimeout(
      {
        url: `${baseUrl}/api/v1/voice-command`,
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${authToken}`,
        },
        body: JSON.stringify(payload),
      },
      REQUEST_TIMEOUT_MS
    );

    const statusCode = typeof res.status === "number" ? res.status : 0;
    const parsed = parseJsonBody(res.body);

    if (statusCode >= 200 && statusCode < 300 && parsed) {
      return formatCompletedPayload(parsed, ttsEnabled);
    }

    const mapped = mapHttpError(statusCode, parsed);
    return {
      status: "error",
      error_code: mapped.error_code,
      error_message: mapped.error_message,
    };
  } catch (err) {
    const isTimeout = err && err.code === ERROR_CODES.TIMEOUT;
    return {
      status: "error",
      error_code: isTimeout ? ERROR_CODES.TIMEOUT : ERROR_CODES.NETWORK_UNREACHABLE,
      error_message: err && err.message ? String(err.message) : "network error",
    };
  }
}

async function handleVoiceCommandStart(params) {
  const { baseUrl, authToken, ttsEnabled, appLanguage } = readBridgeConfig();
  if (!baseUrl || !authToken) {
    return {
      status: "error",
      error_code: ERROR_CODES.MISSING_CONFIG,
      error_message: "bridgeBaseUrl or bridgeAuthToken is empty",
    };
  }

  const payload = buildVoicePayload(params, ttsEnabled, appLanguage);
  if (!payload.audio_base64) {
    return {
      status: "error",
      error_code: ERROR_CODES.INVALID_AUDIO,
      error_message: "audio_base64 is empty",
    };
  }

  try {
    const res = await fetchWithTimeout(
      {
        url: `${baseUrl}/api/v1/voice-command/async`,
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${authToken}`,
        },
        body: JSON.stringify(payload),
      },
      START_REQUEST_TIMEOUT_MS
    );

    const statusCode = typeof res.status === "number" ? res.status : 0;
    const parsed = parseJsonBody(res.body);

    if (statusCode >= 200 && statusCode < 300 && parsed) {
      if (parsed.status === "running") {
        return {
          status: "running",
          job_id: parsed.job_id || null,
          stage: parsed.stage || "muse",
          muse_name: parsed.muse_name || "",
          transcript: parsed.transcript || "",
          muse_status_code: parsed.muse_status_code || null,
          muse_status_label: parsed.muse_status_label || "送信中",
          muse_status_text: parsed.muse_status_text || "",
          partial_reply: parsed.partial_reply || "",
          elapsed_ms: typeof parsed.elapsed_ms === "number" ? parsed.elapsed_ms : 0,
        };
      }
      return formatCompletedPayload(parsed, ttsEnabled);
    }

    const mapped = mapHttpError(statusCode, parsed);
    return {
      status: "error",
      error_code: mapped.error_code,
      error_message: mapped.error_message,
    };
  } catch (err) {
    const isTimeout = err && err.code === ERROR_CODES.TIMEOUT;
    return {
      status: "error",
      error_code: isTimeout ? ERROR_CODES.TIMEOUT : ERROR_CODES.NETWORK_UNREACHABLE,
      error_message: err && err.message ? String(err.message) : "network error",
    };
  }
}

async function handleVoiceCommandPoll(params) {
  const { baseUrl, authToken, ttsEnabled } = readBridgeConfig();
  if (!baseUrl || !authToken) {
    return {
      status: "error",
      error_code: ERROR_CODES.MISSING_CONFIG,
      error_message: "bridgeBaseUrl or bridgeAuthToken is empty",
    };
  }

  const jobId = params && params.job_id ? String(params.job_id).trim() : "";
  if (!jobId) {
    return {
      status: "error",
      error_code: ERROR_CODES.SERVER_ERROR,
      error_message: "job_id is empty",
    };
  }

  try {
    const res = await fetchWithTimeout(
      {
        url: `${baseUrl}/api/v1/jobs/${encodeURIComponent(jobId)}`,
        method: "GET",
        headers: {
          Authorization: `Bearer ${authToken}`,
        },
      },
      POLL_REQUEST_TIMEOUT_MS
    );

    const statusCode = typeof res.status === "number" ? res.status : 0;
    const parsed = parseJsonBody(res.body);

    if (statusCode >= 200 && statusCode < 300 && parsed) {
      if (parsed.status === "running") {
        return {
          status: "running",
          job_id: parsed.job_id || jobId,
          stage: parsed.stage || "muse",
          muse_name: parsed.muse_name || "",
          transcript: parsed.transcript || "",
          muse_status_code: parsed.muse_status_code || null,
          muse_status_label: parsed.muse_status_label || "",
          muse_status_text: parsed.muse_status_text || "",
          partial_reply: parsed.partial_reply || "",
          muse_reply: parsed.muse_reply || "",
          display_text: parsed.display_text || "",
          chunks: Array.isArray(parsed.chunks) ? parsed.chunks : [],
          truncated: Boolean(parsed.truncated),
          elapsed_ms: typeof parsed.elapsed_ms === "number" ? parsed.elapsed_ms : 0,
        };
      }
      if (parsed.status === "error") {
        return {
          status: "error",
          error_code: parsed.error_code || ERROR_CODES.SERVER_ERROR,
          error_message: parsed.error_message || "job failed",
        };
      }
      return formatCompletedPayload(parsed, ttsEnabled);
    }

    const mapped = mapHttpError(statusCode, parsed);
    return {
      status: "error",
      error_code: mapped.error_code,
      error_message: mapped.error_message,
    };
  } catch (err) {
    const isTimeout = err && err.code === ERROR_CODES.TIMEOUT;
    return {
      status: "error",
      error_code: isTimeout ? ERROR_CODES.TIMEOUT : ERROR_CODES.NETWORK_UNREACHABLE,
      error_message: err && err.message ? String(err.message) : "network error",
    };
  }
}

AppSideService(
  BaseSideService({
    onInit() {},

    onRequest(req, res) {
      const method = req && req.method ? req.method : "";
      let promise = null;
      if (method === "VOICE_COMMAND") {
        promise = handleVoiceCommand(req.params);
      } else if (method === "VOICE_COMMAND_START") {
        promise = handleVoiceCommandStart(req.params);
      } else if (method === "VOICE_COMMAND_POLL") {
        promise = handleVoiceCommandPoll(req.params);
      }

      if (promise) {
        promise
          .then((result) => res(null, result))
          .catch((err) =>
            res(null, {
              status: "error",
              error_code: ERROR_CODES.SERVER_ERROR,
              error_message: err && err.message ? String(err.message) : "side service error",
            })
          );
        return;
      }

      res(null, {
        status: "error",
        error_code: ERROR_CODES.SERVER_ERROR,
        error_message: `unknown method: ${method || "none"}`,
      });
    },

    onRun() {},
    onDestroy() {},
  })
);
