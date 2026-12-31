document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
  toggle.addEventListener("click", () => {
    const password = toggle.parentElement.querySelector("input");
    const visible = password.type === "password";
    password.type = visible ? "text" : "password";
    toggle.setAttribute("aria-pressed", String(visible));
    toggle.setAttribute("aria-label", visible ? "Hide password" : "Show password");
    toggle.querySelector("span").textContent = visible ? "Hide" : "Show";
  });
});

document.querySelectorAll("[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

const menuToggle = document.querySelector("[data-nav-toggle]");
const mobileNav = document.querySelector("[data-mobile-nav]");

if (menuToggle && mobileNav) {
  const closeMenu = () => {
    menuToggle.setAttribute("aria-expanded", "false");
    menuToggle.setAttribute("aria-label", "Open navigation menu");
    mobileNav.hidden = true;
  };

  menuToggle.addEventListener("click", () => {
    const expanded = menuToggle.getAttribute("aria-expanded") === "true";
    menuToggle.setAttribute("aria-expanded", String(!expanded));
    menuToggle.setAttribute("aria-label", expanded ? "Open navigation menu" : "Close navigation menu");
    mobileNav.hidden = expanded;
  });

  mobileNav.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", closeMenu);
  });
}

const photoInputs = document.querySelectorAll("[data-photo-input]");
const photoPreview = document.querySelector("[data-photo-preview]");

if (photoInputs.length && photoPreview) {
  const photoError = document.querySelector("[data-photo-error]");
  const photoImage = document.querySelector("[data-photo-image]");
  let previewUrl = null;

  const clearPreview = () => {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    photoImage.removeAttribute("src");
    photoPreview.hidden = true;
  };

  photoInputs.forEach((input) => {
    input.addEventListener("change", () => {
      const file = input.files[0];
      if (!file) return;

      photoInputs.forEach((otherInput) => {
        if (otherInput !== input) otherInput.value = "";
      });
      photoError.hidden = true;
      photoError.textContent = "";

      if (file.size > 5 * 1024 * 1024) {
        input.value = "";
        clearPreview();
        photoError.textContent = "Photo must be 5 MB or smaller.";
        photoError.hidden = false;
        return;
      }

      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
        input.value = "";
        clearPreview();
        photoError.textContent = "Choose a JPEG, PNG, or WebP photo.";
        photoError.hidden = false;
        return;
      }

      clearPreview();
      previewUrl = URL.createObjectURL(file);
      photoImage.src = previewUrl;
      photoPreview.hidden = false;
      document.querySelector("[data-photo-name]").textContent = file.name;
      document.querySelector("[data-photo-size]").textContent = `${(file.size / (1024 * 1024)).toFixed(2)} MB`;
    });
  });

  document.querySelector("[data-photo-clear]").addEventListener("click", () => {
    photoInputs.forEach((input) => {
      input.value = "";
    });
    photoError.hidden = true;
    photoError.textContent = "";
    clearPreview();
  });
}
