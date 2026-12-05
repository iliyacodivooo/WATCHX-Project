/**
 * Client-Side AI Vision & Anti-Cheating Engine
 * Implements MediaPipe Face Mesh, Head Pose, Gaze, Mouth Tracking & Browser Integrity Guard.
 * Directly corresponds to the Python detector.py logic.
 */

class ClientProctorAI {
  constructor(videoElement, canvasElement, options = {}) {
    this.video = videoElement;
    this.canvas = canvasElement;
    this.ctx = canvasElement ? canvasElement.getContext('2d') : null;

    this.attemptId = options.attemptId || null;
    this.onTelemetryUpdate = options.onTelemetryUpdate || null;
    this.onViolationAlert = options.onViolationAlert || null;

    // Thresholds matching config.py exactly
    this.YAW_THRESHOLD = 16;
    this.PITCH_THRESHOLD = 15;
    this.MOUTH_RATIO_DELTA_THRESHOLD = 0.05;
    this.GAZE_DELTA_THRESHOLD = 0.12;
    this.GRACE_PERIOD_SEC = 2.0;

    // Baselines from Calibration
    this.neutralYaw = 0;
    this.neutralPitch = 0;
    this.neutralMouthRatio = 0.08;
    this.neutralGazeH = 0.5;
    this.neutralGazeV = 0.5;
    this.isCalibrated = false;

    // Calibration accumulator (first 6 stable centered frames)
    this.calibrationSamples = [];
    this.CALIBRATION_SAMPLE_COUNT = 6;

    // Exponential Smoothing (EMA) state to eliminate jitter
    this.smoothedYaw = null;
    this.smoothedPitch = null;
    this.smoothedGazeH = null;
    this.smoothedGazeV = null;
    this.SMOOTH_ALPHA = 0.4; // 0.4 current + 0.6 history

    // Timers & State
    this.headViolationStart = null;
    this.mouthViolationStart = null;
    this.gazeViolationStart = null;
    this.noFaceViolationStart = null;

    // Episode-based Incident State Machine
    this.currentEpisode = null;
    this._activeSecurityEpisode = null;
    this._lastSecurityIncidentAt = 0;
    this._boundListeners = null;

    this.totalViolationsCount = options.initialViolationsCount || 0;
    this.totalViolationTimeSec = options.initialViolationTimeSec || 0;
    this.lastFrameTime = performance.now();

    this.ws = null;
    this.isMonitoring = false;
    this.faceMesh = null;
    this.camera = null;
    this.lastSnapshotTime = 0;
  }

  // Check if user is on mobile
  static isMobileDevice() {
    return /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent) || window.innerWidth < 768;
  }

  // Initialize MediaPipe and Camera
  async initialize() {
    // Always attach WebSocket and Browser Security Guards first so tab/focus/fullscreen tracking never breaks
    if (this.attemptId) {
      this._initWebSocket();
    }
    this._attachSecurityListeners();

    try {
      if (!window.FaceMesh) {
        console.warn("MediaPipe FaceMesh script not loaded yet, waiting...");
        await this._loadScript("https://cdn.jsdelivr.net/npm/@mediapipe/face_mesh/face_mesh.js");
        await this._loadScript("https://cdn.jsdelivr.net/npm/@mediapipe/camera_utils/camera_utils.js");
      }

      this.faceMesh = new window.FaceMesh({
        locateFile: (file) => `https://cdn.jsdelivr.net/npm/@mediapipe/face_mesh/${file}`,
      });

      this.faceMesh.setOptions({
        maxNumFaces: 1,
        refineLandmarks: true,
        minDetectionConfidence: 0.5,
        minTrackingConfidence: 0.5,
      });

      this.faceMesh.onResults((results) => this._onMeshResults(results));

      // Request Webcam Stream
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 640, height: 480, facingMode: "user" },
        audio: false
      });
      this.video.srcObject = stream;
      await this.video.play();

      // Start Camera Loop
      let meshErrorLogged = false;
      this.camera = new window.Camera(this.video, {
        onFrame: async () => {
          if (this.isMonitoring || !this.isCalibrated) {
            try {
              await this.faceMesh.send({ image: this.video });
            } catch (err) {
              if (!meshErrorLogged) {
                meshErrorLogged = true;
                console.error("MediaPipe FaceMesh execution failed:", err);
              }
            }
          }
        },
        width: 640,
        height: 480
      });
      this.camera.start();
    } catch (err) {
      console.error("Camera / MediaPipe initialization failed:", err);
      if (this.onTelemetryUpdate) {
        this.onTelemetryUpdate({
          detected: false,
          status: "WARNING",
          totalViolationsCount: this.totalViolationsCount,
          totalViolationTimeSec: Math.round(this.totalViolationTimeSec),
          error: err ? String(err.message || err) : "init_error"
        });
      }
    }
  }

  _loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  static formatViolationLabel(eventType) {
    const labels = {
      "HEAD_TURN": "انحراف زاویه سر (Head Turn)",
      "SPEAKING": "حرکت لب و تکلم (Speaking)",
      "GAZE_OFF": "انحراف زاویه نگاه (Gaze Deviation)",
      "GAZE": "انحراف زاویه نگاه (Gaze Deviation)",
      "NO_FACE": "عدم حضور چهره در کادر (No Face)",
      "TAB_SWITCH": "خروج از تب مرورگر (Tab Switch)",
      "WINDOW_BLUR": "خروج پنجره آزمون از فوکوس (Window Blur)",
      "FULLSCREEN_EXIT": "خروج از تمام‌صفحه (Fullscreen Exit)"
    };
    if (labels[eventType]) return labels[eventType];
    if (typeof eventType === "string" && eventType.includes("_AND_")) {
      return eventType.split("_AND_").map(part => labels[part] || part).join(" + ");
    }
    return eventType || "تخلف نامشخص";
  }

  _initWebSocket() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host;
    this.ws = new WebSocket(`${protocol}//${host}/ws/proctor/${this.attemptId}`);

    this.ws.onopen = () => console.log("Proctor WebSocket connected for attempt:", this.attemptId);
    this.ws.onclose = () => console.log("Proctor WebSocket disconnected");
  }

  // Perform 4-second calibration to set baseline
  calibrateFromCurrentPose(landmarks) {
    const pose = this._calculatePose(landmarks);
    const mouth = this._calculateMouthRatio(landmarks);
    const gaze = this._calculateGaze(landmarks);

    this.neutralYaw = pose.yaw;
    this.neutralPitch = pose.pitch;
    this.neutralMouthRatio = mouth;
    this.neutralGazeH = gaze.h;
    this.neutralGazeV = gaze.v;
    this.isCalibrated = true;
  }

  _onMeshResults(results) {
    const now = performance.now();
    const dt = (now - this.lastFrameTime) / 1000;
    this.lastFrameTime = now;

    if (!results.multiFaceLandmarks || results.multiFaceLandmarks.length === 0) {
      this._handleNoFace(dt);
      return;
    }

    // Reset no-face timer when face is present
    this.noFaceViolationStart = null;
    if (this.currentEpisode && this.currentEpisode.eventType === "NO_FACE") {
      const currentTimeSec = now / 1000;
      const durationSec = Math.max(2.0, Math.round((currentTimeSec - this.currentEpisode.startSec) * 10) / 10);
      this._finishViolationEpisode(this.currentEpisode, durationSec);
      this.currentEpisode = null;
    }

    const landmarks = results.multiFaceLandmarks[0];

    // Compute raw metrics for this frame
    const pose = this._calculatePose(landmarks);
    const mouthRatio = this._calculateMouthRatio(landmarks);
    const gaze = this._calculateGaze(landmarks);

    // Multi-frame Auto-Calibration: Accumulate centered stable frames to form the individual user baseline
    if (!this.isCalibrated) {
      if (Math.abs(pose.yaw) <= 25 && Math.abs(pose.pitch) <= 25) {
        this.calibrationSamples.push({
          yaw: pose.yaw,
          pitch: pose.pitch,
          mouth: mouthRatio,
          gazeH: gaze.h,
          gazeV: gaze.v
        });
      }

      if (this.calibrationSamples.length >= this.CALIBRATION_SAMPLE_COUNT) {
        const sum = this.calibrationSamples.reduce((acc, s) => ({
          yaw: acc.yaw + s.yaw,
          pitch: acc.pitch + s.pitch,
          mouth: acc.mouth + s.mouth,
          gazeH: acc.gazeH + s.gazeH,
          gazeV: acc.gazeV + s.gazeV
        }), { yaw: 0, pitch: 0, mouth: 0, gazeH: 0, gazeV: 0 });

        const count = this.calibrationSamples.length;
        this.neutralYaw = sum.yaw / count;
        this.neutralPitch = sum.pitch / count;
        this.neutralMouthRatio = sum.mouth / count;
        this.neutralGazeH = sum.gazeH / count;
        this.neutralGazeV = sum.gazeV / count;
        this.isCalibrated = true;
        console.log("Proctor AI Auto-Calibrated Baseline:", {
          yaw: this.neutralYaw.toFixed(1),
          pitch: this.neutralPitch.toFixed(1),
          gazeH: this.neutralGazeH.toFixed(3),
          gazeV: this.neutralGazeV.toFixed(3)
        });
      }
      return;
    }

    // Compute net deltas relative to user's calibrated baseline
    const netYaw = pose.yaw - this.neutralYaw;
    const netPitch = pose.pitch - this.neutralPitch;
    const mouthDelta = mouthRatio - this.neutralMouthRatio;
    const gazeDelta = Math.max(Math.abs(gaze.h - this.neutralGazeH), Math.abs(gaze.v - this.neutralGazeV));

    // Evaluate Violations against Thresholds
    const activeViolations = {
      head: Math.abs(netYaw) > this.YAW_THRESHOLD || Math.abs(netPitch) > this.PITCH_THRESHOLD,
      mouth: mouthDelta > this.MOUTH_RATIO_DELTA_THRESHOLD,
      gaze: gazeDelta > this.GAZE_DELTA_THRESHOLD
    };

    let confirmedAlarm = null;
    const currentTimeSec = now / 1000;

    // Head violation timing
    if (activeViolations.head) {
      if (!this.headViolationStart) this.headViolationStart = currentTimeSec;
      if (currentTimeSec - this.headViolationStart >= this.GRACE_PERIOD_SEC) {
        confirmedAlarm = "HEAD_TURN";
      }
    } else {
      this.headViolationStart = null;
    }

    // Mouth violation timing
    if (activeViolations.mouth) {
      if (!this.mouthViolationStart) this.mouthViolationStart = currentTimeSec;
      if (currentTimeSec - this.mouthViolationStart >= this.GRACE_PERIOD_SEC) {
        confirmedAlarm = confirmedAlarm ? confirmedAlarm + "_AND_SPEAKING" : "SPEAKING";
      }
    } else {
      this.mouthViolationStart = null;
    }

    // Gaze violation timing
    if (activeViolations.gaze) {
      if (!this.gazeViolationStart) this.gazeViolationStart = currentTimeSec;
      if (currentTimeSec - this.gazeViolationStart >= this.GRACE_PERIOD_SEC) {
        confirmedAlarm = confirmedAlarm ? confirmedAlarm + "_AND_GAZE" : "GAZE_OFF";
      }
    } else {
      this.gazeViolationStart = null;
    }

    const isAnyActive = activeViolations.head || activeViolations.mouth || activeViolations.gaze;
    if (isAnyActive) {
      this.totalViolationTimeSec += dt;
    }

    const telemetry = {
      detected: true,
      netYaw: Math.round(netYaw),
      netPitch: Math.round(netPitch),
      mouthDelta: Number(mouthDelta.toFixed(3)),
      gazeDelta: Number(gazeDelta.toFixed(3)),
      status: confirmedAlarm ? "VIOLATION" : (isAnyActive ? "WARNING" : "SAFE"),
      activeViolations,
      violationType: confirmedAlarm,
      totalViolationsCount: this.totalViolationsCount,
      totalViolationTimeSec: Math.round(this.totalViolationTimeSec)
    };

    // =========================================================
    // Episode-Based State Machine (Fix for 600 Accumulated Count)
    // =========================================================
    if (confirmedAlarm) {
      if (!this.currentEpisode) {
        // --- 1. Transition into New Violation Episode (COUNT +1 ONLY ONCE) ---
        this.totalViolationsCount++;
        telemetry.totalViolationsCount = this.totalViolationsCount;

        this.currentEpisode = {
          eventType: confirmedAlarm,
          startSec: currentTimeSec - this.GRACE_PERIOD_SEC,
          peakYaw: Math.round(netYaw),
          peakPitch: Math.round(netPitch),
          peakGaze: Number(gazeDelta.toFixed(3)),
          eventId: null,
          finished: false,
          durationSec: null
        };

        this._startViolationEpisode(confirmedAlarm, telemetry, this.currentEpisode);
      } else {
        // --- 2. Continuing Ongoing Episode: Track peak metrics ---
        if (Math.abs(netYaw) > Math.abs(this.currentEpisode.peakYaw)) {
          this.currentEpisode.peakYaw = Math.round(netYaw);
        }
        if (Math.abs(netPitch) > Math.abs(this.currentEpisode.peakPitch)) {
          this.currentEpisode.peakPitch = Math.round(netPitch);
        }
      }
    } else {
      // --- 3. Return to Normal: End Violation Episode ---
      if (this.currentEpisode && this.currentEpisode.eventType !== "NO_FACE") {
        const durationSec = Math.max(2.0, Math.round((currentTimeSec - this.currentEpisode.startSec) * 10) / 10);
        this._finishViolationEpisode(this.currentEpisode, durationSec);
        this.currentEpisode = null;
      }
    }

    if (this.onTelemetryUpdate) {
      this.onTelemetryUpdate(telemetry);
    }

    // Stream telemetry to Professor via WebSocket
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(telemetry));
    }
  }

  _calculatePose(lm) {
    // 6 Canonical 3D Face Mesh Landmarks:
    // 1: Nose tip, 152: Chin, 33: Right eye outer corner, 263: Left eye outer corner,
    // 57: Right mouth corner, 287: Left mouth corner
    const nose = lm[1];
    const chin = lm[152];
    const rightEye = lm[33];
    const leftEye = lm[263];
    const rightMouth = lm[57];
    const leftMouth = lm[287];

    // Eye midpoint & interocular distance
    const eyeMidX = (leftEye.x + rightEye.x) / 2;
    const eyeMidY = (leftEye.y + rightEye.y) / 2;
    const eyeDist = Math.hypot(leftEye.x - rightEye.x, leftEye.y - rightEye.y);

    // Mouth midpoint
    const mouthMidX = (leftMouth.x + rightMouth.x) / 2;
    const mouthMidY = (leftMouth.y + rightMouth.y) / 2;

    // Face symmetry line (Eye midpoint -> Chin)
    const faceAxisX = chin.x - eyeMidX;
    const faceAxisY = chin.y - eyeMidY;
    const faceAxisLen = Math.hypot(faceAxisX, faceAxisY);

    let rawYaw = 0;
    let rawPitch = 0;

    if (eyeDist > 0.001) {
      // Yaw: horizontal displacement of nose relative to eye midpoint, scaled by eye span
      // Multiplied by 75 to map to clinical degree scale (-90 to +90)
      rawYaw = ((nose.x - eyeMidX) / eyeDist) * 75;
    }

    if (faceAxisLen > 0.001) {
      // Pitch: vertical displacement of nose along face axis relative to expected proportion (~0.35 of face height)
      const noseDistFromEye = nose.y - eyeMidY;
      const pitchRatio = (noseDistFromEye / faceAxisLen) - 0.35;
      rawPitch = pitchRatio * 90;
    }

    // Apply Exponential Moving Average (EMA) smoothing to eliminate webcam jitter
    if (this.smoothedYaw === null) {
      this.smoothedYaw = rawYaw;
      this.smoothedPitch = rawPitch;
    } else {
      this.smoothedYaw = this.SMOOTH_ALPHA * rawYaw + (1 - this.SMOOTH_ALPHA) * this.smoothedYaw;
      this.smoothedPitch = this.SMOOTH_ALPHA * rawPitch + (1 - this.SMOOTH_ALPHA) * this.smoothedPitch;
    }

    return { yaw: this.smoothedYaw, pitch: this.smoothedPitch };
  }

  _calculateMouthRatio(lm) {
    const topLip = lm[13];
    const bottomLip = lm[14];
    const leftEye = lm[263];
    const rightEye = lm[33];

    const mouthDist = Math.abs(bottomLip.y - topLip.y);
    const eyeDist = Math.abs(leftEye.x - rightEye.x);
    return eyeDist > 0 ? mouthDist / eyeDist : 0;
  }

  _calculateGaze(lm) {
    try {
      // Right Eye (from student perspective): inner=133, outer=33, iris=473, top=159, bottom=145
      const rInner = lm[133], rOuter = lm[33], rIris = lm[473];
      const minX1 = Math.min(rInner.x, rOuter.x), maxX1 = Math.max(rInner.x, rOuter.x);
      const spanX1 = maxX1 - minX1;
      const ratioH1 = spanX1 > 0 ? (rIris.x - minX1) / spanX1 : 0.5;

      const rTop = lm[159], rBottom = lm[145];
      const minY1 = Math.min(rTop.y, rBottom.y), maxY1 = Math.max(rTop.y, rBottom.y);
      const spanY1 = maxY1 - minY1;
      const ratioV1 = spanY1 > 0 ? (rIris.y - minY1) / spanY1 : 0.5;

      // Left Eye (from student perspective): inner=362, outer=263, iris=468, top=386, bottom=374
      const lInner = lm[362], lOuter = lm[263], lIris = lm[468];
      const minX2 = Math.min(lInner.x, lOuter.x), maxX2 = Math.max(lInner.x, lOuter.x);
      const spanX2 = maxX2 - minX2;
      const ratioH2 = spanX2 > 0 ? (lIris.x - minX2) / spanX2 : 0.5;

      const lTop = lm[386], lBottom = lm[374];
      const minY2 = Math.min(lTop.y, lBottom.y), maxY2 = Math.max(lTop.y, lBottom.y);
      const spanY2 = maxY2 - minY2;
      const ratioV2 = spanY2 > 0 ? (lIris.y - minY2) / spanY2 : 0.5;

      // Dual-eye balanced average
      const rawH = (ratioH1 + ratioH2) / 2;
      const rawV = (ratioV1 + ratioV2) / 2;

      // Apply EMA smoothing to gaze
      if (this.smoothedGazeH === null) {
        this.smoothedGazeH = rawH;
        this.smoothedGazeV = rawV;
      } else {
        this.smoothedGazeH = this.SMOOTH_ALPHA * rawH + (1 - this.SMOOTH_ALPHA) * this.smoothedGazeH;
        this.smoothedGazeV = this.SMOOTH_ALPHA * rawV + (1 - this.SMOOTH_ALPHA) * this.smoothedGazeV;
      }

      return {
        h: this.smoothedGazeH,
        v: this.smoothedGazeV
      };
    } catch (e) {
      return { h: 0.5, v: 0.5 };
    }
  }

  _handleNoFace(dt) {
    const now = performance.now();
    const currentTimeSec = now / 1000;
    this.totalViolationTimeSec += dt;

    if (!this.noFaceViolationStart) {
      this.noFaceViolationStart = currentTimeSec;
    }

    let confirmedAlarm = null;
    if (currentTimeSec - this.noFaceViolationStart >= this.GRACE_PERIOD_SEC) {
      confirmedAlarm = "NO_FACE";
    }

    if (confirmedAlarm) {
      if (this.currentEpisode && this.currentEpisode.eventType !== "NO_FACE") {
        const durationSec = Math.max(2.0, Math.round((currentTimeSec - this.currentEpisode.startSec) * 10) / 10);
        this._finishViolationEpisode(this.currentEpisode, durationSec);
        this.currentEpisode = null;
      }
      if (!this.currentEpisode) {
        this.totalViolationsCount++;
        this.currentEpisode = {
          eventType: "NO_FACE",
          startSec: currentTimeSec - this.GRACE_PERIOD_SEC,
          eventId: null,
          finished: false,
          durationSec: null
        };
        this._startViolationEpisode("NO_FACE", { netYaw: 0, netPitch: 0, gazeDelta: 0, mouthDelta: 0 }, this.currentEpisode);
      }
    }

    const telemetry = {
      detected: false,
      netYaw: 0,
      netPitch: 0,
      mouthDelta: 0,
      gazeDelta: 0,
      status: confirmedAlarm ? "VIOLATION" : "WARNING",
      violationType: confirmedAlarm,
      totalViolationsCount: this.totalViolationsCount,
      totalViolationTimeSec: Math.round(this.totalViolationTimeSec)
    };

    if (this.onTelemetryUpdate) this.onTelemetryUpdate(telemetry);
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(telemetry));
    }
  }

  // Triggered once when a new violation episode is confirmed
  async _startViolationEpisode(eventType, telemetry, episode = this.currentEpisode) {
    if (this.onViolationAlert) {
      this.onViolationAlert(eventType);
    }
    const eventId = await this._captureAndUploadSnapshot(eventType, telemetry);
    if (episode && eventId) {
      episode.eventId = eventId;
      if (episode.finished && episode.durationSec !== null && episode.durationSec !== undefined) {
        await this._finishViolationEpisode(episode, episode.durationSec);
      }
    }
  }

  // Finalizes the episode duration when user returns to normal
  async _finishViolationEpisode(episode, durationSec) {
    if (!episode) return;
    episode.finished = true;
    episode.durationSec = durationSec;
    if (!episode.eventId) return;
    try {
      await fetch(`/api/proctor/event/${episode.eventId}`, {
        method: "PATCH",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ duration_sec: durationSec })
      });
    } catch (err) {
      console.warn("Failed to update violation duration:", err);
    }
  }

  // Render high-res snapshot with forensic HUD watermark
  _renderAnnotatedSnapshot(eventType, telemetry) {
    const width = 640;
    const height = 480;
    this.canvas.width = width;
    this.canvas.height = height;
    const ctx = this.ctx;
    if (!ctx) return;

    ctx.save();
    // 1. Draw raw video frame
    ctx.drawImage(this.video, 0, 0, width, height);

    // 2. Semi-transparent dark header banner
    ctx.fillStyle = "rgba(15, 23, 42, 0.88)";
    ctx.fillRect(0, 0, width, 52);

    // 3. Red Stamp: مستند تخلف
    ctx.fillStyle = "#e11d48";
    ctx.fillRect(10, 8, 140, 36);
    ctx.fillStyle = "#ffffff";
    ctx.font = "bold 13px 'Vazirmatn', sans-serif, Arial";
    ctx.textAlign = "center";
    ctx.fillText("🚨 مستند تخلف", 80, 31);

    // 4. Violation Title & Time
    const title = ClientProctorAI.formatViolationLabel(eventType);
    ctx.textAlign = "right";
    ctx.fillStyle = "#ffffff";
    ctx.font = "bold 13px 'Vazirmatn', sans-serif, Arial";
    ctx.fillText(title, width - 14, 24);

    ctx.fillStyle = "#94a3b8";
    ctx.font = "11px 'Vazirmatn', sans-serif, Arial";
    const dateStr = new Date().toLocaleTimeString("fa-IR") + " | " + new Date().toISOString().split("T")[0];
    ctx.fillText(dateStr, width - 14, 42);

    // 5. Bottom Telemetry HUD Bar
    ctx.fillStyle = "rgba(15, 23, 42, 0.88)";
    ctx.fillRect(0, height - 38, width, 38);

    ctx.textAlign = "left";
    ctx.font = "bold 12px monospace";
    ctx.fillStyle = "#38bdf8";
    const netY = telemetry ? telemetry.netYaw : 0;
    const netP = telemetry ? telemetry.netPitch : 0;
    const gDelta = telemetry ? telemetry.gazeDelta : 0;
    const mDelta = telemetry ? telemetry.mouthDelta : 0;
    ctx.fillText(`YAW: ${netY > 0 ? "+" : ""}${netY}° (±16°) | PITCH: ${netP > 0 ? "+" : ""}${netP}°`, 14, height - 15);

    ctx.textAlign = "right";
    ctx.fillStyle = "#fbbf24";
    ctx.fillText(`GAZE Δ: ${gDelta} | MOUTH Δ: ${mDelta}`, width - 14, height - 15);

    // 6. Red Border around frame
    ctx.strokeStyle = "#e11d48";
    ctx.lineWidth = 4;
    ctx.strokeRect(0, 0, width, height);

    ctx.restore();
  }

  // Capture canvas image with HUD annotation and upload event to server (never drop event if snapshot unavailable)
  async _captureAndUploadSnapshot(eventType, telemetry, description = null) {
    if (!this.attemptId) return null;

    let blob = null;
    if (this.canvas && this.video && this.video.readyState >= 2 && this.video.videoWidth > 0) {
      try {
        this._renderAnnotatedSnapshot(eventType, telemetry);
        blob = await new Promise((resolve) => {
          this.canvas.toBlob((b) => resolve(b), "image/jpeg", 0.85);
        });
      } catch (err) {
        console.warn("Snapshot capture skipped:", err);
      }
    }

    const formData = new FormData();
    formData.append("attempt_id", this.attemptId);
    formData.append("event_type", eventType);
    formData.append("severity", "WARNING");
    formData.append("duration_sec", 2.0); // Initial duration
    formData.append("net_yaw", telemetry && telemetry.netYaw != null ? telemetry.netYaw : 0);
    formData.append("net_pitch", telemetry && telemetry.netPitch != null ? telemetry.netPitch : 0);
    formData.append("gaze_delta", telemetry && telemetry.gazeDelta != null ? telemetry.gazeDelta : 0);
    formData.append("mouth_delta", telemetry && telemetry.mouthDelta != null ? telemetry.mouthDelta : 0);
    if (description) formData.append("description", description);
    if (blob) {
      formData.append("snapshot", blob, `snap_${Date.now()}.jpg`);
    }

    try {
      const res = await fetch("/api/proctor/event", {
        method: "POST",
        credentials: "same-origin",
        body: formData
      });
      if (res.ok) {
        const data = await res.json();
        return data.event_id || null;
      }
    } catch (err) {
      console.error("Failed to upload proctor event:", err);
    }
    return null;
  }

  // Attach Browser Security Listeners (Anti-Cheating Integrity)
  _attachSecurityListeners() {
    if (this._boundListeners) return;

    const onVisibilityChange = () => {
      if (!this.isMonitoring) return;
      if (document.hidden) {
        this._recordSecurityIncident("TAB_SWITCH", "دانشجو تب مرورگر را تغییر داد یا پنجره را پنهان کرد.");
      } else {
        this._finishActiveSecurityEpisode();
      }
    };

    const onWindowBlur = () => {
      if (!this.isMonitoring) return;
      const nowMs = performance.now();
      if (document.hidden || (nowMs - this._lastSecurityIncidentAt) < 1500) {
        return;
      }
      this._recordSecurityIncident("WINDOW_BLUR", "پنجره آزمون از فوکوس خارج شد.");
    };

    const onWindowFocus = () => {
      if (!this.isMonitoring) return;
      if (!document.hidden && this._activeSecurityEpisode && this._activeSecurityEpisode.eventType !== "FULLSCREEN_EXIT") {
        this._finishActiveSecurityEpisode();
      }
    };

    const onFullscreenChange = () => {
      if (!this.isMonitoring) return;
      if (!document.fullscreenElement) {
        this._recordSecurityIncident("FULLSCREEN_EXIT", "دانشجو از حالت تمام‌صفحه خارج شد.");
      } else if (this._activeSecurityEpisode && this._activeSecurityEpisode.eventType === "FULLSCREEN_EXIT") {
        this._finishActiveSecurityEpisode();
      }
    };

    const preventAction = (e) => {
      if (this.isMonitoring) e.preventDefault();
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("blur", onWindowBlur);
    window.addEventListener("focus", onWindowFocus);
    document.addEventListener("fullscreenchange", onFullscreenChange);
    document.addEventListener("contextmenu", preventAction);
    document.addEventListener("copy", preventAction);
    document.addEventListener("cut", preventAction);

    this._boundListeners = {
      onVisibilityChange,
      onWindowBlur,
      onWindowFocus,
      onFullscreenChange,
      preventAction
    };
  }

  _finishActiveSecurityEpisode() {
    if (!this._activeSecurityEpisode) return;
    const ep = this._activeSecurityEpisode;
    this._activeSecurityEpisode = null;
    const elapsedSec = Math.max(0, (performance.now() / 1000) - ep.startSec);
    this.totalViolationTimeSec += elapsedSec;
    const durationSec = Math.max(2.0, Math.round(elapsedSec * 10) / 10);
    this._finishViolationEpisode(ep, durationSec);
  }

  _recordSecurityIncident(type, description) {
    const nowMs = performance.now();
    if (this._activeSecurityEpisode) {
      if (this._activeSecurityEpisode.eventType === type || (nowMs - this._lastSecurityIncidentAt) < 1500) {
        return;
      }
      this._finishActiveSecurityEpisode();
    }

    this._lastSecurityIncidentAt = nowMs;
    this.totalViolationsCount++;
    if (this.onViolationAlert) this.onViolationAlert(type, description);

    const ep = {
      eventType: type,
      startSec: nowMs / 1000,
      eventId: null,
      finished: false,
      durationSec: null
    };
    this._activeSecurityEpisode = ep;

    // Upload snapshot with security incident watermark and store eventId reliably
    this._captureAndUploadSnapshot(type, { netYaw: 0, netPitch: 0, gazeDelta: 0, mouthDelta: 0 }, description).then((eventId) => {
      if (eventId) {
        ep.eventId = eventId;
        if (ep.finished && ep.durationSec !== null && ep.durationSec !== undefined) {
          this._finishViolationEpisode(ep, ep.durationSec);
        }
      }
    });

    const secTelemetry = {
      detected: true,
      netYaw: 0,
      netPitch: 0,
      status: "VIOLATION",
      violationType: type,
      description: description,
      totalViolationsCount: this.totalViolationsCount,
      totalViolationTimeSec: Math.round(this.totalViolationTimeSec)
    };

    if (this.onTelemetryUpdate) {
      this.onTelemetryUpdate(secTelemetry);
    }
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(secTelemetry));
    }
  }

  startMonitoring() {
    this.isMonitoring = true;
  }

  stopMonitoring() {
    this.isMonitoring = false;
    if (this.currentEpisode) {
      const now = performance.now() / 1000;
      const durationSec = Math.max(2.0, Math.round((now - this.currentEpisode.startSec) * 10) / 10);
      this._finishViolationEpisode(this.currentEpisode, durationSec);
      this.currentEpisode = null;
    }
    this._finishActiveSecurityEpisode();

    if (this._boundListeners) {
      document.removeEventListener("visibilitychange", this._boundListeners.onVisibilityChange);
      window.removeEventListener("blur", this._boundListeners.onWindowBlur);
      window.removeEventListener("focus", this._boundListeners.onWindowFocus);
      document.removeEventListener("fullscreenchange", this._boundListeners.onFullscreenChange);
      document.removeEventListener("contextmenu", this._boundListeners.preventAction);
      document.removeEventListener("copy", this._boundListeners.preventAction);
      document.removeEventListener("cut", this._boundListeners.preventAction);
      this._boundListeners = null;
    }

    if (this.camera) this.camera.stop();
    if (this.video && this.video.srcObject) {
      this.video.srcObject.getTracks().forEach(t => t.stop());
    }
    if (this.ws) {
      this.ws.close();
    }
  }
}

window.ClientProctorAI = ClientProctorAI;
