(() => {
  const form = document.getElementById("search-form");
  const fileInput = document.getElementById("file-input");
  const dropZone = document.getElementById("drop-zone");
  const fileName = document.getElementById("file-name");
  const limitHint = document.getElementById("limit-hint");
  const submitButton = document.getElementById("submit-button");
  const topKInput = document.getElementById("top-k");
  const status = document.getElementById("status");
  const errorBox = document.getElementById("error");
  const noResult = document.getElementById("no-result");
  const result = document.getElementById("result");
  const resultsCount = document.getElementById("results-count");
  const queryVideo = document.getElementById("query-video");
  const matchSelector = document.getElementById("match-selector");
  const matchTypeText = document.getElementById("match-type-text");
  const matchConfidence = document.getElementById("match-confidence");
  const queryRange = document.getElementById("query-range");
  const matchedRange = document.getElementById("matched-range");
  const matchedVideo = document.getElementById("matched-video");
  const navButtons = document.querySelectorAll(".nav-button");
  const functionPanels = document.querySelectorAll(".function-panel");
  const ingestForm = document.getElementById("ingest-form");
  const ingestFile = document.getElementById("ingest-file");
  const ingestFileName = document.getElementById("ingest-file-name");
  const ingestButton = document.getElementById("ingest-button");
  const ingestDropZone = document.getElementById("ingest-drop-zone");
  const ingestStatus = document.getElementById("ingest-status");
  const ingestResult = document.getElementById("ingest-result");
  const bulkForm = document.getElementById("bulk-form");
  const bulkFile = document.getElementById("bulk-file");
  const bulkFileName = document.getElementById("bulk-file-name");
  const bulkButton = document.getElementById("bulk-button");
  const bulkDropZone = document.getElementById("bulk-drop-zone");
  const bulkStatus = document.getElementById("bulk-status");
  const bulkResult = document.getElementById("bulk-result");

  let selectedFile = null;
  let ingestSelectedFile = null;
  let bulkSelectedFile = null;
  let currentMatches = [];
  let queryObjectUrl = null;
  let maxUploadBytes = 0;

  function formatBytes(bytes) {
    if (bytes >= 1024 * 1024 * 1024) {
      return (bytes / (1024 * 1024 * 1024)).toFixed(2) + " GiB";
    }
    if (bytes >= 1024 * 1024) {
      return (bytes / (1024 * 1024)).toFixed(1) + " MiB";
    }
    if (bytes >= 1024) {
      return (bytes / 1024).toFixed(1) + " KiB";
    }
    return bytes + " B";
  }

  function formatRange(interval) {
    if (!Array.isArray(interval) || interval.length !== 2) {
      return "—";
    }
    const start = Number(interval[0]);
    const end = Number(interval[1]);
    if (!Number.isFinite(start) || !Number.isFinite(end)) {
      return "—";
    }
    return start.toFixed(2) + " s – " + end.toFixed(2) + " s";
  }

  function show(element) {
    element.hidden = false;
  }

  function hide(element) {
    element.hidden = true;
  }

  function setError(message) {
    errorBox.textContent = message;
    show(errorBox);
  }

  function clearStates() {
    hide(errorBox);
    hide(noResult);
    hide(result);
    hide(status);
    errorBox.textContent = "";
  }

  function releaseMedia() {
    queryVideo.pause();
    matchedVideo.pause();
    matchedVideo.removeAttribute("src");
    matchedVideo.load();
    matchSelector.replaceChildren();
    currentMatches = [];
    if (queryObjectUrl) {
      URL.revokeObjectURL(queryObjectUrl);
      queryObjectUrl = null;
    }
    queryVideo.removeAttribute("src");
    queryVideo.load();
  }

  function selectFile(file) {
    clearStates();
    selectedFile = file || null;
    if (!selectedFile) {
      fileName.textContent = "Ningún archivo seleccionado";
      submitButton.disabled = true;
      return;
    }
    fileName.textContent =
      selectedFile.name + " · " + formatBytes(selectedFile.size);
    submitButton.disabled = false;
    if (maxUploadBytes > 0 && selectedFile.size > maxUploadBytes) {
      selectedFile = null;
      submitButton.disabled = true;
      setError(
        "El archivo ocupa " +
          formatBytes(file.size) +
          " y supera el máximo de " +
          formatBytes(maxUploadBytes) +
          "."
      );
    }
  }

  function describeDetail(payload, fallback) {
    if (!payload) {
      return fallback;
    }
    const detail = payload.detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (detail && typeof detail === "object") {
      return detail.message || JSON.stringify(detail);
    }
    return fallback;
  }

  function showResults(matches, file) {
    releaseMedia();
    queryObjectUrl = URL.createObjectURL(file);
    queryVideo.src = queryObjectUrl;
    resultsCount.textContent =
      matches.length + (matches.length === 1 ? " resultado" : " resultados");
    currentMatches = matches;
    matches.forEach((match, index) => {
      const value = Number(match.similarity_percentage);
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent =
        "Resultado " +
        (index + 1) +
        " · " +
        (Number.isFinite(value) ? value.toFixed(2) + " %" : "—") +
        " · " +
        match.video_id;
      matchSelector.append(option);
    });
    matchSelector.value = "0";
    renderSelectedMatch();
    show(result);
    result.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderSelectedMatch() {
    const index = Number(matchSelector.value);
    const match = currentMatches[index];
    if (!match) {
      return;
    }

    const labels = {
      exact_duplicate: "Duplicado exacto",
      visual_duplicate: "Duplicado visual",
      partial_match: "Coincidencia parcial",
      probable_match: "Coincidencia probable",
    };
    const value = Number(match.similarity_percentage);
    matchTypeText.textContent = labels[match.match_type] || "Similar";
    matchConfidence.textContent = Number.isFinite(value)
      ? value.toFixed(2) + " %"
      : "—";
    queryRange.textContent = formatRange(match.query_interval);
    matchedRange.textContent = formatRange(match.matched_interval);
    matchedVideo.pause();
    matchedVideo.src =
      "/media/videos/" + encodeURIComponent(match.video_id);
    matchedVideo.load();
  }

  async function loadConfig() {
    try {
      const response = await fetch("/web/config");
      if (!response.ok) {
        return;
      }
      const payload = await response.json();
      maxUploadBytes = Number(payload.max_upload_bytes) || 0;
      if (maxUploadBytes > 0) {
        limitHint.textContent =
          "Tamaño máximo permitido: " + formatBytes(maxUploadBytes) + ".";
      } else {
        limitHint.textContent = "Sin límite de tamaño configurado.";
      }
      show(limitHint);
      if (selectedFile && maxUploadBytes > 0 && selectedFile.size > maxUploadBytes) {
        selectFile(selectedFile);
      }
    } catch (_error) {
      // El servidor sigue validando el tamaño aunque falle esta consulta.
    }
  }

  navButtons.forEach((button) => {
    button.addEventListener("click", () => {
      navButtons.forEach((item) => item.classList.remove("active"));
      functionPanels.forEach((panel) => {
        panel.hidden = true;
      });
      button.classList.add("active");
      document.getElementById(button.dataset.panel).hidden = false;
    });
  });

  function setInlineStatus(element, message) {
    element.textContent = message;
    element.hidden = false;
  }

  function clearInlineResult(element) {
    element.textContent = "";
    element.hidden = true;
  }

  ingestFile.addEventListener("change", () => {
    ingestSelectedFile = ingestFile.files && ingestFile.files[0];
    clearInlineResult(ingestResult);
    ingestStatus.hidden = true;
    if (!ingestSelectedFile) {
      ingestFileName.textContent = "Selecciona un vídeo";
      ingestButton.disabled = true;
      return;
    }
    ingestFileName.textContent =
      ingestSelectedFile.name + " · " + formatBytes(ingestSelectedFile.size);
    ingestButton.disabled = false;
  });

  ingestDropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    ingestDropZone.classList.add("is-dragging");
  });
  ingestDropZone.addEventListener("dragleave", () => {
    ingestDropZone.classList.remove("is-dragging");
  });
  ingestDropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    ingestDropZone.classList.remove("is-dragging");
    const files = event.dataTransfer && event.dataTransfer.files;
    if (files && files.length > 0) {
      const transfer = new DataTransfer();
      transfer.items.add(files[0]);
      ingestFile.files = transfer.files;
      ingestFile.dispatchEvent(new Event("change"));
    }
  });

  ingestForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!ingestSelectedFile) {
      setInlineStatus(ingestStatus, "Selecciona un vídeo primero.");
      return;
    }
    ingestButton.disabled = true;
    clearInlineResult(ingestResult);
    setInlineStatus(ingestStatus, "Añadiendo y procesando el vídeo…");

    const body = new FormData();
    body.append("file", ingestSelectedFile, ingestSelectedFile.name);
    try {
      const response = await fetch("/videos", { method: "POST", body });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(describeDetail(payload, "No se pudo añadir el vídeo."));
      }
      ingestStatus.hidden = true;
      ingestResult.innerHTML =
        "<strong>Vídeo añadido</strong>" +
        "Identificador: " +
        (payload.video_id || "—");
      ingestResult.hidden = false;
    } catch (error) {
      ingestStatus.hidden = true;
      ingestResult.innerHTML =
        "<strong>No se pudo añadir el vídeo</strong>" +
        (error && error.message ? error.message : "Error inesperado.");
      ingestResult.hidden = false;
    } finally {
      ingestButton.disabled = !ingestSelectedFile;
    }
  });

  bulkFile.addEventListener("change", () => {
    bulkSelectedFile = bulkFile.files && bulkFile.files[0];
    clearInlineResult(bulkResult);
    bulkStatus.hidden = true;
    if (!bulkSelectedFile) {
      bulkFileName.textContent = "Selecciona un archivo ZIP";
      bulkButton.disabled = true;
      return;
    }
    bulkFileName.textContent =
      bulkSelectedFile.name + " · " + formatBytes(bulkSelectedFile.size);
    bulkButton.disabled = false;
  });

  bulkDropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    bulkDropZone.classList.add("is-dragging");
  });
  bulkDropZone.addEventListener("dragleave", () => {
    bulkDropZone.classList.remove("is-dragging");
  });
  bulkDropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    bulkDropZone.classList.remove("is-dragging");
    const files = event.dataTransfer && event.dataTransfer.files;
    if (files && files.length > 0) {
      const transfer = new DataTransfer();
      transfer.items.add(files[0]);
      bulkFile.files = transfer.files;
      bulkFile.dispatchEvent(new Event("change"));
    }
  });

  bulkForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!bulkSelectedFile) {
      setInlineStatus(bulkStatus, "Selecciona un archivo ZIP primero.");
      return;
    }
    bulkButton.disabled = true;
    clearInlineResult(bulkResult);
    setInlineStatus(bulkStatus, "Procesando los vídeos del archivo…");

    const body = new FormData();
    body.append("file", bulkSelectedFile, bulkSelectedFile.name);
    try {
      const response = await fetch("/videos/bulk", { method: "POST", body });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(describeDetail(payload, "No se pudo procesar la carga."));
      }
      bulkStatus.hidden = true;
      bulkResult.innerHTML =
        "<strong>Carga completada</strong>" +
        "Procesados: " + (payload.processed ?? 0) +
        " · Duplicados: " + (payload.duplicates ?? 0) +
        " · Errores: " + (payload.errors ?? 0) +
        " · Omitidos: " + (payload.skipped ?? 0);
      bulkResult.hidden = false;
    } catch (error) {
      bulkStatus.hidden = true;
      bulkResult.innerHTML =
        "<strong>No se pudo completar la carga</strong>" +
        (error && error.message ? error.message : "Error inesperado.");
      bulkResult.hidden = false;
    } finally {
      bulkButton.disabled = !bulkSelectedFile;
    }
  });

  dropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropZone.classList.add("is-dragging");
  });

  dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("is-dragging");
  });

  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("is-dragging");
    const files = event.dataTransfer && event.dataTransfer.files;
    if (files && files.length > 0) {
      selectFile(files[0]);
    }
  });

  fileInput.addEventListener("change", () => {
    selectFile(fileInput.files && fileInput.files[0]);
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearStates();
    if (!selectedFile) {
      setError("Selecciona o arrastra un clip primero.");
      return;
    }
    if (maxUploadBytes > 0 && selectedFile.size > maxUploadBytes) {
      setError(
        "El archivo supera el máximo permitido de " +
          formatBytes(maxUploadBytes) +
          "."
      );
      return;
    }
    const topK = Number(topKInput.value);
    if (!Number.isInteger(topK) || topK < 1 || topK > 100) {
      setError("El número de resultados debe estar entre 1 y 100.");
      return;
    }

    submitButton.disabled = true;
    show(status);
    const body = new FormData();
    body.append("file", selectedFile, selectedFile.name);

    try {
      const response = await fetch(
        "/search?top_k=" + encodeURIComponent(topK),
        { method: "POST", body }
      );
      let payload = null;
      try {
        payload = await response.json();
      } catch (_error) {
        payload = null;
      }
      if (!response.ok) {
        let message = describeDetail(
          payload,
          "Error del servidor (" + response.status + ")."
        );
        if (response.status === 413) {
          message =
            message ||
            "El archivo supera el límite de tamaño del servidor.";
        }
        throw new Error(message);
      }
      const matches = Array.isArray(payload.matches) ? payload.matches : [];
      if (matches.length === 0) {
        releaseMedia();
        show(noResult);
        return;
      }
      showResults(matches, selectedFile);
    } catch (error) {
      releaseMedia();
      setError(
        error && error.message
          ? error.message
          : "No se pudo completar la búsqueda."
      );
    } finally {
      hide(status);
      submitButton.disabled = !selectedFile;
    }
  });

  matchSelector.addEventListener("change", renderSelectedMatch);
  matchedVideo.addEventListener("error", () => {
    if (!result.hidden) {
      setError("No se pudo cargar el vídeo seleccionado.");
    }
  });

  loadConfig();
})();
