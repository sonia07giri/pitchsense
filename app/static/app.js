const state = {
  sessionId: null, websocket: null, cameraStream: null, audioContext: null,
  audioSource: null, audioProcessor: null, audioGain: null, meterContext: null,
  meterSource: null, meterAnalyser: null, meterFrame: null, captureTimer: null,
  timerHandle: null, timerStartedAt: null, connected: false, pitchStarted: false,
  endAckResolver: null,
  setupComplete: false, liveWordCount: 0, keywords: new Set(),
  setupData: { name: "", product: "", description: "", keyTerms: "" }, runtime: null, facialErrorShown: false,
};

const $ = (id) => document.getElementById(id);
const els = {
  setupModal: $("setupModal"), setupForm: $("setupForm"), modalClose: $("modalClose"),
  nameInput: $("nameInput"), productInput: $("productInput"), descriptionInput: $("descriptionInput"), keyTermsInput: $("keyTermsInput"), formError: $("formError"),
  setupBtn: $("setupBtn"), startBtn: $("startBtn"), endBtn: $("endBtn"), newSessionBtn: $("newSessionBtn"),
  video: $("video"), videoPlaceholder: $("videoPlaceholder"), statusPill: $("statusPill"),
  sessionTimer: $("sessionTimer"), liveDot: $("liveDot"), headerStatus: $("headerStatus"),
  setupNameValue: $("setupNameValue"), setupProductValue: $("setupProductValue"),
  welcomeTitle: $("welcomeTitle"), welcomeSubtitle: $("welcomeSubtitle"), actionTitle: $("actionTitle"), prepNote: $("prepNote"),
  micLevelText: $("micLevelText"), micLevelFill: $("micLevelFill"),
  transcriptState: $("transcriptState"), liveTranscript: $("liveTranscript"), interimTranscript: $("interimTranscript"),
  transcriptLog: $("transcriptLog"),
  // Developer-only manual transcript controls are intentionally disabled.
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
  els.descriptionInput.value = state.setupData.description;
  els.keyTermsInput.value = state.setupData.keyTerms;
  els.setupModal.classList.add("is-open");
  setTimeout(() => els.nameInput.focus(), 50);
}

function closeModal() {
  if (!state.setupComplete) {
    els.formError.textContent = "Complete all three details to continue to your pitch.";
    els.nameInput.focus();
    return;
  }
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

function applySetup(name, product, description, keyTerms) {
  state.setupData = { name, product, description, keyTerms };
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
  const params = new URLSearchParams({ pitch_topic: state.setupData.product, salesperson_name: state.setupData.name, product_description: state.setupData.description, key_terms: state.setupData.keyTerms });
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
    if (message.error && !state.facialErrorShown) {
      state.facialErrorShown = true;
      addActivity("Facial analysis", message.error);
    }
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
  els.startBtn.hidden = true; els.endBtn.disabled = false;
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
    ["Coverage", coverage.correct_pitch_score ?? coverage.semantic_score ?? coverage.score, true, "How well your pitch covered the product terms, technical details, benefits, pricing, and next steps expected from the description."],
    ["Words", summary.word_count ?? 0, false, "The total number of words captured in your completed pitch."],
  ];
  reportMetrics.forEach(([label,value,isScore,tooltip]) => {
    const card = element("div", "report-stat has-tooltip"); card.tabIndex = 0; card.dataset.tooltip = tooltip;
    const displayValue = isScore && value !== null && value !== undefined ? `${fmt(value)}/100` : fmt(value);
    card.append(element("span", "", label), element("strong", "", displayValue)); grid.appendChild(card);
  });
  const transcript = element("div", "report-section"); transcript.append(element("h3", "", "Final transcript"), element("p", "", summary.final_transcript || "No final transcript was captured."));
  const columns = element("div", "report-columns");
  const coveredItems = [...(coverage.matched_product_keywords || []).slice(0, 10), ...(coverage.mentioned_talking_points || [])];
  const opportunityItems = [...(coverage.missing_product_keywords || []).slice(0, 10), ...(coverage.missing_talking_points || [])];
  [["Product points covered", coveredItems, ""],["Opportunities", opportunityItems, "missing"]].forEach(([title,items,kind]) => {
    const section = element("div", "report-section"); section.appendChild(element("h3", "", title)); const tags = element("div", "tag-list");
    if (!items.length) tags.appendChild(element("span", "empty-copy", "None identified")); else items.forEach((item) => tags.appendChild(element("span", `report-tag ${kind}`, item)));
    section.appendChild(tags); columns.appendChild(section);
  });
  els.reportBox.append(grid, transcript, columns); els.reportPanel.hidden = false; els.reportPanel.scrollIntoView({ behavior: "smooth", block: "start" });
}

function reportIcon(name) {
  const paths = {
    trophy: '<path d="M8 4h8v3a4 4 0 0 1-8 0V4Z"/><path d="M8 6H5v1a3 3 0 0 0 3 3m8-4h3v1a3 3 0 0 1-3 3M12 11v5m-3 3h6"/>',
    target: '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="3"/><path d="m14 10 6-6m-1 0h1v1"/>',
    shield: '<path d="M12 3 5 6v5c0 4.5 2.8 7.7 7 10 4.2-2.3 7-5.5 7-10V6l-7-3Z"/><path d="m9 12 2 2 4-4"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8m-3 3 2 2m-5 1 2 2"/>',
    eye: '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
    smile: '<circle cx="12" cy="12" r="9"/><path d="M8 14s1.5 3 4 3 4-3 4-3M9 9h.01M15 9h.01"/>',
    wave: '<path d="M3 12h3l2-6 3 12 3-10 2 4h5"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/>',
    alert: '<path d="M12 3 2.8 20h18.4L12 3Z"/><path d="M12 9v5m0 3h.01"/>',
    transcript: '<path d="M6 3h9l3 3v15H6V3Z"/><path d="M14 3v4h4M9 11h6m-6 4h6"/>',
  };
  const span = element("span", "report-icon icon-" + name);
  span.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + (paths[name] || paths.target) + "</svg>";
  return span;
}

function visualHeading(iconName, title, subtitle) {
  const heading = element("div", "visual-heading"); const copy = element("div");
  copy.appendChild(element("h3", "", title));
  if (subtitle) copy.appendChild(element("p", "", subtitle));
  heading.append(reportIcon(iconName), copy); return heading;
}

function renderVisualReport(report) {
  const summary = report.summary || {}; const coverage = summary.keyword_coverage || {};
  const overall = Number(summary.overall_score || 0); const facial = (summary.confidence_breakdown || {}).facial || {};
  const coachingData = summary.coaching || {};
  const stateLabel = summary.readiness_label || "Needs practice";
  const stateTone = summary.readiness_status === "ready" ? "ready" : summary.readiness_status === "progress" ? "progress" : "practice";
  els.reportBox.replaceChildren();

  const hero = element("section", "report-hero readiness-" + stateTone);
  const heroCopy = element("div", "report-hero-copy");
  const heroMessage = summary.readiness_status === "ready" ? "Strong foundation—refine the final details and closing ask." : summary.readiness_status === "progress" ? "A solid base. Focus on the coaching priorities below." : summary.readiness_status === "insufficient_evidence" ? "Record a longer, product-focused pitch before readiness is assessed." : "Product relevance or coverage needs work. Use the priorities below, then practise again.";
  heroCopy.append(element("p", "section-kicker", "Pitch readiness"), element("h3", "", stateLabel), element("p", "", heroMessage));
  const ring = element("div", "readiness-ring"); ring.style.setProperty("--report-score", Math.max(0, Math.min(100, overall)));
  const ringCopy = element("div"); ringCopy.append(element("strong", "", fmt(overall)), element("span", "", "out of 100")); ring.appendChild(ringCopy);
  const badge = element("div", "readiness-status"); badge.append(reportIcon(stateTone === "ready" ? "check" : "alert"), element("span", "", stateLabel));
  const heroScore = element("div", "report-hero-score"); heroScore.append(ring, badge); hero.append(heroCopy, heroScore);

  const metrics = element("div", "visual-metric-grid");
  const metricData = [
    ["key", "Product coverage", coverage.correct_pitch_score ?? coverage.semantic_score ?? coverage.score, "purple", "How well the pitch covered expected product details and important sales points."],
    ["shield", "Accuracy", summary.accuracy_score, "cyan", "How closely the pitch stayed aligned with the product and its supplied description."],
    ["smile", "Sales confidence", summary.confidence_score ?? summary.delivery_score, "gold", "How delivery and visual presence held up after considering pitch relevance."],
    ["transcript", "Evidence words", summary.evidence_word_count ?? summary.word_count ?? 0, "blue", "Meaningful words used as evidence after fillers, humming, and repetition were excluded."],
  ];
  metricData.forEach(function (data, index) {
    const card = element("div", "visual-metric tone-" + data[3] + " has-tooltip"); card.tabIndex = 0; card.dataset.tooltip = data[4];
    card.append(reportIcon(data[0]), element("strong", "", fmt(data[2])), element("span", "", data[1]));
    if (index < 3) card.appendChild(element("small", "", "/100"));
    metrics.appendChild(card);
  });

  const signals = element("section", "visual-report-card");
  signals.appendChild(visualHeading("eye", "On-camera & delivery signals", "The inputs behind your confidence result."));
  const signalGrid = element("div", "signal-grid");
  [
    ["eye","Camera focus",facial.gaze_score,"%","How consistently you appeared focused toward the camera."],
    ["smile","Engagement",facial.engagement_score,"%","A visual coaching cue based on positive and attentive facial movement."],
    ["wave","Expressiveness",facial.expressiveness_score,"%","How much visible facial variation appeared while you were speaking."],
    ["wave","Speaking pace",summary.speech_rate_wpm," WPM","Your average speaking speed across the completed pitch."],
  ].forEach(function (data) {
    const item = element("div", "signal-item has-tooltip"); item.tabIndex = 0; item.dataset.tooltip = data[4]; const copy = element("div");
    copy.append(element("strong", "", data[2] === null || data[2] === undefined ? "Unavailable" : fmt(data[2]) + data[3]), element("span", "", data[1]));
    item.append(reportIcon(data[0]), copy); signalGrid.appendChild(item);
  });
  signals.appendChild(signalGrid);

  const conceptMatches = coverage.concept_matches || [];
  const exactConcepts = conceptMatches.filter((item) => item.state === "exact");
  const equivalentConcepts = conceptMatches.filter((item) => item.state === "equivalent");
  const confirmedConcepts = [...exactConcepts, ...equivalentConcepts];
  const missingConcepts = conceptMatches.filter((item) => item.state === "missing");
  const matchedPoints = [...confirmedConcepts, ...(coverage.mentioned_talking_points || [])];
  const missing = [...new Set([...missingConcepts.map((item) => item.text), ...(coverage.missing_talking_points || [])])];
  const strengths = [...(coachingData.strengths || [])];
  if ((facial.gaze_score ?? 0) >= 70) strengths.push("Camera-facing steadiness was consistent.");
  if (!strengths.length) strengths.push("You completed a measurable baseline to improve in the next take.");
  const actions = [...(coachingData.actions || [])];
  if (missing.length) actions.push("Prioritise these missing points: " + missing.slice(0, 4).join(", ") + ".");
  if (["limited_evidence","no_speech"].includes(summary.accuracy_status) || ["limited_evidence","no_speech"].includes(summary.confidence_status)) actions.push("Record at least 40 meaningful words for a dependable assessment.");
  if (!actions.length) actions.push("Strengthen the closing ask with one specific, time-bound next step.");

  const coaching = element("div", "coaching-grid");
  [["check","Highlights & strengths",strengths,"positive"],["alert","Actionable coaching",actions,"warning"]].forEach(function (data) {
    const card = element("section", "visual-report-card coaching-card " + data[3]); const list = element("ul");
    data[2].forEach(function (item) { list.appendChild(element("li", "", item)); });
    card.append(visualHeading(data[0], data[1]), list); coaching.appendChild(card);
  });

  const keywordGrid = element("div", "keyword-report-grid");
  [["key","Matched product points",matchedPoints,"confirmed"],["target","Missing opportunities",missing,"missing"]].forEach(function (data) {
    const card = element("section", "visual-report-card"); const tags = element("div", "tag-list");
    if (!data[2].length) tags.appendChild(element("span", "empty-copy", data[3] === "missing" ? "No missing priorities identified." : "No product points were confidently matched."));
    else data[2].forEach(function (item) {
      const label = typeof item === "string" ? item : item.text;
      const tag = element("span", "report-tag " + data[3], label);
      if (typeof item !== "string" && item.evidence) { tag.classList.add("has-tooltip"); tag.tabIndex = 0; tag.dataset.tooltip = `We heard: “${item.evidence}”`; }
      tags.appendChild(tag);
    });
    card.append(visualHeading(data[0], data[1]), tags); keywordGrid.appendChild(card);
  });

  const recognitionNotes = coachingData.recognition_notes || [];
  let recognitionCard = null;
  if (recognitionNotes.length) {
    recognitionCard = element("section", "visual-report-card recognition-card");
    const list = element("ul"); recognitionNotes.forEach((item) => list.appendChild(element("li", "", item.message)));
    recognitionCard.append(visualHeading("transcript", "What may have been heard differently", "These are recognition cautions, not pronunciation judgments."), list);
  }

  const transcript = element("details", "visual-report-card transcript-report"); const transcriptTitle = element("summary");
  transcriptTitle.append(reportIcon("transcript"), element("span", "", "Full recorded transcript"), element("small", "", String(summary.word_count ?? 0) + " captured words"));
  transcript.append(transcriptTitle, element("p", "", summary.final_transcript || "No final transcript was captured."));
  els.reportBox.append(hero, metrics, signals, coaching, keywordGrid);
  if (recognitionCard) els.reportBox.appendChild(recognitionCard);
  els.reportBox.appendChild(transcript);
  els.reportPanel.hidden = false; els.reportPanel.scrollIntoView({ behavior: "smooth", block: "start" });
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
  const report = await response.json(); renderVisualReport(report); setStatus("Session complete"); els.transcriptState.classList.remove("listening"); els.transcriptState.lastChild.textContent = " Complete"; els.liveTranscript.closest(".transcript-panel")?.classList.add("completed");
  const finalConfidence = report.summary?.confidence_score;
  if (finalConfidence !== null && finalConfidence !== undefined) {
    els.confidenceValue.textContent = fmt(finalConfidence);
    els.confidenceRing.style.setProperty("--score", Math.max(0, Math.min(100, Number(finalConfidence))));
    els.confidenceHint.textContent = "Final sales confidence includes delivery, visual signals, and pitch relevance.";
  }
  els.analysisBadge.textContent = "Completed";
  els.actionTitle.textContent = "Pitch complete"; els.prepNote.textContent = "Review your evidence-backed results below.";
}

/*
Developer-only manual transcript injection is intentionally disabled for the
user-facing POC. Restore it with the commented HTML and WebSocket test hook.
function sendManualLine() {
  const text = els.manualTranscript.value.trim();
  if (!text || !state.pitchStarted || state.websocket?.readyState !== WebSocket.OPEN) return;
  state.websocket.send(JSON.stringify({ type: "transcript_test", text, is_final: true })); els.manualTranscript.value = "";
}
*/

els.setupForm.addEventListener("submit", async (event) => {
  event.preventDefault(); const name = els.nameInput.value.trim(); const product = els.productInput.value.trim(); const description = els.descriptionInput.value.trim(); const keyTerms = els.keyTermsInput.value.trim();
  if (!name || !product || !description) { els.formError.textContent = "Please add your name, product, and product description."; return; }
  if (description.length < 20) { els.formError.textContent = "Please provide at least 20 characters describing the product."; return; }
  els.formError.textContent = ""; applySetup(name, product, description, keyTerms);
  try { await prepareCamera(); } catch (error) { showToast(`Device setup failed: ${error.message}`); }
});
els.setupBtn.addEventListener("click", () => state.setupComplete ? prepareCamera().catch((error) => showToast(error.message)) : openModal());
els.modalClose.addEventListener("click", closeModal); els.setupModal.addEventListener("click", (event) => { if (event.target === els.setupModal) closeModal(); });
els.startBtn.addEventListener("click", () => startPitch().catch((error) => { showToast(error.message); els.startBtn.disabled = false; els.startBtn.textContent = "Start pitching"; }));
els.endBtn.addEventListener("click", () => endSession().catch((error) => showToast(error.message)));
// Developer-only manual transcript listeners are intentionally disabled.
els.newSessionBtn.addEventListener("click", () => location.reload());
document.addEventListener("DOMContentLoaded", () => fetchRuntime().catch((error) => addActivity("System", error.message)));
