// Dev smoke script: exclude one clip, switch to tile view, force the dark theme.
// Used with SYNCFLOW_SMOKE_FILE + SYNCFLOW_SCREENSHOT to refresh docs screenshots.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const waitFor = async (find, attempts = 160) => {
    for (let index = 0; index < attempts; index += 1) {
      const value = find();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };

  await waitFor(() => document.querySelector(".view-switch"));

  // Start from list view, whatever layout was remembered last time.
  const list = [...document.querySelectorAll(".view-switch button")].find((button) =>
    button.textContent.includes("List"),
  );
  if (list) list.click();
  await waitFor(() => document.querySelector(".clip-table tbody tr"));
  await sleep(800);

  if (document.documentElement.dataset.theme !== "dark") {
    document.querySelector(".theme-toggle")?.click();
    await sleep(300);
  }

  const secondRow = () => document.querySelectorAll(".clip-table tbody tr")[1];
  const toggleSecond = () => {
    const boxes = [...document.querySelectorAll(".clip-table tbody .col-check input")];
    if (boxes[1]) boxes[1].click();
  };

  // Leave the second clip out so the exclusion state is visible.
  toggleSecond();
  await sleep(500);
  if (secondRow() && !secondRow().classList.contains("row-excluded")) {
    toggleSecond();
    await sleep(300);
  }

  const tiles = [...document.querySelectorAll(".view-switch button")].find((button) =>
    button.textContent.includes("Tiles"),
  );
  if (tiles) tiles.click();
  await sleep(700);

  return true;
})();
