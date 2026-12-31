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
  const allowedExtension = /\.(aif|aiff|flac|mp3|oga|ogg|wav)$/i;
  let previewUrl = null;
  let audioContext = null;
  let microphoneSource = null;
  let sampleProcessor = null;
  let mutedOutput = null;
  let microphoneStream = null;
  let recordingSamples = [];
  let totalSamples = 0;
  let recordingTimer = null;
  let recordingStopTimer = null;
  let recordingStartedAt = 0;
  let recordingFailed = false;
  let isRecording = false;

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

  const encodeWav = (samples, sampleRate, sampleCount) => {
    const buffer = new ArrayBuffer(44 + sampleCount * 2);
    const view = new DataView(buffer);
    const writeText = (offset, text) => {
      for (let index = 0; index < text.length; index += 1) {
        view.setUint8(offset + index, text.charCodeAt(index));
      }
    };
    writeText(0, "RIFF");
    view.setUint32(4, 36 + sampleCount * 2, true);
    writeText(8, "WAVE");
    writeText(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeText(36, "data");
    view.setUint32(40, sampleCount * 2, true);
    let offset = 44;
    samples.forEach((chunk) => {
      chunk.forEach((value) => {
        const clamped = Math.max(-1, Math.min(1, value));
        view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
        offset += 2;
      });
    });
    return new Blob([buffer], { type: "audio/wav" });
  };

  const stopRecording = () => {
    if (!isRecording) return;
    isRecording = false;
    if (recordingTimer) {
      window.clearInterval(recordingTimer);
      recordingTimer = null;
    }
    if (recordingStopTimer) {
      window.clearTimeout(recordingStopTimer);
      recordingStopTimer = null;
    }
    if (sampleProcessor) {
      sampleProcessor.onaudioprocess = null;
      sampleProcessor.disconnect();
      sampleProcessor = null;
    }
    if (microphoneSource) {
      microphoneSource.disconnect();
      microphoneSource = null;
    }
    if (mutedOutput) {
      mutedOutput.disconnect();
      mutedOutput = null;
    }
    releaseMicrophone();
    const sampleRate = audioContext ? audioContext.sampleRate : 0;
    if (audioContext) {
      audioContext.close().catch(() => {});
      audioContext = null;
    }
    recordButton.hidden = false;
    recordButton.disabled = false;
    stopButton.hidden = true;
    audioTimer.hidden = true;
    if (recordingFailed || !totalSamples || !sampleRate) {
      if (!recordingFailed) setError("No sound was recorded. Please try again.");
      audioStatus.textContent = "Recording not saved.";
      return;
    }

    const blob = encodeWav(recordingSamples, sampleRate, totalSamples);
    if (blob.size > maxBytes) {
      setError("Audio must be 10 MB or smaller. Please record a shorter sound.");
      audioStatus.textContent = "Recording not saved.";
      return;
    }
    const recordedFile = new File([blob], `bird-recording-${Date.now()}.wav`, { type: "audio/wav" });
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
  };

  uploadInput.addEventListener("change", () => {
    const file = uploadInput.files[0];
    if (!file) return;

    recordedInput.value = "";
    clearPreview();
    setError("");
    if (!allowedExtension.test(file.name)) {
      clearAudioInputs();
      setError("Choose a WAV, MP3, OGG, FLAC or AIFF audio file.");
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

  recordButton.addEventListener("click", async () => {
    setError("");
    if (!window.isSecureContext && !["localhost", "127.0.0.1", "::1"].includes(window.location.hostname)) {
      setError("Microphone recording requires a secure connection (HTTPS). You can still upload an audio file.");
      return;
    }
    const AudioContextConstructor = window.AudioContext || window.webkitAudioContext;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !AudioContextConstructor) {
      setError("This browser does not support microphone recording. You can still upload an audio file.");
      return;
    }

    clearAudioInputs();
    recordButton.disabled = true;
    audioStatus.textContent = "Waiting for microphone permission…";
    try {
      microphoneStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      audioContext = new AudioContextConstructor();
      await audioContext.resume();
      microphoneSource = audioContext.createMediaStreamSource(microphoneStream);
      sampleProcessor = audioContext.createScriptProcessor(4096, 1, 1);
      mutedOutput = audioContext.createGain();
      mutedOutput.gain.value = 0;
      recordingSamples = [];
      totalSamples = 0;
      recordingFailed = false;
      isRecording = true;
      sampleProcessor.onaudioprocess = (event) => {
        if (!isRecording) return;
        const samples = new Float32Array(event.inputBuffer.getChannelData(0));
        recordingSamples.push(samples);
        totalSamples += samples.length;
      };
      microphoneSource.connect(sampleProcessor);
      sampleProcessor.connect(mutedOutput);
      mutedOutput.connect(audioContext.destination);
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
      if (audioContext) {
        audioContext.close().catch(() => {});
        audioContext = null;
      }
      recordButton.disabled = false;
      audioStatus.textContent = "Recording not started.";
      setError(recordingErrorMessage(error));
    }
  });

  stopButton.addEventListener("click", stopRecording);
  window.addEventListener("pagehide", () => {
    if (recordingTimer) window.clearInterval(recordingTimer);
    if (recordingStopTimer) window.clearTimeout(recordingStopTimer);
    if (isRecording) stopRecording();
  });
}

document.querySelectorAll("[data-location-control]").forEach((locationControl) => {
  const requestButton = locationControl.querySelector("[data-location-request]");
  const status = locationControl.querySelector("[data-location-status]");
  const latitudeInput = locationControl.querySelector('[name="latitude"]');
  const longitudeInput = locationControl.querySelector('[name="longitude"]');
  if (!requestButton || !status || !latitudeInput || !longitudeInput) return;

  requestButton.addEventListener("click", () => {
    if (!navigator.geolocation) {
      status.textContent = "Location is unavailable in this browser. Enter coordinates manually.";
      return;
    }

    requestButton.disabled = true;
    status.textContent = "Waiting for location permission…";
    try {
      navigator.geolocation.getCurrentPosition(
        (position) => {
          latitudeInput.value = position.coords.latitude.toFixed(6);
          longitudeInput.value = position.coords.longitude.toFixed(6);
          status.textContent =
            locationControl.dataset.locationSuccessMessage ||
            "Location added. You can adjust the coordinates before continuing.";
          requestButton.disabled = false;
        },
        (error) => {
          if (error.code === 1) {
            status.textContent = "Location permission was denied. Enter coordinates manually.";
          } else if (error.code === 3) {
            status.textContent = "Location request timed out. Try again or enter coordinates manually.";
          } else {
            status.textContent = "Location could not be determined. Enter coordinates manually.";
          }
          requestButton.disabled = false;
        },
        { enableHighAccuracy: false, maximumAge: 0, timeout: 10000 },
      );
    } catch (_error) {
      status.textContent = "Location could not be accessed. Enter coordinates manually.";
      requestButton.disabled = false;
    }
  });
});
