"use strict";
/*
 * Loaded synchronously in <head>, before the stylesheet paints, so the saved theme is applied
 * without a flash of the wrong colors. Order of precedence: ?theme= URL parameter, then the
 * choice saved in localStorage, then the operating system setting.
 */
(() => {
  const KEY = "oma.prefs";
  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(KEY) || "{}") || {};
  } catch (e) {
    saved = {};
  }
  const fromUrl = new URLSearchParams(location.search).get("theme");
  const urlTheme = ["system", "light", "dark"].includes(fromUrl) ? fromUrl : null;
  const theme = urlTheme || saved.theme || "system";
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  window.OMA_PREFS = { KEY, saved, urlTheme };
})();
