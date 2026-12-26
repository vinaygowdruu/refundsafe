// Shows new steps as they happen, but never while someone is filling in a form.
if (document.body.dataset.live) {
  setInterval(() => {
    const typed = [...document.querySelectorAll("main input:not([type=hidden])")].some((i) => i.value);
    const busy = document.activeElement && document.activeElement.matches("input, button");
    if (!typed && !busy && !document.hidden) location.reload();
  }, 3000);
}
