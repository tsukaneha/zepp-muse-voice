const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

export function uint8ToBase64(bytes) {
  if (!bytes || bytes.length === 0) {
    return "";
  }
  if (typeof Buffer !== "undefined") {
    return Buffer.from(bytes).toString("base64");
  }
  let out = "";
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i];
    const b = i + 1 < bytes.length ? bytes[i + 1] : 0;
    const c = i + 2 < bytes.length ? bytes[i + 2] : 0;
    const triple = (a << 16) | (b << 8) | c;
    out += ALPHABET[(triple >> 18) & 0x3f];
    out += ALPHABET[(triple >> 12) & 0x3f];
    out += i + 1 < bytes.length ? ALPHABET[(triple >> 6) & 0x3f] : "=";
    out += i + 2 < bytes.length ? ALPHABET[triple & 0x3f] : "=";
  }
  return out;
}

export function base64ToUint8(b64) {
  if (!b64) {
    return new Uint8Array(0);
  }
  if (typeof Buffer !== "undefined") {
    return new Uint8Array(Buffer.from(b64, "base64"));
  }
  const clean = String(b64).replace(/[^A-Za-z0-9+/=]/g, "");
  const out = [];
  for (let i = 0; i < clean.length; i += 4) {
    const c1 = ALPHABET.indexOf(clean[i]);
    const c2 = ALPHABET.indexOf(clean[i + 1]);
    const c3 = clean[i + 2] === "=" ? -1 : ALPHABET.indexOf(clean[i + 2]);
    const c4 = clean[i + 3] === "=" ? -1 : ALPHABET.indexOf(clean[i + 3]);
    if (c1 < 0 || c2 < 0) break;
    const n = (c1 << 18) | (c2 << 12) | ((c3 >= 0 ? c3 : 0) << 6) | (c4 >= 0 ? c4 : 0);
    out.push((n >> 16) & 0xff);
    if (c3 >= 0) out.push((n >> 8) & 0xff);
    if (c4 >= 0) out.push(n & 0xff);
  }
  return new Uint8Array(out);
}
