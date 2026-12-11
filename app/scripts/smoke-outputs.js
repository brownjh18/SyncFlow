// Dev smoke script: build a synced timeline, then open the Outputs tab.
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

  for (let attempt = 0; attempt < 120; attempt += 1) {
    await sleep(250);
    const outputs = [...document.querySelectorAll(".tabs button")].find(
      (button) => button.textContent.trim() === "Outputs",
    );
    if (outputs && !outputs.disabled) {
      outputs.click();
      break;
    }
  }
  return true;
})();
