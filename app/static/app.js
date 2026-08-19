const state = {
  sessionId: null,
  productId: "acme_widget",
  websocket: null,
  stream: null,
  captureTimer: null,
  recognition: null,
  recognitionActive: false,
};

const els = {
  productId: document.getElementById("productId"),
  salespersonName: document.getElementById("salespersonName"),
  startBtn: document.getElementById("startBtn"),
  endBtn: document.getElementById("endBtn"),
  sendTranscriptBtn: document.getElementById("sendTranscriptBtn"),
  manualTranscript: document.getElementById("manualTranscript"),
  transcriptLog: document.getElementById("transcriptLog"),
  reportBox: document.getElementById("reportBox"),
  statusPill: document.getElementById("statusPill"),
  sessionIdLabel: document.getElementById("sessionIdLabel"),
  video: document.getElementById("video"),
  confidenceValue: document.getElementById("confidenceValue"),
  engagementValue: document.getElementById("engagementValue"),
  expressivenessValue: document.getElementById("expressivenessValue"),
  gazeValue: document.getElementById("gazeValue"),
};

function setStatus(text) {
  els.statusPill.textContent = text;
}

function fmt(value) {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "number") return value.toFixed(1);
  return String(value);
}

function addLog(kind, payload, meta = "") {
  const item = document.createElement("div");
  item.className = "log-item";
  item.innerHTML = `
    <div class="kind">${kind}</div>
    <div class="body">${payload}</div>
    ${meta ? `<div class="meta">${meta}</div>` : ""}
  `;
  els.transcriptLog.prepend(item);
}

async function fetchProducts() {
  const res = await fetch("/products");
  const products = await res.json();
  els.productId.innerHTML = products
    .map((product) => `<option value="${product.product_id}">${product.display_name}</option>`)
    .join("");
  els.productId.value = state.productId;
}

async function createSession() {
  const params = new URLSearchParams({
    product_id: state.productId,
    salesperson_name: els.salespersonName.value || "Demo Seller",
  });
  const res = await fetch(`/sessions/?${params.toString()}`, { method: "POST" });
  if (!res.ok) {
    throw new Error(`Failed to create session (${res.status})`);
  }
  return res.json();
}

async function openWebSocket() {
  return new Promise((resolve, reject) => {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${protocol}//${location.host}/ws/session/${state.sessionId}?product_id=${state.productId}`);
    ws.onopen = () => resolve(ws);
    ws.onerror = () => reject(new Error("WebSocket connection failed"));
    ws.onmessage = (event) => handleMessage(JSON.parse(event.data));
  });
}

async function startCamera() {
  state.stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
  els.video.srcObject = state.stream;
  await els.video.play();
}

function startFrameCapture() {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const sendFrame = () => {
    if (!state.websocket || state.websocket.readyState !== WebSocket.OPEN) return;
    const video = els.video;
    if (!video.videoWidth || !video.videoHeight) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    const frame = canvas.toDataURL("image/jpeg", 0.7).split(",")[1];
    state.websocket.send(JSON.stringify({ type: "video_frame", data: frame }));
  };
  state.captureTimer = setInterval(sendFrame, 500);
}

function startSpeechRecognition() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) {
    addLog("system", "Speech recognition is not available in this browser. Use the manual transcript box instead.");
    els.sendTranscriptBtn.disabled = false;
    return;
  }

  const recognition = new Recognition();
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.lang = "en-US";

  recognition.onresult = (event) => {
    let finalText = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const result = event.results[i];
      if (result.isFinal) {
        finalText += `${result[0].transcript.trim()} `;
      }
    }
    finalText = finalText.trim();
    if (finalText) {
      sendTranscript(finalText, true);
    }
  };

  recognition.onerror = (event) => {
    addLog("system", `Speech recognition error: ${event.error}`);
  };

  recognition.onend = () => {
    state.recognitionActive = false;
  };

  recognition.start();
  state.recognition = recognition;
  state.recognitionActive = true;
  addLog("system", "Browser speech recognition started.");
}

function stopSpeechRecognition() {
  if (state.recognition && state.recognitionActive) {
    state.recognition.stop();
  }
  state.recognition = null;
  state.recognitionActive = false;
}

function sendTranscript(text, isFinal = true) {
  if (!state.websocket || state.websocket.readyState !== WebSocket.OPEN) return;
  state.websocket.send(JSON.stringify({ type: "transcript_test", text, is_final: isFinal }));
}

function handleMessage(message) {
  if (message.type === "transcript") {
    addLog("transcript", message.text, message.is_final ? "final" : "interim");
  } else if (message.type === "keyword_hit") {
    addLog("keyword", message.keyword, message.context || "");
  } else if (message.type === "confidence") {
    els.confidenceValue.textContent = fmt(message.confidence_score);
    addLog("confidence", `Score: ${fmt(message.confidence_score)}`, `WPM ${fmt(message.words_per_minute)}, filler ${fmt(message.filler_rate)}`);
  } else if (message.type === "facial") {
    els.engagementValue.textContent = fmt(message.engagement_score);
    els.expressivenessValue.textContent = fmt(message.expressiveness_score);
    els.gazeValue.textContent = fmt(message.gaze_proxy_score);
    if (message.error) {
      addLog("facial", message.error);
    }
  } else if (message.type === "accuracy") {
    addLog("accuracy", `Score: ${fmt(message.accuracy_score)}`, message.notes || "");
  }
}

async function loadReport() {
  const res = await fetch(`/sessions/${state.sessionId}/report`);
  if (!res.ok) throw new Error("Could not load session report");
  const report = await res.json();

  const summary = report.summary;
  const sections = [
    `Session: ${report.session.session_id}`,
    `Product: ${report.session.product_id}`,
    `Final transcript:\n${summary.final_transcript || "(none)"}`,
    `Keyword coverage: ${summary.keyword_coverage.score}%`,
    `Mentioned: ${(summary.keyword_coverage.mentioned || []).join(", ") || "(none)"}`,
    `Missing: ${(summary.keyword_coverage.missing || []).join(", ") || "(none)"}`,
    `Average accuracy: ${fmt(summary.average_accuracy_score)}`,
    `Average engagement: ${fmt(summary.average_engagement_score)}`,
    "",
    "Transcript events:",
    JSON.stringify(report.events.transcript, null, 2),
    "",
    "Keyword hits:",
    JSON.stringify(report.events.keyword_hits, null, 2),
    "",
    "Accuracy checks:",
    JSON.stringify(report.events.accuracy_checks, null, 2),
    "",
    "Facial metrics:",
    JSON.stringify(report.events.facial_metrics, null, 2),
  ];
  els.reportBox.textContent = sections.join("\n");
}

async function endSession() {
  if (state.websocket && state.websocket.readyState === WebSocket.OPEN) {
    state.websocket.send(JSON.stringify({ type: "force_accuracy_check" }));
    state.websocket.close();
  }
  clearInterval(state.captureTimer);
  stopSpeechRecognition();
  if (state.stream) {
    state.stream.getTracks().forEach((track) => track.stop());
  }
  await fetch(`/sessions/${state.sessionId}/end`, { method: "POST" });
  await loadReport();
  setStatus("Session ended");
  els.endBtn.disabled = true;
}

async function startSession() {
  state.productId = els.productId.value;
  const created = await createSession();
  state.sessionId = created.session_id;
  els.sessionIdLabel.textContent = state.sessionId;
  els.startBtn.disabled = true;
  els.endBtn.disabled = false;
  els.sendTranscriptBtn.disabled = false;
  els.reportBox.textContent = "Session ended report will appear here.";
  els.transcriptLog.innerHTML = "";
  setStatus("Starting camera...");

  await startCamera();
  setStatus("Connecting...");
  state.websocket = await openWebSocket();
  startFrameCapture();
  startSpeechRecognition();
  setStatus("Live");
  addLog("system", "Session started.");
}

els.startBtn.addEventListener("click", async () => {
  try {
    await startSession();
  } catch (error) {
    addLog("system", error.message);
    setStatus("Start failed");
    els.startBtn.disabled = false;
    els.endBtn.disabled = true;
  }
});

els.endBtn.addEventListener("click", async () => {
  try {
    await endSession();
  } catch (error) {
    addLog("system", error.message);
  } finally {
    els.startBtn.disabled = false;
  }
});

els.sendTranscriptBtn.addEventListener("click", () => {
  const text = els.manualTranscript.value.trim();
  if (!text) return;
  sendTranscript(text, true);
  els.manualTranscript.value = "";
});

els.manualTranscript.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    els.sendTranscriptBtn.click();
  }
});

fetchProducts().catch((error) => addLog("system", error.message));
