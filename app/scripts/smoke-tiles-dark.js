// Dev smoke script: exclude one clip, switch to tile view, force the dark theme.
// Used with SYNCFLOW_SMOKE_FILE + SYNCFLOW_SCREENSHOT to refresh docs screenshots.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  for (let attempt = 0; attempt < 160; attempt += 1) {
    if (document.querySelector(".clip-table tbody tr")) break;
    await sleep(250);
  }

  if (document.documentElement.dataset.theme !== "dark") {
    document.querySelector(".theme-toggle")?.click();
    await sleep(250);
  }

  // Leave the second clip out so the exclusion state is visible.
  const boxes = [...document.querySelectorAll(".clip-table tbody .col-check input")];
  if (boxes[1]) boxes[1].click();
  await sleep(250);

  const tiles = [...document.querySelectorAll(".view-switch button")].find((button) =>
    button.textContent.includes("Tiles"),
  );
  if (tiles) tiles.click();
  await sleep(600);

  return true;
})();
