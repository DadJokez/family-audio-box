(() => {
  "use strict";

  const formatTime = (seconds) => {
    if (!Number.isFinite(seconds) || seconds < 0) return "--:--";
    const rounded = Math.floor(seconds);
    const hours = Math.floor(rounded / 3600);
    const minutes = Math.floor((rounded % 3600) / 60);
    const remainder = rounded % 60;
    return hours > 0
      ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`
      : `${minutes}:${String(remainder).padStart(2, "0")}`;
  };

  const bindText = (name, value) => {
    document.querySelectorAll(`[data-bind="${name}"]`).forEach((node) => {
      node.textContent = value;
    });
  };

  const shelf = document.querySelector("[data-shelf]");
  const cards = document.querySelectorAll("[data-card]");
  const removeCard = document.querySelector("[data-remove-card]");
  const cardError = document.querySelector("[data-card-error]");
  const controlError = document.querySelector("[data-control-error]");
  const mute = document.querySelector('[data-action="mute"]');
  const sleepForm = document.querySelector("[data-sleep-form]");
  const showMute = (volume) => {
    mute.dataset.muted = String(volume === 0);
    mute.textContent = volume === 0 ? "Unmute" : "Mute";
  };
  const reportError = (element, message) => {
    element.textContent = message;
    element.hidden = false;
  };

  const updateShelf = (playback, uid) => {
    const reader = shelf.querySelector("[data-reader]");
    const chapter = shelf.querySelector("[data-chapter]");
    for (const card of cards) {
      const placed = uid === card.dataset.card;
      card.setAttribute("aria-pressed", String(placed));
      card.dataset.actionOnTap = placed && playback.playing ? "pause" : "play";
      card.querySelector("[data-card-action]").textContent = !placed ? "Play"
        : playback.playing ? "Pause" : playback.completed ? "Replay" : "Resume";
    }
    const placedCard = shelf.querySelector('[aria-pressed="true"] strong');
    reader.textContent = uid ? (placedCard?.textContent || "Unassigned card") : "No card in place";
    chapter.textContent = playback.title
      ? [playback.state_label, "Chapter " + playback.track_number + " of " + playback.track_count,
         playback.track_title].join(" · ")
      : "";
    removeCard.disabled = !uid;
  };

  const updateDock = (playback) => {
    const artwork = document.querySelector("[data-artwork-wrap]");
    if (artwork.dataset.cover !== (playback.artwork_url || playback.title || "")) {
      artwork.dataset.cover = playback.artwork_url || playback.title || "";
      if (playback.artwork_url) {
        const image = new Image();
        image.alt = "";
        image.src = playback.artwork_url;
        artwork.replaceChildren(image);
      } else {
        artwork.textContent = (playback.title || "F")[0];
      }
    }
    document.querySelectorAll("[data-action]:not([data-action=mute])").forEach((button) => {
      button.disabled = !playback.title;
    });
  };

  let sleepEnd = 0;
  let fadeSeconds = 0;
  const showTimer = () => {
    const seconds = Math.max(0, Math.ceil((sleepEnd - performance.now()) / 1000));
    document.querySelectorAll("[data-countdown]").forEach((node) => {
      node.textContent = seconds ? formatTime(seconds) : "";
    });
    const fading = seconds > 0 && seconds <= fadeSeconds;
    sleepForm.querySelector("[data-sleep-phase]").textContent = fading ? "Fading out" : "Time left";
    sleepForm.querySelector("[data-sleep-status]").hidden = !seconds;
    sleepForm.querySelector("[data-cancel-sleep]").hidden = !seconds;
    sleepForm.querySelector("[type=submit]").textContent = seconds ? "Restart timer" : "Start timer";
    const trigger = document.querySelector(".sleep-control");
    trigger.classList.toggle("running", seconds > 0);
    trigger.querySelector("[data-sleep-label]").textContent = fading ? "Fading out" : "Sleep timer";
  };

  const updateStatus = (payload) => {
    const playback = payload.playback || {};
    const nfc = payload.nfc || {};
    bindText("title", playback.title || "Nothing playing");
    bindText("track_title", playback.track_title || (shelf ? "Choose a card above" : "Place a known tag on the box"));
    if (shelf) updateShelf(playback, nfc.uid);
    updateDock(playback);
    bindText("play_label", playback.playing ? "Pause" : "Play");
    bindText("state_label", playback.state_label || "Ready");
    bindText("volume_limit", playback.volume_limit ?? 100);
    if (!volumeTimer) showMute(playback.volume);
    if (sleepForm) {
      sleepEnd = playback.sleep_remaining ? performance.now() + playback.sleep_remaining * 1000 : 0;
      fadeSeconds = playback.fade_seconds || 0;
      if (playback.sleep_minutes && !sleepForm.closest("dialog").open) {
        const minutes = sleepForm.elements.namedItem("minutes");
        minutes.value = playback.sleep_minutes;
        minutes.dispatchEvent(new Event("input"));
        sleepForm.elements.namedItem("fade").checked = fadeSeconds > 0;
      }
      showTimer();
    }
    bindText("track_number", playback.track_number || "—");
    bindText("track_count", playback.track_count ?? 0);
    if (!volumeTimer) bindText("volume", Math.round(playback.volume ?? 50));
    bindText("position_label", formatTime(playback.position_seconds ?? 0));
    bindText("duration_label", formatTime(playback.duration_seconds));
    bindText("resume_label", playback.resume_label || "No position yet");
    bindText("nfc_uid", nfc.uid || "Waiting for a tag");
    if (nfc.last_unknown_uid) bindText("last_unknown_uid", nfc.last_unknown_uid);
    const unknownCard = document.querySelector("[data-unknown-card]");
    if (
      unknownCard &&
      nfc.last_unknown_uid &&
      unknownCard.dataset.currentUnknown !== nfc.last_unknown_uid
    ) {
      window.location.reload();
      return;
    }

    const duration = playback.duration_seconds || 0;
    const position = playback.position_seconds || 0;
    const percent = duration > 0 ? Math.min(100, Math.max(0, (position / duration) * 100)) : 0;
    document.querySelectorAll("[data-progress-bar]").forEach((node) => {
      node.style.width = `${percent}%`;
    });
    document.querySelectorAll("[data-volume]").forEach((node) => {
      node.max = playback.volume_limit ?? 100;
      if (!volumeTimer) node.value = playback.volume ?? 50;
    });
  };

  let requestInFlight = false;
  let volumeTimer;
  let volumeRequest = Promise.resolve();
  let pendingVolume;
  let revision = 0;
  const refreshStatus = async () => {
    if (requestInFlight || document.hidden || shelf?.ariaBusy === "true") return;
    const requested = revision;
    requestInFlight = true;
    try {
      const response = await fetch("/api/status", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error();
      const payload = await response.json();
      if (requested === revision) updateStatus(payload);
    } catch (_) {
      if (shelf) shelf.querySelector("[data-reader]").textContent = "Waiting for FamilyBox…";
    } finally {
      requestInFlight = false;
    }
  };

  if (shelf) {
    let pending;
    const applyCard = async (card) => {
      const uid = card?.dataset.card || null;
      const action = card?.dataset.actionOnTap || "play";
      const response = await fetch(uid ? "/api/dev/nfc" : "/api/dev/nfc/remove", {
        method: "POST",
        body: uid ? new URLSearchParams({uid, action}) : null,
      });
      if (!response.ok) throw new Error();
      const expected = await response.json();
      // The simulated reader uses the same debounce interval as physical tags.
      for (let attempt = 0; attempt < 30; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 100));
        const status = await fetch("/api/status");
        if (!status.ok) continue;
        const state = await status.json();
        if (state.nfc.uid !== uid) continue;
        if (uid && state.playback.content_id !== card.dataset.contentId) continue;
        if (state.playback.playing === (expected.action === "play")) {
          updateStatus(state);
          return;
        }
      }
      throw new Error();
    };
    const selectCard = async (card) => {
      pending = card;
      if (shelf.ariaBusy === "true") return;
      shelf.ariaBusy = "true";
      revision++;
      try {
        // Finish the current read, then honor the latest tap made while waiting.
        while (pending !== undefined) {
          const selected = pending;
          pending = undefined;
          cardError.hidden = true;
          try {
            await applyCard(selected);
          } catch (_) {
            reportError(cardError, "The card didn’t respond. Check that FamilyBox is running and try again.");
          }
        }
      } finally {
        shelf.ariaBusy = "false";
      }
    };
    cards.forEach((card) => card.addEventListener("click", () => selectCard(card)));
    removeCard.addEventListener("click", () => selectCard(null));
  }

  document.querySelectorAll("[data-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      revision++;
      // Capture the displayed intent even if a knob or another tab just changed it.
      const action = button === mute && mute.dataset.muted === "true" ? "unmute" : button.dataset.action;
      button.disabled = true;
      try {
        if (button === mute) {
          // Apply a final slider change before muting so unmute restores it.
          if (pendingVolume) {
            window.clearTimeout(volumeTimer);
            pendingVolume();
          }
          await volumeRequest;
        }
        const response = await fetch(`/api/controls/${action}`, { method: "POST" });
        if (!response.ok) throw new Error();
        updateStatus(await response.json());
        controlError.hidden = true;
      } catch (_) {
        reportError(controlError, "Playback didn’t respond. Try again.");
      } finally {
        button.disabled = false;
      }
    });
  });

  document.querySelectorAll("[data-volume]").forEach((slider) => {
    slider.addEventListener("input", () => {
      revision++;
      bindText("volume", slider.value);
      showMute(Number(slider.value));
      window.clearTimeout(volumeTimer);
      pendingVolume = async () => {
        pendingVolume = null;
        const data = new FormData();
        data.set("volume", slider.value);
        try {
          volumeRequest = volumeRequest.then(() =>
            fetch("/api/volume", { method: "POST", body: data })).catch(() => null);
          const response = await volumeRequest;
          if (!response?.ok) throw new Error();
          const state = await response.json();
          if (timer !== volumeTimer) return;
          volumeTimer = null;
          updateStatus(state);
          controlError.hidden = true;
        } catch (_) {
          if (timer !== volumeTimer) return;
          volumeTimer = null;
          reportError(controlError, "Volume didn’t change. Try again.");
          await refreshStatus();
        }
      };
      const timer = window.setTimeout(pendingVolume, 120);
      volumeTimer = timer;
    });
  });

  if (sleepForm) {
    const minutes = sleepForm.elements.namedItem("minutes");
    const presets = sleepForm.querySelectorAll("[data-minutes]");
    const markPreset = () => presets.forEach((choice) => {
      choice.setAttribute("aria-pressed", String(minutes.value === choice.dataset.minutes));
    });
    minutes.addEventListener("input", markPreset);
    presets.forEach((choice) => choice.addEventListener("click", () => {
      minutes.value = choice.dataset.minutes;
      markPreset();
    }));
    const setTimer = async (cancel) => {
      if (sleepForm.ariaBusy === "true") return;
      sleepForm.ariaBusy = "true";
      const error = sleepForm.querySelector("[data-sleep-error]");
      error.hidden = true;
      const data = new FormData(sleepForm);
      if (cancel) data.set("minutes", "0");
      revision++;
      try {
        const response = await fetch("/api/sleep-timer", {method: "POST", body: data});
        if (!response.ok) throw new Error();
        updateStatus(await response.json());
        sleepForm.closest("dialog").close();
      } catch (_) {
        reportError(error, "The timer didn’t respond. Try again.");
        await refreshStatus();
      } finally {
        sleepForm.ariaBusy = "false";
      }
    };
    sleepForm.addEventListener("submit", (event) => {
      event.preventDefault();
      setTimer(false);
    });
    sleepForm.querySelector("[data-cancel-sleep]").addEventListener("click", () => setTimer(true));
    window.setInterval(() => {
      if (sleepEnd && !document.hidden) showTimer();
    }, 1000);
  }

  document.querySelectorAll("[data-dialog-open]").forEach((button) => {
    button.addEventListener("click", () => document.getElementById(button.dataset.dialogOpen)?.showModal());
  });
  document.querySelectorAll("[data-dialog-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  const restoreForm = document.querySelector("[data-restore-form]");
  if (restoreForm) {
    const submit = restoreForm.querySelector("[type=submit]");
    restoreForm.addEventListener("submit", () => {
      submit.disabled = true;
      submit.textContent = "Importing…";
    });
    window.addEventListener("pageshow", () => {
      submit.disabled = false;
      submit.textContent = "Import backup";
    });
  }

  const devForm = document.querySelector("[data-dev-nfc]");
  if (devForm) {
    const tagError = document.querySelector("[data-tag-error]");
    const simulate = async (remove) => {
      tagError.hidden = true;
      try {
        const response = await fetch(remove ? "/api/dev/nfc/remove" : "/api/dev/nfc", {
          method: "POST", body: remove ? null : new FormData(devForm),
        });
        if (response.status === 422) {
          reportError(tagError, "Enter pairs of hexadecimal digits, like 04:A1:B2:C3.");
          return;
        }
        if (!response.ok) throw new Error();
        await refreshStatus();
      } catch (_) {
        reportError(tagError, "The reader didn’t respond. Try again.");
      }
    };
    devForm.addEventListener("submit", (event) => {
      event.preventDefault();
      simulate(false);
    });
    devForm.querySelector("[data-dev-remove]")?.addEventListener("click", () => simulate(true));
  }

  document.addEventListener("visibilitychange", refreshStatus);
  refreshStatus();
  window.setInterval(refreshStatus, 2000);
})();
