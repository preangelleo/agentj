// Playwright's Linux WebKit (libgcrypt) fails about 1 in 200-400 X25519 / Ed25519 `generateKey` calls with OperationError; the page then
// rightly reports a failed pairing. Measured with 5000 calls each on 26.6: 12 and 34 failures, Chromium 0. A paired WebKit fixture asks
// again for that one error only. Everything else, and a key that still fails, reaches the page unchanged.
export const retryWebkitKeygen = (context) => context.addInitScript(() => {
  const subtle = globalThis.crypto?.subtle, native = subtle?.generateKey;
  if (!native) return;
  subtle.generateKey = async function (...args) {
    for (let left = 4; ; left--) {
      try { return await native.apply(subtle, args); } catch (e) { if (e?.name !== 'OperationError' || !left) throw e; }
    }
  };
});
