"""Static integrity tests for zepp-app (stdlib unittest, zero external deps)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
ZEPP_DIR = APP_ROOT / "zepp-app"


def _iter_app_js_files() -> list[Path]:
    ignored = {"node_modules", "dist", ".zeus"}
    return sorted(
        p for p in ZEPP_DIR.rglob("*.js") if not any(part in ignored for part in p.relative_to(ZEPP_DIR).parts)
    )


def _strip_js_strings_and_comments(code: str) -> str:
    """Mask JS comments and string literals so brace/paren counts stay accurate."""
    out: list[str] = []
    i = 0
    n = len(code)
    state = "code"
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block"
                i += 2
                continue
            if ch == "'":
                state = "single"
                i += 1
                continue
            if ch == '"':
                state = "double"
                i += 1
                continue
            if ch == "`":
                state = "template"
                i += 1
                continue
            out.append(ch)
            i += 1
        elif state == "line":
            if ch == "\n":
                state = "code"
                out.append("\n")
            i += 1
        elif state == "block":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
            else:
                i += 1
        else:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if (
                (state == "single" and ch == "'")
                or (state == "double" and ch == '"')
                or (state == "template" and ch == "`")
            ):
                state = "code"
            i += 1
    return "".join(out)


class TestZeppAppStatic(unittest.TestCase):
    def test_app_json_manifest_valid(self) -> None:
        manifest = json.loads((ZEPP_DIR / "app.json").read_text(encoding="utf-8"))
        api_ver = (manifest.get("runtime") or manifest["app"]["runtime"])["apiVersion"]
        self.assertEqual(api_ver["target"], "3.7.0")
        self.assertIn("defaultLanguage", manifest)
        self.assertIn("device:os.mic", manifest.get("permissions", []))
        target = manifest["targets"]["amazfit-balance"]
        self.assertIn("page", target["module"])
        self.assertIn("app-side", target["module"])
        self.assertIn("setting", target["module"])
        ds = [p["deviceSource"] for p in target["platforms"]]
        self.assertEqual(ds, [8519936, 8519937, 8519939])
        self.assertEqual(target["designWidth"], 480)

    def test_required_guards_and_apis_present(self) -> None:
        page = (ZEPP_DIR / "page" / "index.js").read_text(encoding="utf-8")
        guard = (ZEPP_DIR / "utils" / "recorderGuard.js").read_text(encoding="utf-8")
        consts = (ZEPP_DIR / "utils" / "constants.js").read_text(encoding="utf-8")
        side = (ZEPP_DIR / "app-side" / "index.js").read_text(encoding="utf-8")
        setting = (ZEPP_DIR / "setting" / "index.js").read_text(encoding="utf-8")

        self.assertIn("@guard:RECORDER_COOLDOWN", guard)
        self.assertIn("@guard:RECORDER_ZERO_BYTE_CHECK", guard)
        self.assertIn("RECORDER_COOLDOWN_MS = 2500", consts)
        self.assertIn("MAX_RECORDING_MS = 30000", consts)
        self.assertIn('RECORDER_TARGET_URI = "data://voice_cmd.opus"', consts)
        self.assertIn('RECORDER_FS_PATH = "voice_cmd.opus"', consts)
        self.assertIn('REPLY_AUDIO_URI = "data://reply.mp3"', consts)
        self.assertIn('REPLY_AUDIO_FS_PATH = "reply.mp3"', consts)
        self.assertIn("AUDIO_SWITCH_COOLDOWN_MS = 1500", consts)
        self.assertIn('TTS_ENABLED: "ttsEnabled"', consts)
        self.assertIn("isPlayingAudio", guard)
        self.assertIn("markAudioStopped", guard)
        self.assertIn("statSync", page)
        self.assertIn("id.PLAYER", page)
        self.assertIn("BasePage", page)
        self.assertIn("this.request", page)
        self.assertIn("Vibrator", page)
        self.assertIn("VIEW_CONTAINER", page)
        self.assertIn("BaseSideService", side)
        self.assertIn("onRequest", side)
        self.assertIn("settings.settingsStorage", side)
        self.assertIn("/api/v1/voice-command", side)
        self.assertIn("/api/v1/voice-command/async", side)
        self.assertIn("/api/v1/jobs/", side)
        self.assertIn("VOICE_COMMAND_START", side)
        self.assertIn("VOICE_COMMAND_POLL", side)
        self.assertIn("VOICE_COMMAND_START", page)
        self.assertIn("VOICE_COMMAND_POLL", page)
        self.assertIn("prop.MORE", page)
        self.assertNotIn("widget.MORE", page)
        self.assertIn("primaryBtn.setProperty(prop.MORE", page)
        self.assertIn("press_color", page)
        self.assertIn("POLL_INTERVAL_FAST_MS", consts)
        self.assertIn("POLL_INTERVAL_SLOW_MS", consts)
        self.assertIn("POLL_INTERVAL_FAST_MS", page)
        self.assertIn("POLL_INTERVAL_SLOW_MS", page)
        self.assertIn("textReady", page)
        self.assertIn("START_CHIME_ASSET_PATH", consts)
        self.assertIn("AUTO_START_DELAY_MS", consts)
        self.assertIn("playStartChimeAndRecord", page)
        self.assertIn("autoStartTimer", page)
        beep = ZEPP_DIR / "assets" / "amazfit-balance" / "start_beep.mp3"
        self.assertTrue(beep.is_file(), f"Missing chime asset: {beep}")
        self.assertGreaterEqual(beep.stat().st_size, 200)
        self.assertIn("getLanguage", page)
        self.assertIn("SETTINGS_KEYS.APP_LANGUAGE", setting)
        self.assertIn('APP_LANGUAGE: "appLanguage"', consts)
        self.assertIn("Select(", setting)
        i18n_path = ZEPP_DIR / "utils" / "i18n.js"
        self.assertTrue(i18n_path.is_file())
        i18n_text = i18n_path.read_text(encoding="utf-8")
        ja_block = re.search(r"ja:\s*\{(.*?)\n  \},\n  en:\s*\{", i18n_text, re.S)
        en_block = re.search(r"en:\s*\{(.*?)\n  \},\n\};", i18n_text, re.S)
        self.assertIsNotNone(ja_block)
        self.assertIsNotNone(en_block)
        ja_keys = set(re.findall(r"^\s*([a-zA-Z0-9_]+):", ja_block.group(1), re.M))
        en_keys = set(re.findall(r"^\s*([a-zA-Z0-9_]+):", en_block.group(1), re.M))
        self.assertEqual(ja_keys, en_keys, f"i18n key mismatch: {ja_keys ^ en_keys}")
        self.assertTrue((APP_ROOT / "README.md").is_file())
        self.assertTrue((APP_ROOT / "docs" / "setup.md").is_file())
        self.assertIn("AppSettingsPage", setting)
        self.assertIn("Toggle", setting)
        self.assertIn("SETTINGS_KEYS.BRIDGE_BASE_URL", setting)
        self.assertIn("SETTINGS_KEYS.BRIDGE_AUTH_TOKEN", setting)
        self.assertIn("SETTINGS_KEYS.TTS_ENABLED", setting)

    def test_no_hardcoded_endpoints_or_secrets(self) -> None:
        for js_path in _iter_app_js_files():
            text = js_path.read_text(encoding="utf-8")
            # Ignore placeholder example URL in setting/index.js
            if js_path.name == "index.js" and js_path.parent.name == "setting":
                self.assertNotRegex(text, r"Bearer\s+(?!Token\b)[A-Za-z0-9._-]{8,}")
                continue
            self.assertNotRegex(text, r"https?://\d+\.\d+\.\d+\.\d+")
            self.assertNotIn("change-me-strong-token", text)
            self.assertNotRegex(text, r"mgst_[A-Za-z0-9]+")

    def test_js_balanced_delimiters(self) -> None:
        pairs = {"}": "{", ")": "(", "]": "["}
        js_files = _iter_app_js_files()
        self.assertGreaterEqual(len(js_files), 6)
        for js_path in js_files:
            masked = _strip_js_strings_and_comments(js_path.read_text(encoding="utf-8"))
            stack: list[str] = []
            for ch in masked:
                if ch in "{([":
                    stack.append(ch)
                elif ch in "})]":
                    self.assertTrue(stack, f"Unmatched closing {ch!r} in {js_path}")
                    top = stack.pop()
                    self.assertEqual(top, pairs[ch], f"Mismatched {top!r} vs {ch!r} in {js_path}")
            self.assertEqual(stack, [], f"Unclosed delimiters {stack} in {js_path}")

    def test_no_forbidden_voice_keyboard_tokens(self) -> None:
        for js_path in _iter_app_js_files():
            raw = js_path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\bSYSTEM_KEYBOARD\b", raw), js_path)
            self.assertIsNone(re.search(r"\bcreateKeyboard\b", raw), js_path)
            self.assertIsNone(re.search(r"inputType\s*\.\s*VOICE", raw), js_path)


if __name__ == "__main__":
    unittest.main()
