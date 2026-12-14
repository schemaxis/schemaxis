// Theme application and setting writes.

export function applyTheme(theme) {
  const dark = theme === 'dark' || (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  document.dispatchEvent(new CustomEvent('themechange', {detail: {dark}}));
}

/** Settings are this browser's own: the theme. */
export function readSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem('schemaxis.studio.settings') || '{}');
    return {theme: 'system', ...(saved && typeof saved === 'object' ? saved : {})};
  } catch {
    return {theme: 'system'};
  }
}

export function setSetting(ctx, values) {
  const settings = {...readSettings(), ...values};
  try {
    localStorage.setItem('schemaxis.studio.settings', JSON.stringify(settings));
  } catch {
    // The setting holds for this page only.
  }
  ctx.store.set({settings: {values: settings}});
  applyTheme(settings.theme);
  return settings;
}
