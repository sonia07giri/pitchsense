const state = {
  sessionId: null, websocket: null, cameraStream: null, audioContext: null,
  audioSource: null, audioProcessor: null, audioGain: null, meterContext: null,
  meterSource: null, meterAnalyser: null, meterFrame: null, captureTimer: null,
  timerHandle: null, timerStartedAt: null, connected: false, pitchStarted: false,
  endAckResolver: null,
  setupComplete: false, liveWordCount: 0, keywords: new Set(),
  setupData: { name: "", product: "" }, runtime: null,
};

const $ = (id) => document.getElementById(id);
const els = {
  setupModal: $("setupModal"), setupForm: $("setupForm"), modalClose: $("modalClose"),
  nameInput: $("nameInput"), productInput: $("productInput"), formError: $("formError"),
  setupBtn: $("setupBtn"), startBtn: $("startBtn"), endBtn: $("endBtn"), newSessionBtn: $("newSessionBtn"),
  video: $("video"), videoPlaceholder: $("videoPlaceholder"), statusPill: $("statusPill"),
  sessionTimer: $("sessionTimer"), liveDot: $("liveDot"), headerStatus: $("headerStatus"),
  setupNameValue: $("setupNameValue"), setupProductValue: $("setupProductValue"),
  welcomeTitle: $("welcomeTitle"), welcomeSubtitle: $("welcomeSubtitle"), actionTitle: $("actionTitle"), prepNote: $("prepNote"),
  micLevelText: $("micLevelText"), micLevelFill: $("micLevelFill"),
  transcriptState: $("transcriptState"), liveTranscript: $("liveTranscript"), interimTranscript: $("interimTranscript"),
  transcriptLog: $("transcriptLog"), manualTranscript: $("manualTranscript"), sendTranscriptBtn: $("sendTranscriptBtn"),
  confidenceValue: $("confidenceValue"), confidenceRing: $("confidenceRing"), confidenceHint: $("confidenceHint"),
  analysisBadge: $("analysisBadge"),
  wordCountValue: $("wordCountValue"), paceValue: $("paceValue"), engagementValue: $("engagementValue"),
  expressivenessValue: $("expressivenessValue"), gazeValue: $("gazeValue"), pitchStatusValue: $("pitchStatusValue"),
  keywordList: $("keywordList"), keywordCount: $("keywordCount"), reportPanel: $("reportPanel"), reportBox: $("reportBox"),
  sessionIdLabel: $("sessionIdLabel"), toastRegion: $("toastRegion"),
};

function fmt(value) {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "number" ? value.toFixed(1) : String(value);
}

function countWords(text) {
  return (String(text || "").match(/[a-zA-Z']+/g) || []).length;
}

function showToast(message) {
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.textContent = message;
  els.toastRegion.appendChild(toast);
  setTimeout(() => toast.remove(), 4200);
}

function addActivity(kind, message) {
  const row = document.createElement("div");
  row.className = "activity-item";
  const label = document.createElement("span");
  label.className = "activity-kind";
  label.textContent = kind;
  const body = document.createElement("span");
  body.className = "activity-body";
  body.textContent = message;
  row.append(label, body);
  els.transcriptLog.prepend(row);
}

function setStatus(text, live = false) {
  els.statusPill.textContent = text;
  els.statusPill.classList.toggle("live", live);
  els.liveDot.classList.toggle("live", live);
  els.headerStatus.textContent = text;
}

function openModal() {
  els.nameInput.value = state.setupData.name;
  els.productInput.value = state.setupData.product;
  els.setupModal.classList.add("is-open");
  setTimeout(() => els.nameInput.focus(), 50);
}

function closeModal() {
  els.setupModal.classList.remove("is-open");
}

async function fetchRuntime() {
  const response = await fetch("/runtime");
  if (!response.ok) throw new Error("Could not read runtime configuration.");
  state.runtime = await response.json();
  const unavailable = [];
  if (!state.runtime.deepgram_configured) unavailable.push("live transcription");
  if (!state.runtime.facial_ready) unavailable.push("facial signals");
  if (unavailable.length) addActivity("Readiness", `Fallback mode: ${unavailable.join(" and ")} unavailable.`);
}

async function prepareCamera() {
  if (state.cameraStream) return;
  setStatus("Requesting device access");
  try {
    state.cameraStream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: true });
    els.video.srcObject = state.cameraStream;
    await els.video.play();
    els.videoPlaceholder.classList.add("hidden");
    startMicMeter();
    setStatus("Camera ready");
    els.actionTitle.textContent = "Camera and microphone look good";
    els.prepNote.textContent = "When you are ready, start pitching. Analysis begins immediately.";
    els.startBtn.disabled = false;
    addActivity("Ready", "Camera and microphone connected.");
  } catch (error) {
    setStatus("Device access needed");
    els.actionTitle.textContent = "We could not access your camera or microphone";
    els.prepNote.textContent = "Allow device permissions in your browser and try again.";
    els.setupBtn.hidden = false;
    els.setupBtn.textContent = "Try device access again";
    throw error;
  }
}

function applySetup(name, product) {
  state.setupData = { name, product };
  state.setupComplete = true;
  els.setupNameValue.textContent = name;
  els.setupProductValue.textContent = product;
  els.welcomeTitle.textContent = `${name}, your pitch stage is ready.`;
  els.welcomeSubtitle.textContent = `Pitching ${product}. We’ll capture your words, key themes, and delivery signals.`;
  els.setupBtn.hidden = true;
  closeModal();
}

function startMicMeter() {
  if (!state.cameraStream || state.meterContext) return;
  const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
  state.meterContext = new AudioContextCtor();
  state.meterSource = state.meterContext.createMediaStreamSource(state.cameraStream);
  state.meterAnalyser = state.meterContext.createAnalyser();
  state.meterAnalyser.fftSize = 1024;
  state.meterSource.connect(state.meterAnalyser);
  const samples = new Uint8Array(state.meterAnalyser.fftSize);
  const tick = () => {
    if (!state.meterAnalyser) return;
    state.meterAnalyser.getByteTimeDomainData(samples);
    let squares = 0;
    for (const sample of samples) { const value = (sample - 128) / 128; squares += value * value; }
    const level = Math.min(100, Math.round(Math.sqrt(squares / samples.length) * 210));
    els.micLevelFill.style.width = `${level}%`;
    els.micLevelText.textContent = level < 7 ? "Listening for you" : level < 25 ? "Voice detected" : "Strong audio";
    state.meterFrame = requestAnimationFrame(tick);
  };
  tick();
}

function stopMedia() {
  if (state.meterFrame) cancelAnimationFrame(state.meterFrame);
  if (state.captureTimer) clearInterval(state.captureTimer);
  if (state.timerHandle) clearInterval(state.timerHandle);
  try {
    state.audioProcessor?.disconnect(); state.audioSource?.disconnect(); state.audioGain?.disconnect();
    state.audioContext?.close(); state.meterSource?.disconnect(); state.meterAnalyser?.disconnect(); state.meterContext?.close();
  } catch (error) { console.warn(error); }
  state.cameraStream?.getTracks().forEach((track) => track.stop());
  state.cameraStream = null; state.audioContext = null; state.meterContext = null;
  state.meterAnalyser = null; state.captureTimer = null; state.timerHandle = null;
}

function downsampleBuffer(buffer, inputRate, outputRate) {
  if (outputRate === inputRate) return buffer;
  const ratio = inputRate / outputRate;
  const result = new Float32Array(Math.round(buffer.length / ratio));
  let sourceOffset = 0;
  for (let targetOffset = 0; targetOffset < result.length; targetOffset += 1) {
    const nextSourceOffset = Math.round((targetOffset + 1) * ratio);
    let sum = 0; let count = 0;
    for (let index = sourceOffset; index < nextSourceOffset && index < buffer.length; index += 1) { sum += buffer[index]; count += 1; }
    result[targetOffset] = count ? sum / count : 0;
    sourceOffset = nextSourceOffset;
  }
  return result;
}

function floatToPcm16(input) {
  const output = new Int16Array(input.length);
  input.forEach((value, index) => { const sample = Math.max(-1, Math.min(1, value)); output[index] = sample < 0 ? sample * 32768 : sample * 32767; });
  return new Uint8Array(output.buffer);
}

function toBase64(buffer) {
  let binary = ""; const bytes = new Uint8Array(buffer); const size = 0x8000;
  for (let index = 0; index < bytes.length; index += size) binary += String.fromCharCode.apply(null, bytes.subarray(index, index + size));
  return btoa(binary);
}

async function createAudioCapture() {
  if (!state.cameraStream || state.audioContext) return;
  const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
  state.audioContext = new AudioContextCtor();
  if (state.audioContext.state === "suspended") await state.audioContext.resume();
  state.audioSource = state.audioContext.createMediaStreamSource(state.cameraStream);
  state.audioProcessor = state.audioContext.createScriptProcessor(2048, 1, 1);
  state.audioGain = state.audioContext.createGain(); state.audioGain.gain.value = 0;
  state.audioProcessor.onaudioprocess = (event) => {
    if (!state.pitchStarted || state.websocket?.readyState !== WebSocket.OPEN) return;
    const pcm = floatToPcm16(downsampleBuffer(event.inputBuffer.getChannelData(0), state.audioContext.sampleRate, 16000));
    state.websocket.send(JSON.stringify({ type: "audio_chunk", data: toBase64(pcm.buffer) }));
  };
  state.audioSource.connect(state.audioProcessor); state.audioProcessor.connect(state.audioGain); state.audioGain.connect(state.audioContext.destination);
}

async function createSession() {
  const params = new URLSearchParams({ pitch_topic: state.setupData.product, salesperson_name: state.setupData.name });
  const response = await fetch(`/sessions/?${params}`, { method: "POST" });
  if (!response.ok) throw new Error(`Could not create session (${response.status}).`);
  return response.json();
}

function openWebSocket() {
  return new Promise((resolve, reject) => {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${location.host}/ws/session/${state.sessionId}`);
    socket.onopen = () => resolve(socket);
    socket.onerror = () => reject(new Error("Realtime connection failed."));
    socket.onmessage = (event) => handleMessage(JSON.parse(event.data));
  });
}

function startFrameCapture() {
  const canvas = document.createElement("canvas"); const context = canvas.getContext("2d");
  state.captureTimer = setInterval(() => {
    if (!state.pitchStarted || state.websocket?.readyState !== WebSocket.OPEN || !els.video.videoWidth) return;
    canvas.width = Math.min(els.video.videoWidth, 960); canvas.height = Math.round(canvas.width * els.video.videoHeight / els.video.videoWidth);
    context.drawImage(els.video, 0, 0, canvas.width, canvas.height);
    state.websocket.send(JSON.stringify({ type: "video_frame", data: canvas.toDataURL("image/jpeg", .68).split(",")[1] }));
  }, 500);
}

function startTimer() {
  state.timerStartedAt = Date.now();
  state.timerHandle = setInterval(() => {
    const seconds = Math.floor((Date.now() - state.timerStartedAt) / 1000);
    els.sessionTimer.textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  }, 500);
}

function appendTranscript(text) {
  els.liveTranscript.querySelector(".empty-copy")?.remove();
  const span = document.createElement("span"); span.className = "utterance"; span.textContent = text.trim();
  els.liveTranscript.appendChild(span); els.liveTranscript.scrollTop = els.liveTranscript.scrollHeight;
}

function addKeyword(keyword) {
  const normalized = keyword.trim().toLowerCase();
  if (!normalized || state.keywords.has(normalized)) return;
  state.keywords.add(normalized); els.keywordList.querySelector(".empty-copy")?.remove();
  const chip = document.createElement("span"); chip.className = "keyword-chip"; chip.textContent = keyword;
  els.keywordList.appendChild(chip); els.keywordCount.textContent = String(state.keywords.size);
}

function handleMessage(message) {
  if (message.type === "pitch_started") { addActivity("Session", "Realtime analysis started."); return; }
  if (message.type === "pitch_ended") {
    addActivity("Session", "Pitch capture and final accuracy evaluation completed.");
    state.endAckResolver?.(); state.endAckResolver = null;
    return;
  }
  if (message.type === "transcript") {
    if (message.is_final) {
      appendTranscript(message.text); els.interimTranscript.textContent = "";
      state.liveWordCount += countWords(message.text); els.wordCountValue.textContent = state.liveWordCount;
    } else { els.interimTranscript.textContent = message.text; }
  } else if (message.type === "keyword_hit") {
    addKeyword(message.keyword); addActivity("Keyword", `Captured “${message.keyword}”.`);
  } else if (message.type === "confidence") {
    if (!message.sample_ready) {
      const currentWords = Number(message.word_count || 0);
      const requiredWords = Number(message.minimum_live_words || 40);
      const progress = Number(message.sample_progress || 0);
      els.confidenceValue.textContent = "…"; els.confidenceRing.style.setProperty("--score", String(progress));
      els.paceValue.textContent = "—"; els.analysisBadge.textContent = "Calibrating";
      els.confidenceHint.textContent = `Calibrating from your delivery: ${currentWords}/${requiredWords} words. The final score appears only after you end the session.`;
      return;
    }
    const score = Number(message.confidence_score || 0);
    els.confidenceValue.textContent = fmt(score); els.confidenceRing.style.setProperty("--score", String(Math.max(0, Math.min(100, score))));
    els.paceValue.textContent = fmt(message.words_per_minute);
    els.analysisBadge.textContent = "Provisional";
    const guidance = score >= 80 ? "Clear, assured delivery. Keep this rhythm." : score >= 60 ? "Solid delivery. Slow slightly and reduce fillers." : "Take a breath, slow down, and land each point.";
    els.confidenceHint.textContent = `Live estimate only — ${guidance} Final scoring happens after you end the session.`;
  } else if (message.type === "facial") {
    els.engagementValue.textContent = fmt(message.engagement_score); els.expressivenessValue.textContent = fmt(message.expressiveness_score); els.gazeValue.textContent = fmt(message.gaze_proxy_score);
  } else if (message.type === "accuracy") {
    addActivity("Relevance", `${fmt(message.accuracy_score)} — ${message.notes || "Window reviewed."}`);
  } else if (message.type === "system") {
    addActivity("System", message.message || "System update");
  }
}

async function startPitch() {
  if (!state.setupComplete || state.pitchStarted) return;
  els.startBtn.disabled = true; els.startBtn.textContent = "Starting…";
  const created = await createSession(); state.sessionId = created.session_id; els.sessionIdLabel.textContent = state.sessionId;
  state.websocket = await openWebSocket(); state.connected = true; state.pitchStarted = true;
  state.websocket.send(JSON.stringify({ type: "start_pitch" })); await createAudioCapture(); startFrameCapture(); startTimer();
  setStatus("Pitch live", true); els.pitchStatusValue.textContent = "Live"; els.transcriptState.classList.add("listening"); els.transcriptState.lastChild.textContent = " Listening";
  els.actionTitle.textContent = "You’re live — make it count"; els.prepNote.textContent = "Speak naturally. Your transcript and signals update as you go.";
  els.startBtn.hidden = true; els.endBtn.disabled = false; els.sendTranscriptBtn.disabled = false;
}

function element(tag, className, text) {
  const node = document.createElement(tag); if (className) node.className = className; if (text !== undefined) node.textContent = text; return node;
}

function renderReport(report) {
  const summary = report.summary || {}; const coverage = summary.keyword_coverage || {};
  els.reportBox.replaceChildren();
  const grid = element("div", "report-summary-grid");
  const confidenceLimited = ["limited_evidence", "no_speech"].includes(summary.confidence_status);
  const confidenceLabel = confidenceLimited ? "Confidence · limited evidence" : "Confidence";
  const confidenceHelp = confidenceLimited
    ? "This pitch was too short for a dependable result. Confidence considers your speaking pace, clarity, eye contact, engagement, and expressiveness."
    : "How your speaking pace, clarity, eye contact, engagement, and expressiveness came together.";
  const accuracyLimited = ["limited_evidence", "no_speech"].includes(summary.accuracy_status);
  const accuracyLabel = accuracyLimited ? "Accuracy · limited evidence" : "Accuracy";
  const accuracyHelp = accuracyLimited
    ? "Only a small amount of speech was available, so this accuracy result is provisional."
    : "How relevant, clear, and dependable your product statements appeared during the pitch.";
  const reportMetrics = [
    ["Overall", summary.overall_score, true, "A quick view of how well your pitch came together across content, delivery, and presentation."],
    [confidenceLabel, summary.confidence_score ?? summary.delivery_score, true, confidenceHelp],
    [accuracyLabel, summary.accuracy_score, true, accuracyHelp],
    ["Coverage", coverage.semantic_score ?? coverage.score, true, "How many important sales points you covered, such as customer value, pricing, and next steps."],
    ["Words", summary.word_count ?? 0, false, "The total number of words captured in your completed pitch."],
  ];
  reportMetrics.forEach(([label,value,isScore,tooltip]) => {
    const card = element("div", "report-stat has-tooltip"); card.tabIndex = 0; card.dataset.tooltip = tooltip;
    const displayValue = isScore && value !== null && value !== undefined ? `${fmt(value)}/100` : fmt(value);
    card.append(element("span", "", label), element("strong", "", displayValue)); grid.appendChild(card);
  });
  const transcript = element("div", "report-section"); transcript.append(element("h3", "", "Final transcript"), element("p", "", summary.final_transcript || "No final transcript was captured."));
  const columns = element("div", "report-columns");
  [["Talking points covered", coverage.mentioned_talking_points || [], ""],["Opportunities", coverage.missing_talking_points || [], "missing"]].forEach(([title,items,kind]) => {
    const section = element("div", "report-section"); section.appendChild(element("h3", "", title)); const tags = element("div", "tag-list");
    if (!items.length) tags.appendChild(element("span", "empty-copy", "None identified")); else items.forEach((item) => tags.appendChild(element("span", `report-tag ${kind}`, item)));
    section.appendChild(tags); columns.appendChild(section);
  });
  els.reportBox.append(grid, transcript, columns); els.reportPanel.hidden = false; els.reportPanel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function endSession() {
  if (!state.sessionId || !state.pitchStarted) return;
  els.endBtn.disabled = true; setStatus("Finishing analysis"); state.pitchStarted = false;
  let acknowledgement = Promise.resolve();
  if (state.websocket?.readyState === WebSocket.OPEN) {
    acknowledgement = new Promise((resolve) => {
      const timeout = setTimeout(resolve, 20000);
      state.endAckResolver = () => { clearTimeout(timeout); resolve(); };
    });
    state.websocket.send(JSON.stringify({ type: "end_pitch" }));
  }
  stopMedia();
  await fetch(`/sessions/${state.sessionId}/end`, { method: "POST" });
  await acknowledgement;
  if (state.websocket?.readyState === WebSocket.OPEN) state.websocket.close();
  const response = await fetch(`/sessions/${state.sessionId}/report`); if (!response.ok) throw new Error("Could not load the session report.");
  renderReport(await response.json()); setStatus("Session complete"); els.transcriptState.classList.remove("listening"); els.transcriptState.lastChild.textContent = " Complete";
  els.analysisBadge.textContent = "Completed";
  els.actionTitle.textContent = "Pitch complete"; els.prepNote.textContent = "Review your evidence-backed results below."; els.sendTranscriptBtn.disabled = true;
}

function sendManualLine() {
  const text = els.manualTranscript.value.trim();
  if (!text || !state.pitchStarted || state.websocket?.readyState !== WebSocket.OPEN) return;
  state.websocket.send(JSON.stringify({ type: "transcript_test", text, is_final: true })); els.manualTranscript.value = "";
}

els.setupForm.addEventListener("submit", async (event) => {
  event.preventDefault(); const name = els.nameInput.value.trim(); const product = els.productInput.value.trim();
  if (!name || !product) { els.formError.textContent = "Please add both your name and the product you are pitching."; return; }
  els.formError.textContent = ""; applySetup(name, product);
  try { await prepareCamera(); } catch (error) { showToast(`Device setup failed: ${error.message}`); }
});
els.setupBtn.addEventListener("click", () => state.setupComplete ? prepareCamera().catch((error) => showToast(error.message)) : openModal());
els.modalClose.addEventListener("click", closeModal); els.setupModal.addEventListener("click", (event) => { if (event.target === els.setupModal) closeModal(); });
els.startBtn.addEventListener("click", () => startPitch().catch((error) => { showToast(error.message); els.startBtn.disabled = false; els.startBtn.textContent = "Start pitching"; }));
els.endBtn.addEventListener("click", () => endSession().catch((error) => showToast(error.message)));
els.sendTranscriptBtn.addEventListener("click", sendManualLine); els.manualTranscript.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); sendManualLine(); } });
els.newSessionBtn.addEventListener("click", () => location.reload());
document.addEventListener("DOMContentLoaded", () => fetchRuntime().catch((error) => addActivity("System", error.message)));
