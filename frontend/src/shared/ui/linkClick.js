// A semantic link that stays in the single-page app: a plain left click navigates in place;
// modified clicks (new tab, new window, download) keep the browser's own behavior.
export function followInApp(event, navigate, path) {
  if (
    event.defaultPrevented
    || event.button !== 0
    || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
  ) return;
  event.preventDefault();
  navigate(path);
}
