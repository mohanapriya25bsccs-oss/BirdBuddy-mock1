const installButtons = document.querySelectorAll("[data-install-app]");
let installPrompt = null;

if ("serviceWorker" in navigator && window.isSecureContext) {
  const registrationScript = document.querySelector("[data-service-worker-url]");
  if (registrationScript) {
    navigator.serviceWorker
      .register(registrationScript.dataset.serviceWorkerUrl, { scope: "/" })
      .catch((error) => {
        console.error("BirdBuddy service worker registration failed.", error);
      });
  }
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  installButtons.forEach((button) => {
    button.hidden = false;
  });
});

installButtons.forEach((button) => {
  button.addEventListener("click", async () => {
    if (!installPrompt) return;

    try {
      await installPrompt.prompt();
      const choice = await installPrompt.userChoice;
      if (choice.outcome === "accepted") {
        installButtons.forEach((installButton) => {
          installButton.hidden = true;
        });
      }
    } catch (error) {
      console.error("BirdBuddy could not open the install prompt.", error);
    } finally {
      installPrompt = null;
    }
  });
});

window.addEventListener("appinstalled", () => {
  installButtons.forEach((button) => {
    button.hidden = true;
  });
});
