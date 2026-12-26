// Shows new steps as they happen, but never while someone is filling in a form.
if (document.body.dataset.live) {
  setInterval(() => {
    const typed = [...document.querySelectorAll("main input:not([type=hidden]), main textarea, main select")].some((i) => i.value);
    const busy = document.activeElement && document.activeElement.matches("input, button, textarea, select");
    if (!typed && !busy && !document.hidden) location.reload();
  }, 3000);
}

// Says what is happening while the model reads, and stops a second click.
for (const form of document.querySelectorAll("form[data-wait]")) {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button");
    button.disabled = true;
    button.textContent = form.dataset.wait;
  });
}
