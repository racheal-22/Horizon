const guidancePanel = document.querySelector("#parentCareerGuidance[data-url]");

if (guidancePanel) {
  const deadline = Date.now() + 300_000;
  let delay = 2000;

  async function refreshGuidance() {
    try {
      const response = await fetch(guidancePanel.dataset.url, { cache: "no-store" });
      if (response.status === 200) {
        guidancePanel.innerHTML = await response.text();
        return;
      }
      if (response.status === 202 && Date.now() < deadline) {
        delay = Math.min(delay * 2, 10000);
        setTimeout(refreshGuidance, delay);
      }
    } catch {
      if (Date.now() < deadline) {
        setTimeout(refreshGuidance, delay);
      }
    }
  }

  setTimeout(refreshGuidance, delay);
}
