import { SETTINGS_KEYS } from "../utils/constants";
import { detectPhoneLanguage, normalizeLanguageSetting, t } from "../utils/i18n";

AppSettingsPage({
  build(props) {
    const currentUrl = props.settingsStorage.getItem(SETTINGS_KEYS.BRIDGE_BASE_URL) || "";
    const currentToken = props.settingsStorage.getItem(SETTINGS_KEYS.BRIDGE_AUTH_TOKEN) || "";
    const rawTts = props.settingsStorage.getItem(SETTINGS_KEYS.TTS_ENABLED);
    const ttsEnabled = rawTts === null || rawTts === undefined || rawTts === "" ? true : rawTts === "true";
    const rawLang = props.settingsStorage.getItem(SETTINGS_KEYS.APP_LANGUAGE);
    const langPref = normalizeLanguageSetting(rawLang);
    const uiLang = detectPhoneLanguage(rawLang);

    return Section({ title: t(uiLang, "settings_title") }, [
      Text({}, t(uiLang, "settings_desc")),
      TextInput({
        label: t(uiLang, "settings_url_label"),
        settingsKey: SETTINGS_KEYS.BRIDGE_BASE_URL,
        placeholder: "http://100.x.y.z:8000",
        value: currentUrl,
        onChange: (val) => {
          const normalized = String(val || "").trim().replace(/\/+$/, "");
          props.settingsStorage.setItem(SETTINGS_KEYS.BRIDGE_BASE_URL, normalized);
        },
      }),
      TextInput({
        label: t(uiLang, "settings_token_label"),
        settingsKey: SETTINGS_KEYS.BRIDGE_AUTH_TOKEN,
        placeholder: t(uiLang, "settings_token_placeholder"),
        value: currentToken,
        onChange: (val) => {
          props.settingsStorage.setItem(SETTINGS_KEYS.BRIDGE_AUTH_TOKEN, String(val || "").trim());
        },
      }),
      Toggle({
        label: t(uiLang, "settings_tts_label"),
        settingsKey: SETTINGS_KEYS.TTS_ENABLED,
        value: ttsEnabled,
        onChange: (val) => {
          props.settingsStorage.setItem(SETTINGS_KEYS.TTS_ENABLED, val ? "true" : "false");
        },
      }),
      Select({
        label: t(uiLang, "settings_lang_label"),
        title: t(uiLang, "settings_lang_label"),
        settingsKey: SETTINGS_KEYS.APP_LANGUAGE,
        value: langPref,
        options: [
          { name: t(uiLang, "settings_lang_auto"), value: "auto" },
          { name: t(uiLang, "settings_lang_ja"), value: "ja" },
          { name: t(uiLang, "settings_lang_en"), value: "en" },
        ],
        onChange: (val) => {
          props.settingsStorage.setItem(SETTINGS_KEYS.APP_LANGUAGE, normalizeLanguageSetting(val));
        },
      }),
      Text({}, t(uiLang, "settings_note")),
    ]);
  },
});
