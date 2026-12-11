// Dev smoke script: exclude one clip, keep list view, force the light theme.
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

  if (document.documentElement.dataset.theme !== "light") {
    document.querySelector(".theme-toggle")?.click();
    await sleep(300);
  }

  const lastRow = () => {
    const rows = document.querySelectorAll(".clip-table tbody tr");
    return rows[rows.length - 1];
  };
  const toggleLast = () => {
    const boxes = [...document.querySelectorAll(".clip-table tbody .col-check input")];
    if (boxes.length > 1) boxes[boxes.length - 1].click();
  };

  // Leave the last clip out so the selection tools have something to report.
  toggleLast();
  await sleep(500);
  if (lastRow() && !lastRow().classList.contains("row-excluded")) {
    toggleLast();
    await sleep(300);
  }

  return true;
})();
