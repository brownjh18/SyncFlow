// Dev smoke script: used with SYNCFLOW_SMOKE_FILE to exercise the UI headlessly.
// Waits for the scan to finish, switches to waveform sync, then builds.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  for (let attempt = 0; attempt < 160; attempt += 1) {
    const button = document.querySelector(".build");
    if (button && !button.disabled) break;
    await sleep(250);
  }

  const sync = [...document.querySelectorAll(".segmented button")].find((button) =>
    button.textContent.includes("Sync by waveform"),
  );
  if (sync) sync.click();
  await sleep(300);

  const build = document.querySelector(".build");
  if (build) build.click();
  return true;
})();
