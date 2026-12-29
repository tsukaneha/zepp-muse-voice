import { BasePage } from "@zeppos/zml/base-page";
import { createWidget, widget, prop, align, event, text_style } from "@zos/ui";
import { create, id, codec } from "@zos/media";
import { statSync, readFileSync, writeFileSync, rmSync } from "@zos/fs";
import { queryPermission, requestPermission } from "@zos/app";
import { getLanguage } from "@zos/settings";
import { Vibrator, VIBRATOR_SCENE_NOTIFICATION, VIBRATOR_SCENE_SHORT_LIGHT } from "@zos/sensor";
import {
  setPageBrightTime,
  resetPageBrightTime,
  pauseDropWristScreenOff,
  resetDropWristScreenOff,
} from "@zos/display";
import {
  APP_STATES,
  AUDIO_SWITCH_COOLDOWN_MS,
  AUTO_START_DELAY_MS,
  ERROR_CODES,
  KEEP_AWAKE_MS,
  MAX_POLL_DURATION_MS,
  MAX_RECORDING_MS,
  POLL_INTERVAL_FAST_MS,
  POLL_INTERVAL_SLOW_MS,
  POLL_SLOW_THRESHOLD_MS,
  RECORDER_COOLDOWN_MS,
  RECORDER_FS_PATH,
  RECORDER_TARGET_URI,
  REPLY_AUDIO_FS_PATH,
  REPLY_AUDIO_URI,
  START_CHIME_ASSET_PATH,
  START_CHIME_HANDOFF_MS,
  START_CHIME_TIMEOUT_MS,
  START_REQUEST_TIMEOUT_MS,
  getErrorMessage,
} from "../utils/constants";
import { createRecorderGuard, verifyRecordedFile } from "../utils/recorderGuard";
import { base64ToUint8, uint8ToBase64 } from "../utils/base64";
import { detectWatchLanguage, getActivityLabel, t } from "../utils/i18n";

const STATE_COLORS = {
  [APP_STATES.IDLE]: 0x3b82f6,
  [APP_STATES.RECORDING]: 0xef4444,
  [APP_STATES.CHECKING_FILE]: 0xf59e0b,
  [APP_STATES.TRANSFERRING]: 0x0ea5e9,
  [APP_STATES.WAITING_MUSE]: 0x8b5cf6,
  [APP_STATES.RESULT]: 0x10b981,
  [APP_STATES.PLAYING_AUDIO]: 0x14b8a6,
  [APP_STATES.ERROR]: 0xf97316,
  [APP_STATES.COOLDOWN]: 0x64748b,
};

const PRIMARY_BTN_LAYOUT = {
  x: 110,
  y: 366,
  w: 260,
  h: 66,
  radius: 33,
  text_size: 24,
  color: 0xffffff,
};

function safeDeleteFile(fsPath) {
  try {
    rmSync({ path: fsPath });
  } catch (_err) {
    // Ignore missing file errors
  }
}

Page(
  BasePage({
    state: {
      phase: APP_STATES.IDLE,
      statusDetail: "",
      transcript: "",
      replyText: "",
      chunks: [],
      chunkIndex: 0,
      audioReady: false,
      errorCode: null,
      errorMessage: "",
      activeJobId: null,
      museName: "",
      museStatusLabel: "",
      museStatusText: "",
      partialReply: "",
      pollErrors: 0,
      textReady: false,
    },

    build() {
      this.lang = detectWatchLanguage(getLanguage);
      this.state.statusDetail = t(this.lang, "detail_tap_start");
      this.guard = createRecorderGuard({
        cooldownMs: RECORDER_COOLDOWN_MS,
        audioCooldownMs: AUDIO_SWITCH_COOLDOWN_MS,
        maxDurationMs: MAX_RECORDING_MS,
      });
      this.recorder = null;
      this.player = null;
      this.playerListenersBound = false;
      this.vibrator = null;
      this.recordTimer = null;
      this.cooldownTimer = null;
      this.waitTimer = null;
      this.pollTimer = null;
      this.chimeTimer = null;
      this.autoStartTimer = null;
      this.destroyed = false;
      this.playingStartChime = false;
      this.waitStartedAt = 0;
      this.lastKeepAwakeAt = 0;
      this.lastBtnText = t(this.lang, "btn_start_rec");
      this.lastBtnColor = 0x2563eb;

      this.createLayout();
      this.render();

      this.autoStartTimer = setTimeout(() => {
        this.autoStartTimer = null;
        if (!this.destroyed && this.state.phase === APP_STATES.IDLE) {
          this.startRecording();
        }
      }, AUTO_START_DELAY_MS);
    },

    keepScreenAwake() {
      this.lastKeepAwakeAt = Date.now();
      try {
        setPageBrightTime({ brightTime: KEEP_AWAKE_MS });
      } catch (_err) {
        // Ignore on unsupported runtime
      }
      try {
        pauseDropWristScreenOff({ duration: KEEP_AWAKE_MS });
      } catch (_err) {
        // Ignore on unsupported runtime
      }
    },

    releaseScreenAwake() {
      try {
        resetPageBrightTime();
      } catch (_err) {
        // Ignore on unsupported runtime
      }
      try {
        resetDropWristScreenOff();
      } catch (_err) {
        // Ignore on unsupported runtime
      }
    },

    createLayout() {
      // Round 480x480 safe area centered vertically/horizontally
      this.badgeText = createWidget(widget.TEXT, {
        x: 90,
        y: 34,
        w: 300,
        h: 36,
        text: "Muse Voice",
        text_size: 26,
        color: 0xffffff,
        align_h: align.CENTER_H,
        align_v: align.CENTER_V,
      });

      this.phaseText = createWidget(widget.TEXT, {
        x: 90,
        y: 72,
        w: 300,
        h: 34,
        text: t(this.lang, `phase_${APP_STATES.IDLE}`),
        text_size: 22,
        color: STATE_COLORS[APP_STATES.IDLE],
        align_h: align.CENTER_H,
        align_v: align.CENTER_V,
      });

      this.detailText = createWidget(widget.TEXT, {
        x: 60,
        y: 108,
        w: 360,
        h: 34,
        text: this.state.statusDetail,
        text_size: 20,
        color: 0xcbd5e1,
        align_h: align.CENTER_H,
        align_v: align.CENTER_V,
      });

      // Scrollable response container for long Muse replies / error guidance
      this.scrollBox = createWidget(widget.VIEW_CONTAINER, {
        x: 56,
        y: 148,
        w: 368,
        h: 170,
        scroll_enable: true,
      });

      this.contentText = this.scrollBox.createWidget(widget.TEXT, {
        x: 8,
        y: 8,
        w: 352,
        h: 640,
        text: "",
        text_size: 22,
        color: 0xf1f5f9,
        align_h: align.LEFT,
        align_v: align.TOP,
        text_style: text_style.WRAP,
      });

      // Secondary action row (audio replay/stop)
      this.audioActionText = createWidget(widget.TEXT, {
        x: 80,
        y: 326,
        w: 320,
        h: 32,
        text: "",
        text_size: 20,
        color: 0x5eead4,
        align_h: align.CENTER_H,
        align_v: align.CENTER_V,
      });
      this.audioActionText.addEventListener(event.CLICK_UP, () => this.onAudioToggle());

      this.primaryBtn = createWidget(widget.BUTTON, {
        x: PRIMARY_BTN_LAYOUT.x,
        y: PRIMARY_BTN_LAYOUT.y,
        w: PRIMARY_BTN_LAYOUT.w,
        h: PRIMARY_BTN_LAYOUT.h,
        radius: PRIMARY_BTN_LAYOUT.radius,
        normal_color: 0x2563eb,
        press_color: 0x1d4ed8,
        text: t(this.lang, "btn_start_rec"),
        text_size: PRIMARY_BTN_LAYOUT.text_size,
        color: PRIMARY_BTN_LAYOUT.color,
        click_func: () => this.onPrimaryPress(),
      });

      this.pageHintText = createWidget(widget.TEXT, {
        x: 100,
        y: 438,
        w: 280,
        h: 28,
        text: "",
        text_size: 18,
        color: 0x94a3b8,
        align_h: align.CENTER_H,
        align_v: align.CENTER_V,
      });
      this.pageHintText.addEventListener(event.CLICK_UP, () => this.onNextChunk());
    },

    render() {
      const {
        phase,
        statusDetail,
        transcript,
        replyText,
        chunks,
        chunkIndex,
        audioReady,
        errorMessage,
        activeJobId,
        museName,
        museStatusLabel,
        museStatusText,
        partialReply,
      } = this.state;

      let phaseLabel = t(this.lang, `phase_${phase}`);
      if (phase === APP_STATES.WAITING_MUSE && museStatusLabel) {
        const displayName = museName || "Muse";
        phaseLabel = `${displayName}: ${museStatusLabel}`;
      }
      this.phaseText.setProperty(prop.MORE, {
        text: phaseLabel,
        color: STATE_COLORS[phase] || 0xffffff,
      });
      this.detailText.setProperty(prop.MORE, { text: statusDetail });

      let body = "";
      let btnText = t(this.lang, "btn_start_rec");
      let btnColor = 0x2563eb;
      let btnPressColor = 0x1d4ed8;
      let audioLabel = "";
      let hint = "";

      if (phase === APP_STATES.IDLE) {
        body = t(this.lang, "body_idle");
        btnText = t(this.lang, "btn_start_rec");
        btnColor = 0x2563eb;
        btnPressColor = 0x1d4ed8;
      } else if (phase === APP_STATES.RECORDING) {
        body = t(this.lang, "body_recording");
        btnText = t(this.lang, "btn_stop_send");
        btnColor = 0xef4444;
        btnPressColor = 0xdc2626;
      } else if (phase === APP_STATES.CHECKING_FILE) {
        body = t(this.lang, "body_checking");
        btnText = t(this.lang, "btn_checking");
        btnColor = 0x64748b;
        btnPressColor = 0x475569;
      } else if (phase === APP_STATES.TRANSFERRING) {
        body = t(this.lang, "body_transferring");
        btnText = t(this.lang, "btn_transferring");
        btnColor = 0x0ea5e9;
        btnPressColor = 0x0284c7;
      } else if (phase === APP_STATES.WAITING_MUSE) {
        const parts = [];
        if (transcript) {
          parts.push(t(this.lang, "prefix_transcript", { text: transcript }));
        }
        if (museStatusText) {
          parts.push(t(this.lang, "prefix_status", { text: museStatusText }));
        }
        if (partialReply) {
          parts.push(partialReply);
        }
        body = parts.length > 0 ? parts.join("\n\n") : t(this.lang, "body_transcribing");
        btnText = activeJobId ? t(this.lang, "btn_cancel") : t(this.lang, "btn_processing");
        btnColor = activeJobId ? 0x64748b : 0x8b5cf6;
        btnPressColor = activeJobId ? 0x475569 : 0x7c3aed;
      } else if (phase === APP_STATES.RESULT || phase === APP_STATES.PLAYING_AUDIO) {
        const displayChunk = chunks.length > 0 ? chunks[chunkIndex] : replyText;
        const prefix = transcript
          ? `${t(this.lang, "prefix_transcript", { text: transcript })}\n\n`
          : "";
        body = `${prefix}${displayChunk || t(this.lang, "body_no_reply")}`;
        btnText =
          phase === APP_STATES.PLAYING_AUDIO
            ? t(this.lang, "btn_stop_audio")
            : t(this.lang, "btn_start_rec");
        btnColor = phase === APP_STATES.PLAYING_AUDIO ? 0x14b8a6 : 0x2563eb;
        btnPressColor = phase === APP_STATES.PLAYING_AUDIO ? 0x0d9488 : 0x1d4ed8;
        if (phase === APP_STATES.PLAYING_AUDIO) {
          audioLabel = t(this.lang, "audio_playing_label");
        } else if (audioReady) {
          audioLabel = t(this.lang, "audio_play_label");
        }
        if (chunks.length > 1) {
          hint = t(this.lang, "next_page", { curr: chunkIndex + 1, total: chunks.length });
        }
      } else if (phase === APP_STATES.ERROR) {
        body = errorMessage || getErrorMessage(ERROR_CODES.SERVER_ERROR, "", this.lang);
        btnText = t(this.lang, "btn_start_rec");
        btnColor = 0x2563eb;
        btnPressColor = 0x1d4ed8;
      } else if (phase === APP_STATES.COOLDOWN) {
        const sec = this.guard.getCooldownRemainingSec();
        body = t(this.lang, "body_cooldown");
        btnText = t(this.lang, "btn_wait_sec", { sec });
        btnColor = 0x475569;
        btnPressColor = 0x334155;
      }

      this.contentText.setProperty(prop.MORE, { text: body });
      this.audioActionText.setProperty(prop.MORE, { text: audioLabel });
      if (btnText !== this.lastBtnText || btnColor !== this.lastBtnColor) {
        this.lastBtnText = btnText;
        this.lastBtnColor = btnColor;
        this.primaryBtn.setProperty(prop.MORE, {
          x: PRIMARY_BTN_LAYOUT.x,
          y: PRIMARY_BTN_LAYOUT.y,
          w: PRIMARY_BTN_LAYOUT.w,
          h: PRIMARY_BTN_LAYOUT.h,
          radius: PRIMARY_BTN_LAYOUT.radius,
          text_size: PRIMARY_BTN_LAYOUT.text_size,
          color: PRIMARY_BTN_LAYOUT.color,
          text: btnText,
          normal_color: btnColor,
          press_color: btnPressColor,
        });
      }
      this.pageHintText.setProperty(prop.MORE, { text: hint });
    },

    onPrimaryPress() {
      if (this.playingStartChime) {
        return;
      }
      const phase = this.state.phase;
      if (phase === APP_STATES.IDLE) {
        this.startRecording();
        return;
      }
      if (phase === APP_STATES.RECORDING) {
        this.stopRecordingAndSend();
        return;
      }
      if (phase === APP_STATES.WAITING_MUSE && this.state.activeJobId) {
        this.cancelActiveJob();
        return;
      }
      if (phase === APP_STATES.PLAYING_AUDIO) {
        this.stopAudioPlayback(APP_STATES.RESULT);
        return;
      }
      if (phase === APP_STATES.RESULT || phase === APP_STATES.ERROR) {
        this.startRecording();
        return;
      }
      if (phase === APP_STATES.COOLDOWN) {
        // Blocked during cooldown to prevent BALANCE_RECORDER_0BYTE_LOCK
        const sec = this.guard.getCooldownRemainingSec();
        this.state.statusDetail = t(this.lang, "detail_cooldown_sec", { sec });
        this.render();
      }
    },

    cancelActiveJob() {
      this.clearPollTimer();
      this.clearWaitTimer();
      this.state.activeJobId = null;
      this.state.museStatusLabel = "";
      this.state.museStatusText = "";
      this.state.partialReply = "";
      this.state.pollErrors = 0;
      this.state.textReady = false;
      safeDeleteFile(RECORDER_FS_PATH);
      this.returnToIdleOrCooldown();
    },

    onAudioToggle() {
      if (this.state.phase === APP_STATES.PLAYING_AUDIO) {
        this.stopAudioPlayback(APP_STATES.RESULT);
        return;
      }
      if (this.state.phase === APP_STATES.RESULT && this.state.audioReady) {
        this.startAudioPlayback();
      }
    },

    onNextChunk() {
      const isResultView =
        this.state.phase === APP_STATES.RESULT || this.state.phase === APP_STATES.PLAYING_AUDIO;
      if (!isResultView || this.state.chunks.length <= 1) {
        return;
      }
      this.state.chunkIndex = (this.state.chunkIndex + 1) % this.state.chunks.length;
      this.render();
    },

    startRecording() {
      if (this.playingStartChime) {
        return;
      }
      // Cancel any trailing TTS poll from the previous turn before recording again
      this.clearPollTimer();
      this.clearWaitTimer();
      this.state.activeJobId = null;
      this.state.textReady = false;
      // Enforce mutual exclusion with id.PLAYER playback
      if (this.guard.isPlayingAudio()) {
        this.stopAudioPlayback(APP_STATES.IDLE);
      }
      // @guard:RECORDER_COOLDOWN
      if (!this.guard.canRecord()) {
        this.enterCooldown();
        return;
      }

      // Check/request runtime microphone permission (device:os.mic)
      try {
        if (typeof queryPermission === "function") {
          const res = queryPermission({ permissions: ["device:os.mic"] });
          const status = Array.isArray(res) ? res[0] : 2;
          if (status !== 2 && typeof requestPermission === "function") {
            this.state.statusDetail = t(this.lang, "detail_checking_perm");
            this.render();
            requestPermission({
              permissions: ["device:os.mic"],
              callback: (cbRes) => {
                const granted = Array.isArray(cbRes) ? cbRes[0] === 2 : Boolean(cbRes);
                if (granted) {
                  this.playStartChimeAndRecord();
                } else {
                  this.showError(ERROR_CODES.RECORDER_ERROR, t(this.lang, "body_perm_denied"));
                }
              },
            });
            return;
          }
        }
      } catch (_err) {
        // Fallback to attempting recording if runtime lacks dynamic permission check
      }

      this.playStartChimeAndRecord();
    },

    playStartChimeAndRecord() {
      this.clearChimeTimer();
      this.playingStartChime = true;
      this.keepScreenAwake();
      this.state.statusDetail = t(this.lang, "detail_preparing");
      this.render();
      this.notifyShortCue();

      // Failsafe so recording still starts even if PREPARE/COMPLETE never fires
      this.chimeTimer = setTimeout(() => {
        this.finishStartChimeAndRecord();
      }, START_CHIME_TIMEOUT_MS);

      try {
        const player = this.ensurePlayer();
        try {
          if (typeof player.stop === "function") {
            player.stop();
          }
        } catch (_err) {
          // Ignore stop errors when player is idle
        }
        player.setSource(player.source.FILE, { file: START_CHIME_ASSET_PATH });
        player.prepare();
      } catch (_err) {
        this.finishStartChimeAndRecord();
      }
    },

    finishStartChimeAndRecord() {
      if (!this.playingStartChime) {
        return;
      }
      this.playingStartChime = false;
      this.clearChimeTimer();
      try {
        if (this.player && typeof this.player.stop === "function") {
          this.player.stop();
        }
      } catch (_err) {
        // Ignore stop errors
      }
      if (this.destroyed) {
        return;
      }
      // Small handoff margin between speaker release and mic start
      this.chimeTimer = setTimeout(() => {
        this.chimeTimer = null;
        if (!this.destroyed) {
          this.beginRecordingInternal();
        }
      }, START_CHIME_HANDOFF_MS);
    },

    beginRecordingInternal() {
      safeDeleteFile(RECORDER_FS_PATH);
      safeDeleteFile(REPLY_AUDIO_FS_PATH);
      this.state.audioReady = false;
      try {
        if (!this.recorder) {
          this.recorder = create(id.RECORDER);
        }
        this.recorder.setFormat(codec.OPUS, { target_file: RECORDER_TARGET_URI });
        this.recorder.start();
      } catch (err) {
        this.guard.markStopped();
        this.showError(ERROR_CODES.RECORDER_ERROR, err && err.message ? String(err.message) : "");
        return;
      }

      this.guard.markStarted();
      this.keepScreenAwake();
      this.state.phase = APP_STATES.RECORDING;
      this.state.statusDetail = "00s / 30s";
      this.state.errorCode = null;
      this.state.errorMessage = "";
      this.render();

      this.clearRecordTimer();
      this.recordTimer = setInterval(() => {
        const elapsedSec = Math.floor(this.guard.getElapsedMs() / 1000);
        const maxSec = Math.floor(MAX_RECORDING_MS / 1000);
        const padded = elapsedSec < 10 ? `0${elapsedSec}` : `${elapsedSec}`;
        this.state.statusDetail = `${padded}s / ${maxSec}s`;
        if (this.guard.isMaxDurationReached()) {
          this.stopRecordingAndSend();
          return;
        }
        this.render();
      }, 250);
    },

    stopRecordingAndSend() {
      this.clearRecordTimer();
      try {
        if (this.recorder) {
          this.recorder.stop();
        }
      } catch (err) {
        this.guard.markStopped();
        this.showError(ERROR_CODES.RECORDER_ERROR, err && err.message ? String(err.message) : "");
        return;
      }

      // Immediately record stop time for cooldown enforcement (@guard:RECORDER_COOLDOWN)
      this.guard.markStopped();
      this.state.phase = APP_STATES.CHECKING_FILE;
      this.state.statusDetail = t(this.lang, "detail_checking_size");
      this.render();

      // Mandatory 0-byte guard before sending (@guard:RECORDER_ZERO_BYTE_CHECK)
      const check = verifyRecordedFile(statSync, RECORDER_FS_PATH);
      if (!check.ok) {
        this.showError(check.errorCode, check.detail);
        return;
      }

      this.sendAudioViaZml(check.size);
    },

    sendAudioViaZml(fileSizeBytes) {
      this.state.phase = APP_STATES.TRANSFERRING;
      this.state.statusDetail = t(this.lang, "detail_reading_bytes", { bytes: fileSizeBytes });
      this.render();

      let rawBuf = null;
      try {
        rawBuf = readFileSync({ path: RECORDER_FS_PATH });
      } catch (err) {
        this.showError(ERROR_CODES.INVALID_AUDIO, err && err.message ? String(err.message) : "read failed");
        return;
      }
      if (!rawBuf) {
        this.showError(ERROR_CODES.ZERO_BYTE_LOCK, "read returned empty");
        return;
      }

      const audioBytes = new Uint8Array(rawBuf);
      if (audioBytes.length === 0) {
        this.showError(ERROR_CODES.ZERO_BYTE_LOCK, "0 bytes");
        return;
      }

      const audioBase64 = uint8ToBase64(audioBytes);
      this.clearPollTimer();
      this.keepScreenAwake();
      this.state.phase = APP_STATES.WAITING_MUSE;
      this.state.activeJobId = null;
      this.state.transcript = "";
      this.state.museName = "";
      this.state.museStatusLabel = "";
      this.state.museStatusText = "";
      this.state.partialReply = "";
      this.state.pollErrors = 0;
      this.state.textReady = false;
      this.state.statusDetail = t(this.lang, "detail_transcribing", { sec: 0 });
      this.render();

      this.clearWaitTimer();
      this.waitStartedAt = Date.now();
      this.waitTimer = setInterval(() => {
        if (this.state.phase !== APP_STATES.WAITING_MUSE) {
          this.clearWaitTimer();
          return;
        }
        const elapsed = Math.floor((Date.now() - this.waitStartedAt) / 1000);
        if (this.state.activeJobId) {
          if (this.state.pollErrors > 0) {
            this.state.statusDetail = t(this.lang, "detail_reconnecting", { sec: elapsed });
          } else {
            this.state.statusDetail = t(this.lang, "detail_elapsed", { sec: elapsed });
          }
        } else {
          this.state.statusDetail = t(this.lang, "detail_transcribing", { sec: elapsed });
        }
        this.render();
      }, 1000);

      this.request(
        {
          method: "VOICE_COMMAND_START",
          params: {
            audio_base64: audioBase64,
            format: "opus",
            filename: RECORDER_FS_PATH,
            language: this.lang,
          },
        },
        { timeout: START_REQUEST_TIMEOUT_MS }
      )
        .then((msg) => this.handleStartResponse(msg))
        .catch((err) => {
          this.clearWaitTimer();
          this.clearPollTimer();
          const detail = err && err.message ? String(err.message) : String(err || "request failed");
          const isTimeout = /timeout/i.test(detail);
          this.showError(isTimeout ? ERROR_CODES.TIMEOUT : ERROR_CODES.TRANSFER_FAILED, detail);
        });
    },

    handleStartResponse(msg) {
      safeDeleteFile(RECORDER_FS_PATH);
      if (this.state.phase !== APP_STATES.WAITING_MUSE) {
        return;
      }
      if (!msg || typeof msg !== "object") {
        this.showError(ERROR_CODES.SERVER_ERROR, "empty start response");
        return;
      }
      if (msg.status === "running" && msg.job_id) {
        this.state.activeJobId = msg.job_id;
        this.state.transcript = msg.transcript || "";
        this.state.museName = msg.muse_name || "";
        this.state.museStatusLabel = getActivityLabel(
          this.lang,
          msg.muse_status_code,
          msg.muse_status_label || (this.lang === "en" ? "Sending" : "送信中")
        );
        this.state.museStatusText = msg.muse_status_text || "";
        this.state.partialReply = msg.partial_reply || "";
        this.state.pollErrors = 0;
        const elapsed = Math.floor((Date.now() - this.waitStartedAt) / 1000);
        this.state.statusDetail = t(this.lang, "detail_elapsed", { sec: elapsed });
        this.render();
        this.scheduleNextPoll(msg.job_id);
        return;
      }
      this.handleSideResponse(msg);
    },

    scheduleNextPoll(jobId) {
      this.clearPollTimer();
      const elapsed = Date.now() - this.waitStartedAt;
      const delayMs =
        this.state.phase === APP_STATES.RESULT || elapsed < POLL_SLOW_THRESHOLD_MS
          ? POLL_INTERVAL_FAST_MS
          : POLL_INTERVAL_SLOW_MS;
      this.pollTimer = setTimeout(() => {
        this.pollTimer = null;
        this.pollActiveJob(jobId);
      }, delayMs);
    },

    pollActiveJob(jobId) {
      const canPoll =
        (this.state.phase === APP_STATES.WAITING_MUSE || this.state.phase === APP_STATES.RESULT) &&
        this.state.activeJobId === jobId;
      if (!canPoll) {
        return;
      }
      const now = Date.now();
      if (now - this.waitStartedAt >= MAX_POLL_DURATION_MS) {
        this.clearPollTimer();
        this.state.activeJobId = null;
        if (this.state.textReady) {
          this.state.statusDetail = t(this.lang, "detail_audio_skipped");
          this.releaseScreenAwake();
          this.render();
          return;
        }
        this.showError(ERROR_CODES.TIMEOUT, "max wait exceeded");
        return;
      }
      if (now - this.lastKeepAwakeAt >= 60000) {
        this.keepScreenAwake();
      }

      this.request(
        {
          method: "VOICE_COMMAND_POLL",
          params: { job_id: jobId },
        },
        { timeout: 15000 }
      )
        .then((msg) => {
          const stillActive =
            (this.state.phase === APP_STATES.WAITING_MUSE || this.state.phase === APP_STATES.RESULT) &&
            this.state.activeJobId === jobId;
          if (!stillActive) {
            return;
          }
          if (!msg || typeof msg !== "object") {
            this.handlePollError(jobId, "empty poll response");
            return;
          }
          if (msg.status === "running") {
            this.state.pollErrors = 0;
            if (msg.stage === "tts" && msg.display_text) {
              this.clearWaitTimer();
              const firstText = !this.state.textReady;
              this.state.phase = APP_STATES.RESULT;
              if (msg.transcript) {
                this.state.transcript = msg.transcript;
              }
              this.state.replyText = msg.display_text;
              this.state.chunks = Array.isArray(msg.chunks) ? msg.chunks : [];
              if (firstText) {
                this.state.chunkIndex = 0;
                this.state.textReady = true;
                this.notifyVibration();
              }
              this.state.audioReady = false;
              this.state.statusDetail = t(this.lang, "detail_synthesizing");
              this.render();
              this.scheduleNextPoll(jobId);
              return;
            }
            if (msg.muse_name) {
              this.state.museName = msg.muse_name;
            }
            if (msg.transcript) {
              this.state.transcript = msg.transcript;
            }
            this.state.museStatusLabel = getActivityLabel(
              this.lang,
              msg.muse_status_code,
              msg.muse_status_label || this.state.museStatusLabel
            );
            this.state.museStatusText = msg.muse_status_text || "";
            this.state.partialReply = msg.partial_reply || "";
            const elapsed = Math.floor((Date.now() - this.waitStartedAt) / 1000);
            this.state.statusDetail = t(this.lang, "detail_elapsed", { sec: elapsed });
            this.render();
            this.scheduleNextPoll(jobId);
            return;
          }
          if (
            msg.status === "error" &&
            (msg.error_code === ERROR_CODES.NETWORK_UNREACHABLE || msg.error_code === ERROR_CODES.TIMEOUT)
          ) {
            this.handlePollError(jobId, msg.error_message || msg.error_code);
            return;
          }
          this.clearPollTimer();
          this.state.activeJobId = null;
          this.handleSideResponse(msg);
        })
        .catch((err) => {
          const stillActive =
            (this.state.phase === APP_STATES.WAITING_MUSE || this.state.phase === APP_STATES.RESULT) &&
            this.state.activeJobId === jobId;
          if (!stillActive) {
            return;
          }
          const detail = err && err.message ? String(err.message) : String(err || "poll failed");
          this.handlePollError(jobId, detail);
        });
    },

    handlePollError(jobId, detail) {
      this.state.pollErrors += 1;
      if (this.state.pollErrors < 3) {
        if (!this.state.textReady) {
          const elapsed = Math.floor((Date.now() - this.waitStartedAt) / 1000);
          this.state.statusDetail = t(this.lang, "detail_reconnecting", { sec: elapsed });
          this.render();
        }
        this.scheduleNextPoll(jobId);
        return;
      }
      this.clearPollTimer();
      this.state.activeJobId = null;
      if (this.state.textReady) {
        // Text is already displayed; degrade gracefully instead of replacing it with an error screen.
        this.state.statusDetail = t(this.lang, "detail_audio_skipped");
        this.releaseScreenAwake();
        this.render();
        return;
      }
      const isTimeout = /timeout/i.test(detail);
      this.showError(isTimeout ? ERROR_CODES.TIMEOUT : ERROR_CODES.NETWORK_UNREACHABLE, detail);
    },

    saveReplyAudio(b64Audio) {
      if (!b64Audio) {
        return false;
      }
      try {
        if (this.player && typeof this.player.stop === "function") {
          this.player.stop();
        }
      } catch (_err) {
        // Ignore stop errors before overwriting file
      }
      try {
        safeDeleteFile(REPLY_AUDIO_FS_PATH);
        const bytes = base64ToUint8(b64Audio);
        if (!bytes || bytes.length === 0) {
          return false;
        }
        writeFileSync({
          path: REPLY_AUDIO_FS_PATH,
          data: bytes.buffer,
        });
        const check = verifyRecordedFile(statSync, REPLY_AUDIO_FS_PATH);
        return check.ok;
      } catch (_err) {
        return false;
      }
    },

    ensurePlayer() {
      if (!this.player) {
        this.player = create(id.PLAYER);
      }
      if (!this.playerListenersBound && this.player && typeof this.player.addEventListener === "function") {
        this.playerListenersBound = true;
        this.player.addEventListener(this.player.event.PREPARE, (result) => {
          if (this.playingStartChime) {
            if (result) {
              try {
                this.player.start();
              } catch (_err) {
                this.finishStartChimeAndRecord();
              }
            } else {
              this.finishStartChimeAndRecord();
            }
            return;
          }
          if (result && this.guard.isPlayingAudio()) {
            this.player.start();
          } else {
            try {
              if (typeof this.player.stop === "function") {
                this.player.stop();
              }
            } catch (_err) {
              // Ignore stop errors on prepare failure
            }
            this.guard.markAudioStopped();
            if (this.state.phase === APP_STATES.PLAYING_AUDIO) {
              this.state.phase = APP_STATES.RESULT;
              this.state.statusDetail = t(this.lang, "detail_audio_prepare_fail");
              this.render();
            }
          }
        });
        this.player.addEventListener(this.player.event.COMPLETE, () => {
          if (this.playingStartChime) {
            this.finishStartChimeAndRecord();
            return;
          }
          try {
            if (typeof this.player.stop === "function") {
              this.player.stop();
            }
          } catch (_err) {
            // Ignore stop errors on completion
          }
          this.guard.markAudioStopped();
          this.releaseScreenAwake();
          if (this.state.phase === APP_STATES.PLAYING_AUDIO) {
            this.state.phase = APP_STATES.RESULT;
            this.state.statusDetail = t(this.lang, "detail_audio_done");
            this.render();
          }
        });
      }
      return this.player;
    },

    startAudioPlayback() {
      if (this.state.phase === APP_STATES.RECORDING) {
        return;
      }
      const check = verifyRecordedFile(statSync, REPLY_AUDIO_FS_PATH);
      if (!check.ok) {
        this.state.audioReady = false;
        this.render();
        return;
      }
      try {
        const player = this.ensurePlayer();
        // Official Zepp OS replay lifecycle: stop() -> setSource() -> prepare() -> start()
        try {
          if (typeof player.stop === "function") {
            player.stop();
          }
        } catch (_err) {
          // Ignore stop errors when player is already idle
        }
        this.guard.setPlayingAudio(true);
        this.keepScreenAwake();
        this.state.phase = APP_STATES.PLAYING_AUDIO;
        this.state.statusDetail = t(this.lang, "detail_audio_playing");
        this.render();
        player.setSource(player.source.FILE, { file: REPLY_AUDIO_URI });
        player.prepare();
      } catch (_err) {
        this.guard.markAudioStopped();
        this.state.phase = APP_STATES.RESULT;
        this.state.statusDetail = t(this.lang, "detail_audio_play_fail");
        this.render();
      }
    },

    stopAudioPlayback(nextPhase) {
      try {
        if (this.player && typeof this.player.stop === "function") {
          this.player.stop();
        }
      } catch (_err) {
        // Ignore stop errors
      }
      this.guard.markAudioStopped();
      this.releaseScreenAwake();
      if (nextPhase) {
        this.state.phase = nextPhase;
        this.state.statusDetail = t(this.lang, "detail_tap_start");
        this.render();
      }
    },

    handleSideResponse(msg) {
      this.clearWaitTimer();
      this.clearPollTimer();
      this.state.activeJobId = null;
      this.state.museStatusLabel = "";
      this.state.museStatusText = "";
      this.state.partialReply = "";
      this.state.pollErrors = 0;
      safeDeleteFile(RECORDER_FS_PATH);
      if (!msg || typeof msg !== "object") {
        this.showError(ERROR_CODES.SERVER_ERROR, "empty response");
        return;
      }

      if (msg.status === "ok") {
        const alreadyNotified = Boolean(this.state.textReady);
        this.state.phase = APP_STATES.RESULT;
        this.state.transcript = msg.transcript || this.state.transcript || "";
        this.state.replyText = msg.display_text || msg.muse_reply || this.state.replyText || "";
        this.state.chunks = Array.isArray(msg.chunks) ? msg.chunks : this.state.chunks;
        if (!alreadyNotified || this.state.chunkIndex >= this.state.chunks.length) {
          this.state.chunkIndex = 0;
        }
        this.state.textReady = true;
        this.state.audioReady = Boolean(msg.has_audio && this.saveReplyAudio(msg.reply_audio_base64));
        this.state.statusDetail = this.state.audioReady
          ? t(this.lang, "detail_audio_ready")
          : t(this.lang, "detail_tap_start");
        if (!alreadyNotified) {
          this.notifyVibration();
        }
        this.render();
        if (this.state.audioReady) {
          this.startAudioPlayback();
        } else {
          this.releaseScreenAwake();
        }
        return;
      }

      if (msg.status === "empty_transcript") {
        this.releaseScreenAwake();
        this.state.phase = APP_STATES.RESULT;
        this.state.statusDetail = t(this.lang, "detail_empty_voice");
        this.state.transcript = "";
        this.state.replyText = msg.display_text || t(this.lang, "body_empty_voice");
        this.state.chunks = [];
        this.state.chunkIndex = 0;
        this.state.audioReady = false;
        this.notifyVibration();
        this.render();
        return;
      }

      const code = msg.error_code || ERROR_CODES.SERVER_ERROR;
      this.showError(code, msg.error_message || "");
    },

    showError(errorCode, detail) {
      this.clearWaitTimer();
      this.clearPollTimer();
      this.state.activeJobId = null;
      this.state.museStatusLabel = "";
      this.state.museStatusText = "";
      this.state.partialReply = "";
      this.state.pollErrors = 0;
      this.state.textReady = false;
      this.releaseScreenAwake();
      safeDeleteFile(RECORDER_FS_PATH);
      this.state.phase = APP_STATES.ERROR;
      this.state.errorCode = errorCode;
      this.state.errorMessage = getErrorMessage(errorCode, detail, this.lang);
      this.state.statusDetail = errorCode;
      this.render();
    },

    returnToIdleOrCooldown() {
      this.clearWaitTimer();
      this.clearPollTimer();
      this.state.activeJobId = null;
      this.state.museStatusLabel = "";
      this.state.museStatusText = "";
      this.state.partialReply = "";
      this.state.pollErrors = 0;
      this.state.textReady = false;
      this.releaseScreenAwake();
      if (this.guard.isPlayingAudio()) {
        this.stopAudioPlayback(null);
      }
      safeDeleteFile(REPLY_AUDIO_FS_PATH);
      this.state.audioReady = false;
      if (!this.guard.canRecord()) {
        this.enterCooldown();
        return;
      }
      this.state.phase = APP_STATES.IDLE;
      this.state.statusDetail = t(this.lang, "detail_tap_start");
      this.render();
    },

    enterCooldown() {
      this.clearCooldownTimer();
      this.state.phase = APP_STATES.COOLDOWN;
      this.state.statusDetail = t(this.lang, "detail_cooldown_sec", {
        sec: this.guard.getCooldownRemainingSec(),
      });
      this.render();

      this.cooldownTimer = setInterval(() => {
        if (this.guard.canRecord()) {
          this.clearCooldownTimer();
          this.state.phase = APP_STATES.IDLE;
          this.state.statusDetail = t(this.lang, "detail_tap_start");
          this.render();
          return;
        }
        this.state.statusDetail = t(this.lang, "detail_cooldown_sec", {
          sec: this.guard.getCooldownRemainingSec(),
        });
        this.render();
      }, 250);
    },

    notifyShortCue() {
      try {
        if (!this.vibrator) {
          this.vibrator = new Vibrator();
        }
        const mode =
          typeof VIBRATOR_SCENE_SHORT_LIGHT !== "undefined"
            ? VIBRATOR_SCENE_SHORT_LIGHT
            : VIBRATOR_SCENE_NOTIFICATION;
        this.vibrator.setMode({ mode });
        this.vibrator.start();
      } catch (_err) {
        // Ignore vibrator errors on simulator/unavailable runtime
      }
    },

    notifyVibration() {
      try {
        if (!this.vibrator) {
          this.vibrator = new Vibrator();
        }
        this.vibrator.setMode({ mode: VIBRATOR_SCENE_NOTIFICATION });
        this.vibrator.start();
      } catch (_err) {
        // Ignore vibrator errors on simulator/unavailable runtime
      }
    },

    clearRecordTimer() {
      if (this.recordTimer) {
        clearInterval(this.recordTimer);
        this.recordTimer = null;
      }
    },

    clearCooldownTimer() {
      if (this.cooldownTimer) {
        clearInterval(this.cooldownTimer);
        this.cooldownTimer = null;
      }
    },

    clearWaitTimer() {
      if (this.waitTimer) {
        clearInterval(this.waitTimer);
        this.waitTimer = null;
      }
    },

    clearPollTimer() {
      if (this.pollTimer) {
        clearTimeout(this.pollTimer);
        this.pollTimer = null;
      }
    },

    clearChimeTimer() {
      if (this.chimeTimer) {
        clearTimeout(this.chimeTimer);
        this.chimeTimer = null;
      }
    },

    clearAutoStartTimer() {
      if (this.autoStartTimer) {
        clearTimeout(this.autoStartTimer);
        this.autoStartTimer = null;
      }
    },

    onDestroy() {
      this.destroyed = true;
      const wasPlayingChime = this.playingStartChime;
      this.playingStartChime = false;
      this.clearRecordTimer();
      this.clearCooldownTimer();
      this.clearWaitTimer();
      this.clearPollTimer();
      this.clearChimeTimer();
      this.clearAutoStartTimer();
      this.releaseScreenAwake();
      if (wasPlayingChime) {
        try {
          if (this.player && typeof this.player.stop === "function") {
            this.player.stop();
          }
        } catch (_err) {
          // Ignore stop error during teardown
        }
      }
      if (this.guard && this.guard.isPlayingAudio()) {
        this.stopAudioPlayback(null);
      }
      try {
        if (this.recorder && this.state.phase === APP_STATES.RECORDING) {
          this.recorder.stop();
          this.guard.markStopped();
        }
      } catch (_err) {
        // Ignore stop error during teardown
      }
      safeDeleteFile(REPLY_AUDIO_FS_PATH);
      try {
        if (this.vibrator) {
          this.vibrator.stop();
        }
      } catch (_err) {
        // Ignore vibrator stop error
      }
    },
  })
);
