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

const audioRecorder = document.querySelector("[data-audio-recorder]");

if (audioRecorder) {
  const uploadInput = audioRecorder.querySelector('[data-audio-input="upload"]');
  const recordedInput = audioRecorder.querySelector('[data-audio-input="recorded"]');
  const recordButton = audioRecorder.querySelector("[data-audio-record]");
  const stopButton = audioRecorder.querySelector("[data-audio-stop]");
  const audioStatus = audioRecorder.querySelector("[data-audio-status]");
  const audioError = audioRecorder.querySelector("[data-audio-error]");
  const audioTimer = audioRecorder.querySelector("[data-audio-timer]");
  const audioPreview = audioRecorder.querySelector("[data-audio-preview]");
  const audioPlayer = audioRecorder.querySelector("[data-audio-player]");
  const audioName = audioRecorder.querySelector("[data-audio-name]");
  const audioSize = audioRecorder.querySelector("[data-audio-size]");
  const maxSeconds = Number(audioRecorder.dataset.maxSeconds);
  const maxBytes = Number(audioRecorder.dataset.maxBytes);
  const allowedExtension = /\.(aac|flac|m4a|mp3|oga|ogg|wav|webm)$/i;
  let previewUrl = null;
  let mediaRecorder = null;
  let microphoneStream = null;
  let recordingChunks = [];
  let recordingTimer = null;
  let recordingStopTimer = null;
  let recordingStartedAt = 0;
  let recordingFailed = false;

  const formatTime = (seconds) => {
    const minutes = Math.floor(seconds / 60);
    const remainder = String(seconds % 60).padStart(2, "0");
    return `${minutes}:${remainder}`;
  };

  const setError = (message) => {
    audioError.textContent = message;
    audioError.hidden = !message;
  };

  const clearPreview = () => {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    audioPlayer.pause();
    audioPlayer.removeAttribute("src");
    audioPlayer.load();
    audioPreview.hidden = true;
    audioName.textContent = "";
    audioSize.textContent = "";
  };

  const clearAudioInputs = () => {
    uploadInput.value = "";
    recordedInput.value = "";
    clearPreview();
  };

  const showPreview = (file) => {
    clearPreview();
    previewUrl = URL.createObjectURL(file);
    audioPlayer.src = previewUrl;
    audioName.textContent = file.name;
    audioSize.textContent = `${(file.size / (1024 * 1024)).toFixed(2)} MB`;
    audioPreview.hidden = false;
  };

  const releaseMicrophone = () => {
    if (microphoneStream) {
      microphoneStream.getTracks().forEach((track) => track.stop());
      microphoneStream = null;
    }
  };

  const stopRecording = () => {
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
      mediaRecorder.stop();
    }
  };

  uploadInput.addEventListener("change", () => {
    const file = uploadInput.files[0];
    if (!file) return;

    recordedInput.value = "";
    clearPreview();
    setError("");
    if (!allowedExtension.test(file.name)) {
      clearAudioInputs();
      setError("Choose a supported audio file.");
      return;
    }
    if (file.size > maxBytes) {
      clearAudioInputs();
      setError("Audio must be 10 MB or smaller.");
      return;
    }
    showPreview(file);
    audioStatus.textContent = "Audio ready to save. Use playback to check it first.";
  });

  audioPlayer.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(audioPlayer.duration) && audioPlayer.duration > maxSeconds) {
      clearAudioInputs();
      setError(`Audio must be ${maxSeconds} seconds or shorter.`);
      audioStatus.textContent = "Audio not saved.";
    }
  });

  audioPlayer.addEventListener("error", () => {
    if (!audioPreview.hidden) {
      clearAudioInputs();
      setError("This audio file could not be played. Choose a valid supported recording.");
      audioStatus.textContent = "Audio not saved.";
    }
  });

  audioRecorder.querySelector("[data-audio-clear]").addEventListener("click", () => {
    clearAudioInputs();
    setError("");
    audioTimer.hidden = true;
    audioStatus.textContent = "Recording requires microphone permission. You can also choose an audio file.";
  });

  const recordingErrorMessage = (error) => {
    if (error && (error.name === "NotAllowedError" || error.name === "PermissionDeniedError")) {
      return "Microphone permission was denied. Allow microphone access in your browser settings and try again.";
    }
    if (error && error.name === "NotFoundError") {
      return "No microphone was found. Connect a microphone or choose an audio file.";
    }
    if (error && error.name === "NotReadableError") {
      return "The microphone is busy or unavailable. Check your device and try again.";
    }
    return "The microphone could not be started. Check browser permissions or choose an audio file.";
  };

  const fileExtensionForType = (type) => {
    if (type.includes("ogg")) return "ogg";
    if (type.includes("mp4")) return "m4a";
    if (type.includes("aac")) return "aac";
    return "webm";
  };

  recordButton.addEventListener("click", async () => {
    setError("");
    if (!window.isSecureContext && !["localhost", "127.0.0.1", "::1"].includes(window.location.hostname)) {
      setError("Microphone recording requires a secure connection (HTTPS). You can still upload an audio file.");
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      setError("This browser does not support microphone recording. You can still upload an audio file.");
      return;
    }

    clearAudioInputs();
    recordButton.disabled = true;
    audioStatus.textContent = "Waiting for microphone permission…";
    try {
      microphoneStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const preferredTypes = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"];
      const supportedType = typeof MediaRecorder.isTypeSupported === "function"
        ? preferredTypes.find((type) => MediaRecorder.isTypeSupported(type))
        : "";
      mediaRecorder = supportedType
        ? new MediaRecorder(microphoneStream, { mimeType: supportedType })
        : new MediaRecorder(microphoneStream);
      recordingChunks = [];
      recordingFailed = false;
      mediaRecorder.addEventListener("dataavailable", (event) => {
        if (event.data.size) recordingChunks.push(event.data);
      });
      mediaRecorder.addEventListener("error", () => {
        recordingFailed = true;
        setError("The recording stopped unexpectedly. Please try again.");
        stopRecording();
      });
      mediaRecorder.addEventListener("stop", () => {
        if (recordingTimer) {
          window.clearInterval(recordingTimer);
          recordingTimer = null;
        }
        if (recordingStopTimer) {
          window.clearTimeout(recordingStopTimer);
          recordingStopTimer = null;
        }
        releaseMicrophone();
        recordButton.hidden = false;
        recordButton.disabled = false;
        stopButton.hidden = true;
        audioTimer.hidden = true;
        if (recordingFailed || !recordingChunks.length) {
          if (!recordingFailed) setError("No sound was recorded. Please try again.");
          audioStatus.textContent = "Recording not saved.";
          return;
        }

        const type = mediaRecorder.mimeType || recordingChunks[0].type || "audio/webm";
        const blob = new Blob(recordingChunks, { type });
        if (blob.size > maxBytes) {
          setError("Audio must be 10 MB or smaller. Please record a shorter sound.");
          audioStatus.textContent = "Recording not saved.";
          return;
        }
        const extension = fileExtensionForType(type.toLowerCase());
        const recordedFile = new File([blob], `bird-recording-${Date.now()}.${extension}`, { type });
        try {
          const transfer = new DataTransfer();
          transfer.items.add(recordedFile);
          recordedInput.files = transfer.files;
        } catch (_error) {
          setError("This browser could not attach the recording. Please choose an audio file instead.");
          audioStatus.textContent = "Recording not saved.";
          return;
        }
        showPreview(recordedFile);
        audioStatus.textContent = "Recording ready to save. Use playback to check it first.";
      });
      mediaRecorder.start(250);
      recordingStartedAt = Date.now();
      recordButton.hidden = true;
      stopButton.hidden = false;
      audioTimer.hidden = false;
      audioStatus.textContent = "Recording…";
      const updateTimer = () => {
        const elapsed = Math.floor((Date.now() - recordingStartedAt) / 1000);
        audioTimer.textContent = `Recording ${formatTime(Math.min(elapsed, maxSeconds))} / ${formatTime(maxSeconds)}`;
        if (elapsed >= maxSeconds) stopRecording();
      };
      updateTimer();
      recordingTimer = window.setInterval(updateTimer, 250);
      recordingStopTimer = window.setTimeout(stopRecording, maxSeconds * 1000);
    } catch (error) {
      releaseMicrophone();
      recordButton.disabled = false;
      audioStatus.textContent = "Recording not started.";
      setError(recordingErrorMessage(error));
    }
  });

  stopButton.addEventListener("click", stopRecording);
  window.addEventListener("pagehide", () => {
    if (recordingTimer) window.clearInterval(recordingTimer);
    if (recordingStopTimer) window.clearTimeout(recordingStopTimer);
    if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
    releaseMicrophone();
  });
}
