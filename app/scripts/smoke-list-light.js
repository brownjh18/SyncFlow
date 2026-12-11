// Dev smoke script: exclude one clip, keep list view, force the light theme.
// Used with SYNCFLOW_SMOKE_FILE + SYNCFLOW_SCREENSHOT to refresh docs screenshots.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  for (let attempt = 0; attempt < 160; attempt += 1) {
    if (document.querySelector(".clip-table tbody tr")) break;
    await sleep(250);
  }

  if (document.documentElement.dataset.theme !== "light") {
    document.querySelector(".theme-toggle")?.click();
    await sleep(250);
  }

  const list = [...document.querySelectorAll(".view-switch button")].find((button) =>
    button.textContent.includes("List"),
  );
  if (list) list.click();
  await sleep(250);

  // Leave the last clip out so the selection tools have something to report.
  const boxes = [...document.querySelectorAll(".clip-table tbody .col-check input")];
  if (boxes.length > 1) boxes[boxes.length - 1].click();
  await sleep(400);

  return true;
})();
