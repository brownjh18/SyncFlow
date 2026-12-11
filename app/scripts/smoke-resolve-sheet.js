// Dev smoke script: build a synced timeline, open Outputs, then open the
// "Send to DaVinci Resolve" sheet. Used to capture docs/screenshot-resolve.png.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const waitFor = async (find, attempts = 240) => {
    for (let index = 0; index < attempts; index += 1) {
      const value = find();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };

  await waitFor(() => document.querySelector(".view-switch"));

  // The remembered clip layout can be tiles; the build button does not care.
  if (document.documentElement.dataset.theme !== "light") {
    document.querySelector(".theme-toggle")?.click();
    await sleep(300);
  }

  const build = await waitFor(() => {
    const button = document.querySelector(".build");
    return button && !button.disabled ? button : null;
  });

  const sync = [...document.querySelectorAll(".segmented button")].find((button) =>
    button.textContent.includes("Sync by waveform"),
  );
  if (sync) sync.click();
  await sleep(350);
  if (build) build.click();

  const outputs = await waitFor(() => {
    const button = [...document.querySelectorAll(".tabs button")].find(
      (entry) => entry.textContent.trim() === "Outputs",
    );
    return button && !button.disabled ? button : null;
  });
  if (outputs) outputs.click();

  const send = await waitFor(() =>
    [...document.querySelectorAll(".actions button")].find((button) =>
      button.textContent.includes("Send to Resolve"),
    ),
  );
  if (send) send.click();
  await sleep(900);

  return true;
})();
