/**
 * Main Application Logic for Dental Periodontics Exam & Proctoring System.
 * Connects Frontend UI with FastAPI Backend and ClientProctorAI Engine.
 */

// Global State
let currentUser = null;
let currentAuthMode = "login"; // "login" | "register"
let activeExam = null;
let currentAttemptId = null;
let proctorEngine = null;
let liveWallSocket = null;
let examTimerSeconds = 0;
let examTimerInterval = null;
let calibrationTimer = null;
let dynamicQuestions = [];
let profExamsMap = {};
let profCoursesList = [];
let studentExamsMap = {};
let pendingExamId = null;
let attemptEventsMap = {};
let liveStudentsMap = {};
let liveWallFilter = "ALL";
let liveWallMode = "EXAM"; // "EXAM" or "ALL"
let liveWallAlerts = [];
let supervisorAudioEnabled = true;
let supervisorAudioCtx = null;
let lastSupervisorBeepAt = 0;
let adminAllUsers = [];

const ROLE_ROUTE_PATHS = {
  STUDENT: "/student",
  PROFESSOR: "/professor",
  ADMIN: "/admin",
};

function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// API Base Helper (session uses HttpOnly cookie automatically)
function apiHeaders() {
  return { "Content-Type": "application/json" };
}

// ---------------------------------------------------------
// 1. App Startup, Unified Gateway & View Management
// ---------------------------------------------------------
document.addEventListener("DOMContentLoaded", async () => {
  try { localStorage.removeItem("perio_token"); } catch (e) {}
  onRegisterRoleChange();
  await checkCurrentUser();
});

function clearAuthAlerts() {
  const errEl = document.getElementById("login-alert");
  const okEl = document.getElementById("auth-success-alert");
  if (errEl) errEl.style.display = "none";
  if (okEl) okEl.style.display = "none";
}

function onRegisterRoleChange() {
  const roleSel = document.getElementById("reg-role-select");
  const regRole = roleSel ? roleSel.value : "STUDENT";
  const setText = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
  const codeInput = document.getElementById("reg-role-code");
  const rankInput = document.getElementById("reg-academic-rank");
  const inviteGroup = document.getElementById("reg-invite-group");

  if (regRole === "PROFESSOR") {
    setText("reg-code-label", "کد استادی / پرسنلی:");
    setText("reg-rank-label", "مرتبه علمی:");
    setText("reg-submit-btn", "ثبت درخواست / عضویت هیئت علمی");
    if (codeInput) codeInput.placeholder = "مثال: PRF-1005";
    if (rankInput) rankInput.placeholder = "مثال: استادیار بخش پریودانتیکس";
    if (inviteGroup) inviteGroup.style.display = "block";
  } else {
    setText("reg-code-label", "شماره دانشجویی:");
    setText("reg-rank-label", "مقطع / ورودی تحصیلی:");
    setText("reg-submit-btn", "ثبت‌نام و ورود به پرتال دانشجو");
    if (codeInput) codeInput.placeholder = "مثال: 4021122334";
    if (rankInput) rankInput.placeholder = "مثال: دکتری عمومی - ورودی ۱۴۰۱";
    if (inviteGroup) inviteGroup.style.display = "none";
  }
}

function setAuthMode(mode) {
  currentAuthMode = mode === "register" ? "register" : "login";
  clearAuthAlerts();

  const loginForm = document.getElementById("login-form");
  const regForm = document.getElementById("register-form");
  const tabLogin = document.getElementById("tab-btn-login");
  const tabReg = document.getElementById("tab-btn-register");

  if (loginForm) loginForm.style.display = (currentAuthMode === "login") ? "block" : "none";
  if (regForm) regForm.style.display = (currentAuthMode === "register") ? "block" : "none";
  if (tabLogin) tabLogin.classList.toggle("active", currentAuthMode === "login");
  if (tabReg) tabReg.classList.toggle("active", currentAuthMode === "register");
  if (currentAuthMode === "register") onRegisterRoleChange();
}

function togglePasswordVisibility(inputId, btn) {
  const inp = document.getElementById(inputId);
  if (!inp) return;
  const isHidden = inp.type === "password";
  inp.type = isHidden ? "text" : "password";
  if (btn) btn.textContent = isHidden ? "🙈" : "👁️";
}

function showView(viewId) {
  const views = ["view-auth", "view-student", "view-exam-room", "view-professor", "view-admin"];
  views.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = (id === viewId) ? "block" : "none";
  });

  const navProfile = document.getElementById("user-nav-profile");

  if (currentUser && viewId !== "view-auth") {
    if (navProfile) navProfile.style.display = "flex";
    document.getElementById("nav-user-name").textContent = currentUser.full_name;
    const badge = document.getElementById("nav-user-role");
    badge.textContent = currentUser.role === "PROFESSOR" ? "استاد" : (currentUser.role === "ADMIN" ? "مدیر" : "دانشجو");
    badge.className = `role-badge role-${currentUser.role}`;
    const codeEl = document.getElementById("nav-user-code");
    if (codeEl) {
      if (currentUser.role === "STUDENT") {
        codeEl.textContent = `شماره دانشجویی: ${currentUser.student_code || currentUser.national_id}`;
      } else {
        codeEl.textContent = `کد پرسنلی: ${currentUser.employee_code || currentUser.national_id}`;
      }
    }
    hydratePortalSidebars();
  } else {
    if (navProfile) navProfile.style.display = "none";
  }
}

function hydratePortalSidebars() {
  if (!currentUser) return;
  const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val || "--"; };
  const initial = (currentUser.full_name || "ک").trim().charAt(0);
  if (currentUser.role === "STUDENT") {
    setTxt("stu-avatar", initial);
    setTxt("stu-sidebar-name", currentUser.full_name);
    setTxt("stu-sidebar-code", currentUser.student_code || currentUser.national_id);
    setTxt("stu-sidebar-nid", currentUser.national_id);
    setTxt("stu-sidebar-dept", currentUser.department || "پریودانتیکس");
    fillProfileForm("stu");
  } else if (currentUser.role === "PROFESSOR") {
    setTxt("prof-avatar", initial);
    setTxt("prof-sidebar-name", currentUser.full_name);
    setTxt("prof-sidebar-code", currentUser.employee_code || currentUser.national_id);
    setTxt("prof-sidebar-rank", currentUser.academic_rank || "عضو هیئت علمی");
    setTxt("prof-sidebar-dept", currentUser.department || "پریودانتیکس");
    fillProfileForm("prof");
  } else if (currentUser.role === "ADMIN") {
    setTxt("admin-avatar", initial);
    setTxt("admin-sidebar-name", currentUser.full_name);
    setTxt("admin-sidebar-code", currentUser.employee_code || currentUser.national_id);
    setTxt("admin-sidebar-dept", currentUser.department || "فناوری اطلاعات");
    fillProfileForm("admin");
  }
}

function fillProfileForm(prefix) {
  if (!currentUser) return;
  const setVal = (id, val) => { const el = document.getElementById(id); if (el) el.value = val || ""; };
  setVal(`${prefix}-prof-fullname`, currentUser.full_name);
  setVal(`${prefix}-prof-nid`, currentUser.national_id);
  setVal(`${prefix}-prof-email`, currentUser.email);
  setVal(`${prefix}-prof-phone`, currentUser.phone_number);
  setVal(`${prefix}-prof-dept`, currentUser.department);
  setVal(`${prefix}-prof-rank`, currentUser.academic_rank);
  if (prefix === "stu") setVal("stu-prof-code", currentUser.student_code || currentUser.national_id);
  if (prefix === "prof") setVal("prof-prof-code", currentUser.employee_code || currentUser.national_id);
  if (prefix === "admin") setVal("admin-prof-empcode", currentUser.employee_code || currentUser.national_id);
}

// ---------------------------------------------------------
// 2. Authentication, Registration & Personal Profile
// ---------------------------------------------------------
async function checkCurrentUser() {
  try {
    const res = await fetch("/api/auth/me", { headers: apiHeaders(), credentials: "same-origin" });
    if (res.ok) {
      currentUser = await res.json();
      routeUserDashboard();
    } else {
      currentUser = null;
      showView("view-auth");
    }
  } catch (err) {
    console.error("Auth check failed:", err);
    currentUser = null;
    showView("view-auth");
  }
}

function routeUserDashboard() {
  if (!currentUser) return showView("view-auth");
  const targetPath = ROLE_ROUTE_PATHS[currentUser.role];
  if (targetPath && window.history && window.history.replaceState) {
    window.history.replaceState(null, "", targetPath);
  }
  if (currentUser.role === "STUDENT") {
    showView("view-student");
    showStudentTab("exams");
  } else if (currentUser.role === "PROFESSOR") {
    showView("view-professor");
    const profSidebar = document.getElementById("prof-sidebar");
    if (profSidebar) profSidebar.style.display = "block";
    showProfExamsTab();
  } else if (currentUser.role === "ADMIN") {
    showView("view-admin");
    showAdminTab("overview");
  }
}

async function handleLogin(e) {
  e.preventDefault();
  const identifier = document.getElementById("login-national-id").value.trim();
  const password = document.getElementById("login-password").value;
  const alertEl = document.getElementById("login-alert");
  clearAuthAlerts();

  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        identifier: identifier,
        national_id: identifier,
        password: password,
      })
    });

    const data = await res.json();
    if (!res.ok) {
      alertEl.textContent = data.detail || "خطا در ورود به سامانه";
      alertEl.style.display = "block";
      return;
    }

    currentUser = data.user;
    document.getElementById("login-password").value = "";
    routeUserDashboard();
  } catch (err) {
    alertEl.textContent = "خطا در برقراری ارتباط با سرور";
    alertEl.style.display = "block";
  }
}

async function handleRegister(e) {
  e.preventDefault();
  clearAuthAlerts();
  const alertEl = document.getElementById("login-alert");
  const okEl = document.getElementById("auth-success-alert");

  const password = document.getElementById("reg-password").value;
  const confirmPass = document.getElementById("reg-password-confirm").value;
  if (password !== confirmPass) {
    alertEl.textContent = "رمز عبور و تکرار آن یکسان نیستند.";
    alertEl.style.display = "block";
    return;
  }

  const regRole = document.getElementById("reg-role-select")?.value || "STUDENT";
  const roleCode = document.getElementById("reg-role-code").value.trim();
  const payload = {
    role: regRole,
    full_name: document.getElementById("reg-full-name").value.trim(),
    national_id: document.getElementById("reg-national-id").value.trim(),
    email: document.getElementById("reg-email").value.trim(),
    phone_number: document.getElementById("reg-phone").value.trim(),
    department: document.getElementById("reg-department").value.trim(),
    academic_rank: document.getElementById("reg-academic-rank").value.trim(),
    password: password,
    student_code: regRole === "STUDENT" ? roleCode : null,
    employee_code: regRole === "PROFESSOR" ? roleCode : null,
    invite_code: regRole === "PROFESSOR" ? document.getElementById("reg-invite-code").value.trim() : null,
  };

  try {
    const res = await fetch("/api/auth/register", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      alertEl.textContent = data.detail || "خطا در ثبت‌نام کاربر";
      alertEl.style.display = "block";
      return;
    }

    document.getElementById("register-form").reset();
    if (data.pending_approval || !data.access_token) {
      setAuthMode("login");
      okEl.textContent = data.message || "ثبت‌نام انجام شد و در انتظار تأیید مدیر سامانه است.";
      okEl.style.display = "block";
      return;
    }

    currentUser = data.user;
    routeUserDashboard();
  } catch (err) {
    alertEl.textContent = "خطا در برقراری ارتباط با سرور هنگام ثبت‌نام";
    alertEl.style.display = "block";
  }
}

async function handleProfileSave(e, prefix) {
  e.preventDefault();
  const payload = {
    full_name: document.getElementById(`${prefix}-prof-fullname`).value.trim(),
    email: document.getElementById(`${prefix}-prof-email`).value.trim(),
    phone_number: document.getElementById(`${prefix}-prof-phone`).value.trim(),
    department: document.getElementById(`${prefix}-prof-dept`).value.trim(),
    academic_rank: document.getElementById(`${prefix}-prof-rank`).value.trim(),
  };
  try {
    const res = await fetch("/api/auth/profile", {
      method: "PATCH",
      headers: apiHeaders(),
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در ذخیره پروفایل");
      return;
    }
    currentUser = data.user;
    document.getElementById("nav-user-name").textContent = currentUser.full_name;
    hydratePortalSidebars();
    alert("✅ اطلاعات پروفایل شخصی شما با موفقیت به‌روزرسانی شد.");
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function handleChangePassword(e, prefix) {
  e.preventDefault();
  const current_password = document.getElementById(`${prefix}-pass-current`).value;
  const new_password = document.getElementById(`${prefix}-pass-new`).value;
  const confirm = document.getElementById(`${prefix}-pass-confirm`).value;

  if (new_password !== confirm) {
    alert("رمز عبور جدید و تکرار آن یکسان نیستند.");
    return;
  }

  try {
    const res = await fetch("/api/auth/change-password", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ current_password, new_password }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در تغییر رمز عبور");
      return;
    }
    document.getElementById(`${prefix}-password-form`).reset();
    alert("✅ رمز عبور شما با موفقیت تغییر یافت.");
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

function logout() {
  currentUser = null;
  try { localStorage.removeItem("perio_token"); } catch (e) {}
  fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
  if (proctorEngine) proctorEngine.stopMonitoring();
  if (liveWallSocket) liveWallSocket.close();
  if (window.history && window.history.replaceState) {
    window.history.replaceState(null, "", "/");
  }
  setAuthMode("login");
  showView("view-auth");
}


// ---------------------------------------------------------
// 3. Student Dashboard, History & Exam Taking Flow
// ---------------------------------------------------------
function showStudentTab(tabKey) {
  const tabs = ["exams", "history", "profile"];
  tabs.forEach(k => {
    const el = document.getElementById(`student-tab-${k}`);
    const btn = document.getElementById(`stu-nav-${k}`);
    if (el) el.style.display = (k === tabKey) ? "block" : "none";
    if (btn) btn.classList.toggle("active", k === tabKey);
  });
  if (tabKey === "exams") loadStudentExams();
  else if (tabKey === "history") loadStudentHistory();
  else if (tabKey === "profile") fillProfileForm("stu");
}

async function loadStudentExams() {
  const container = document.getElementById("student-exams-list");
  container.innerHTML = "<p>در حال بارگذاری آزمون‌ها...</p>";

  try {
    const res = await fetch("/api/exams", { headers: apiHeaders() });
    const exams = await res.json();

    if (!exams || exams.length === 0) {
      container.innerHTML = "<p>در حال حاضر آزمون فعالی برای شما تعریف نشده است.</p>";
      return;
    }

    studentExamsMap = {};
    exams.forEach(e => { studentExamsMap[e.id] = e; });

    container.innerHTML = exams.map(e => `
      <div class="exam-card">
        <div>
          <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 10px;">
            <h4 style="font-weight: 800; font-size: 1.05rem; color: var(--navy); line-height: 1.45;">${escapeHtml(e.title)}</h4>
            <span class="status-pill ${e.submitted_attempt_id ? 'status-pill-active' : 'status-pill-pending'}" style="flex-shrink: 0;">
              ${e.submitted_attempt_id ? 'تکمیل‌شده' : 'آماده شرکت'}
            </span>
          </div>
          <p style="font-size: 0.86rem; color: var(--text-muted); margin-bottom: 14px; line-height: 1.6;">${escapeHtml(e.description || "آزمون تخصصی بالینی")}</p>
          <div style="display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px;">
            <span class="meta-chip">📚 ${escapeHtml(e.course_title)}</span>
            <span class="meta-chip">⏱️ ${e.duration_minutes} دقیقه</span>
            <span class="meta-chip">📝 ${e.questions_count} سوال</span>
            <span class="meta-chip">👨‍🏫 ${escapeHtml(e.professor_name)}</span>
            <span class="meta-chip">${e.proctoring_enabled ? "🎥 وب‌کم هوشمند فعال" : "بدون وب‌کم"}</span>
          </div>
        </div>

        ${e.submitted_attempt_id ? `
          <div style="background: var(--safe-bg); border: 1px solid #a7f3d0; padding: 11px 14px; border-radius: var(--radius-sm); text-align: center; color: #065f46; font-weight: 800;">
            ✅ آزمون ثبت شده — نمره: ${e.my_score} از ${e.total_marks}
          </div>
        ` : `
          <button class="btn btn-primary" style="width: 100%; padding: 11px;" onclick="initiateExamStart(${e.id})">
            ورود به آزمون و بررسی دوربین
          </button>
        `}
      </div>
    `).join("");
  } catch (err) {
    container.innerHTML = "<p>خطا در دریافت لیست آزمون‌ها</p>";
  }
}

async function loadStudentHistory() {
  const tbody = document.getElementById("student-history-tbody");
  const summaryEl = document.getElementById("student-history-summary");
  tbody.innerHTML = "<tr><td colspan='6'>در حال بارگذاری سوابق...</td></tr>";

  try {
    const res = await fetch("/api/student/history", { headers: apiHeaders() });
    const rows = await res.json();

    const submitted = rows.filter(r => r.status === "SUBMITTED");
    const passedCnt = submitted.filter(r => r.passed).length;
    const avgScore = submitted.length
      ? (submitted.reduce((s, r) => s + (r.final_score || 0), 0) / submitted.length).toFixed(2)
      : "۰";

    if (summaryEl) {
      summaryEl.innerHTML = `
        <div class="stat-box"><div class="stat-icon" style="background: #e0f2fe; color: #0369a1;">📝</div><div><div class="stat-num">${submitted.length}</div><div class="stat-label">آزمون تکمیل‌شده</div></div></div>
        <div class="stat-box"><div class="stat-icon" style="background: #dcfce7; color: #15803d;">🏆</div><div><div class="stat-num">${passedCnt}</div><div class="stat-label">تعداد قبولی</div></div></div>
        <div class="stat-box"><div class="stat-icon" style="background: #f0fdfa; color: #0f766e;">📊</div><div><div class="stat-num">${avgScore}</div><div class="stat-label">میانگین نمرات</div></div></div>
      `;
    }

    if (!rows || rows.length === 0) {
      tbody.innerHTML = "<tr><td colspan='6' style='text-align: center; color: var(--text-muted);'>هنوز در هیچ آزمونی شرکت نکرده‌اید.</td></tr>";
      return;
    }

    tbody.innerHTML = rows.map(r => `
      <tr>
        <td><strong>${escapeHtml(r.exam_title)}</strong></td>
        <td>${escapeHtml(r.course_title)} — <span style="color: var(--text-muted); font-size: 0.82rem;">${escapeHtml(r.professor_name)}</span></td>
        <td>
          ${r.status === "SUBMITTED"
            ? `<span class="status-pill ${r.passed ? 'status-pill-active' : 'status-pill-inactive'}">${r.passed ? 'قبول' : 'مردود'}</span>`
            : `<span class="status-pill status-pill-pending">${r.status === 'IN_PROGRESS' ? 'در حال انجام' : 'خاتمه یافته'}</span>`}
        </td>
        <td><strong>${r.status === "SUBMITTED" ? `${r.final_score} از ${r.total_marks}` : "--"}</strong></td>
        <td>${r.total_violations_count || 0} مورد <span style="font-size: 0.78rem; color: var(--text-muted);">(${escapeHtml(r.cheating_risk_level || "LOW")})</span></td>
        <td style="font-size: 0.8rem;">${escapeHtml(String(r.started_at || "").replace("T", " ").slice(0, 16))}</td>
      </tr>
    `).join("");
  } catch (err) {
    tbody.innerHTML = "<tr><td colspan='6'>خطا در دریافت سوابق</td></tr>";
  }
}

// Step A: Pre-Flight Device & Calibration Check (without fetching questions before official start)
async function initiateExamStart(examId) {
  let examMeta = studentExamsMap[examId];
  if (!examMeta) {
    const res = await fetch("/api/exams", { headers: apiHeaders() });
    if (res.ok) {
      const list = await res.json();
      list.forEach(e => { studentExamsMap[e.id] = e; });
      examMeta = studentExamsMap[examId];
    }
  }
  if (!examMeta) {
    alert("اطلاعات آزمون یافت نشد.");
    return;
  }
  pendingExamId = examId;

  if (!examMeta.proctoring_enabled) {
    await enterExamRoom();
    return;
  }

  // Device Guard: Check if student is on mobile
  const isMobile = ClientProctorAI.isMobileDevice();
  const modal = document.getElementById("modal-calibration");
  const deviceNotice = document.getElementById("device-guard-notice");
  const activeContent = document.getElementById("calibration-active-content");

  modal.style.display = "flex";

  if (isMobile) {
    deviceNotice.style.display = "block";
    activeContent.style.display = "none";
    return;
  } else {
    deviceNotice.style.display = "none";
    activeContent.style.display = "block";
  }

  // Turn on Pre-Flight Camera & Run 4-Second Calibration
  const preflightVideo = document.getElementById("preflight-video");
  const statusText = document.getElementById("calibration-status-text");
  const startBtn = document.getElementById("btn-confirm-exam-start");
  startBtn.disabled = true;

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    preflightVideo.srcObject = stream;
    await preflightVideo.play();

    let countdown = 4;
    statusText.style.color = "var(--primary)";
    statusText.textContent = `در حال کالیبراسیون... لطفاً داخل بیضی بمانید (${countdown})`;

    clearInterval(calibrationTimer);
    calibrationTimer = setInterval(() => {
      countdown--;
      if (countdown > 0) {
        statusText.textContent = `در حال کالیبراسیون... لطفاً داخل بیضی بمانید (${countdown})`;
      } else {
        clearInterval(calibrationTimer);
        calibrationTimer = null;
        statusText.textContent = "✅ کالیبراسیون موفقیت‌آمیز بود! موقعیت استاندارد شما ثبت شد.";
        statusText.style.color = "var(--safe)";
        startBtn.disabled = false;
        // Stop preflight video stream before switching to exam room
        stream.getTracks().forEach(t => t.stop());
      }
    }, 1000);
  } catch (err) {
    statusText.textContent = "❌ خطای دسترسی به وب‌کم! لطفاً دسترسی دوربین را در مرورگر مجاز نمایید.";
    statusText.style.color = "var(--danger)";
  }
}

function closeCalibrationModal() {
  clearInterval(calibrationTimer);
  calibrationTimer = null;
  const modal = document.getElementById("modal-calibration");
  const video = document.getElementById("preflight-video");
  if (video && video.srcObject) {
    video.srcObject.getTracks().forEach(t => t.stop());
  }
  modal.style.display = "none";
}

// Step B: Enter Fullscreen Exam Room
async function enterExamRoom() {
  const targetExamId = pendingExamId || (activeExam && activeExam.id);
  if (!targetExamId) return;

  // Request Fullscreen synchronously inside the click handler before awaiting fetch()
  const preMeta = studentExamsMap[targetExamId];
  if ((!preMeta || preMeta.proctoring_enabled) && document.documentElement.requestFullscreen && !document.fullscreenElement) {
    document.documentElement.requestFullscreen().catch((err) => {
      console.warn("Fullscreen request bypassed:", err);
    });
  }

  closeCalibrationModal();

  // 1. Start attempt on backend FIRST (authoritative start time + authorization for questions)
  const startRes = await fetch(`/api/exams/${targetExamId}/start`, {
    method: "POST",
    credentials: "same-origin",
    headers: apiHeaders()
  });
  const startData = await startRes.json().catch(() => ({}));
  if (!startRes.ok) {
    if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch (e) {} }
    alert(startData.detail || "امکان ورود به آزمون وجود ندارد.");
    showView("view-student");
    loadStudentExams();
    return;
  }
  currentAttemptId = startData.attempt_id;

  // 2. Fetch exam questions now that attempt is officially IN_PROGRESS
  const examRes = await fetch(`/api/exams/${targetExamId}`, { credentials: "same-origin", headers: apiHeaders() });
  if (!examRes.ok) {
    if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch (e) {} }
    const err = await examRes.json().catch(() => ({}));
    alert(err.detail || "خطا در دریافت سوالات آزمون");
    showView("view-student");
    loadStudentExams();
    return;
  }
  activeExam = await examRes.json();

  if (!activeExam.proctoring_enabled && document.fullscreenElement) {
    try { await document.exitFullscreen(); } catch (e) {}
  }

  // 3. Switch View
  showView("view-exam-room");
  document.getElementById("active-exam-title").textContent = activeExam.title;

  // 4. Render Questions
  renderExamQuestions(activeExam.questions);

  // 5. Start Exam Timer from server-computed remaining_seconds
  examTimerSeconds = (typeof startData.remaining_seconds === "number")
    ? startData.remaining_seconds
    : activeExam.duration_minutes * 60;

  if (examTimerSeconds <= 0) {
    alert("مهلت این آزمون به پایان رسیده است. پاسخنامه ثبت می‌شود.");
    await submitExamAnswers();
    return;
  }

  const display = document.getElementById("exam-timer-display");
  const initMins = Math.floor(examTimerSeconds / 60);
  const initSecs = examTimerSeconds % 60;
  display.textContent = `${String(initMins).padStart(2, '0')}:${String(initSecs).padStart(2, '0')}`;
  startExamTimer();

  // 6. Initialize AI Proctoring Engine only when enabled
  const badge = document.getElementById("proctor-live-badge");
  const headEl = document.getElementById("telemetry-head");
  const violEl = document.getElementById("telemetry-violations-count");

  if (!activeExam.proctoring_enabled) {
    proctorEngine = null;
    badge.style.background = "#f1f5f9";
    badge.style.color = "#475569";
    badge.textContent = "پایشگر وب‌کم برای این آزمون غیرفعال است";
    headEl.textContent = "غیرفعال";
    violEl.textContent = "۰ مورد";
    return;
  }

  const pipVideo = document.getElementById("exam-pip-video");
  const pipCanvas = document.getElementById("exam-pip-canvas");
  const initialViolationsCount = startData.violations_count || 0;
  const initialViolationTimeSec = startData.violation_time_sec || 0;
  violEl.textContent = `${initialViolationsCount} مورد`;

  proctorEngine = new ClientProctorAI(pipVideo, pipCanvas, {
    attemptId: currentAttemptId,
    initialViolationsCount: initialViolationsCount,
    initialViolationTimeSec: initialViolationTimeSec,
    onTelemetryUpdate: (tele) => {
      headEl.textContent = `${tele.netYaw || 0}° / ${tele.netPitch || 0}°`;
      violEl.textContent = `${tele.totalViolationsCount || 0} مورد`;

      if (tele.status === "VIOLATION") {
        badge.style.background = "var(--danger-bg)";
        badge.style.color = "var(--danger)";
        badge.textContent = `⚠️ هشدار تخلف: ${ClientProctorAI.formatViolationLabel(tele.violationType)}`;
      } else if (tele.status === "WARNING") {
        badge.style.background = "var(--warning-bg)";
        badge.style.color = "var(--warning)";
        badge.textContent = "احتیاط: زاویه سر یا نگاه نامتعارف";
      } else {
        badge.style.background = "var(--safe-bg)";
        badge.style.color = "#065f46";
        badge.textContent = "وضعیت: ایمن (تخلفی ثبت نشده)";
      }
    },
    onViolationAlert: (type, desc) => {
      console.warn("Proctor Violation Triggered:", type, desc);
    }
  });

  try {
    await proctorEngine.initialize();
  } catch (err) {
    console.warn("Proctor initialization warning:", err);
  }
  proctorEngine.startMonitoring();
}

function renderExamQuestions(questions) {
  const container = document.getElementById("exam-questions-container");
  container.innerHTML = questions.map((q, idx) => {
    const safeImg = (q.image_url && /^(\/uploads\/|https?:\/\/)/i.test(q.image_url)) ? escapeHtml(q.image_url) : "";
    return `
    <div class="question-box" data-qid="${q.id}">
      <div class="question-title">سوال ${idx + 1}: ${escapeHtml(q.question_text)} <span style="font-size: 0.85rem; color: var(--text-muted);">(${q.points} نمره)</span></div>
      ${safeImg ? `<div style="margin: 12px 0;"><img src="${safeImg}" alt="تصویر بالینی سوال" style="max-width: 100%; max-height: 280px; border-radius: 8px; border: 1px solid var(--border); box-shadow: var(--shadow-sm);"></div>` : ""}
      ${q.choices.map(c => `
        <label class="choice-item" onclick="selectChoice(${q.id}, ${c.id}, this)">
          <input type="radio" name="q_${q.id}" value="${c.id}" class="choice-radio">
          <span>${escapeHtml(c.choice_text)}</span>
        </label>
      `).join("")}
    </div>
  `;
  }).join("");
}

function selectChoice(questionId, choiceId, element) {
  const box = element.closest(".question-box");
  box.querySelectorAll(".choice-item").forEach(item => item.classList.remove("selected"));
  element.classList.add("selected");
  const radio = element.querySelector("input[type=radio]");
  if (radio) radio.checked = true;
}

function startExamTimer() {
  clearInterval(examTimerInterval);
  const display = document.getElementById("exam-timer-display");

  examTimerInterval = setInterval(() => {
    examTimerSeconds--;
    if (examTimerSeconds <= 0) {
      clearInterval(examTimerInterval);
      alert("زمان آزمون به پایان رسید. پاسخنامه به صورت خودکار ارسال می‌شود.");
      submitExamAnswers();
    } else {
      const mins = Math.floor(examTimerSeconds / 60);
      const secs = examTimerSeconds % 60;
      display.textContent = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
  }, 1000);
}

// Step C: Submit Exam Answers & Show Instant Grade
async function submitExamAnswers() {
  clearInterval(examTimerInterval);

  if (proctorEngine) {
    proctorEngine.stopMonitoring();
  }

  // Exit Fullscreen
  if (document.fullscreenElement) {
    try { await document.exitFullscreen(); } catch (e) {}
  }

  // Collect Answers
  const answers = [];
  document.querySelectorAll(".question-box").forEach(box => {
    const qid = parseInt(box.dataset.qid);
    const checked = box.querySelector("input[type=radio]:checked");
    answers.push({
      question_id: qid,
      selected_choice_id: checked ? parseInt(checked.value) : null
    });
  });

  try {
    const res = await fetch("/api/exams/submit", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        attempt_id: currentAttemptId,
        answers: answers
      })
    });

    const result = await res.json();
    showResultModal(result);
  } catch (err) {
    alert("خطا در ارسال پاسخنامه به سرور");
  }
}

function showResultModal(res) {
  const modal = document.getElementById("modal-result");
  document.getElementById("result-score-number").textContent = `${res.score} / ${res.total_marks}`;
  document.getElementById("result-pass-status").textContent = res.passed ? "وضعیت: قبولی در آزمون" : "وضعیت: نیاز به بازآموزی";
  document.getElementById("result-pass-status").style.color = res.passed ? "var(--safe)" : "var(--danger)";
  document.getElementById("result-icon").textContent = res.passed ? "🎉" : "📚";
  document.getElementById("result-risk-status").textContent = `شاخص خطر تخلف هوش مصنوعی: ${res.risk_level || "LOW"}`;
  modal.style.display = "flex";
}

function closeResultModalAndReturn() {
  document.getElementById("modal-result").style.display = "none";
  showView("view-student");
  showStudentTab("exams");
}


// ---------------------------------------------------------
// 4. Professor Dashboard, Courses & Live Proctor Wall
// ---------------------------------------------------------
function switchProfPanelTab(activeTab) {
  const map = {
    exams: { tab: "prof-tab-exams", btn: "btn-tab-prof-exams" },
    builder: { tab: "prof-tab-builder", btn: "btn-tab-prof-builder" },
    courses: { tab: "prof-tab-courses", btn: "btn-tab-prof-courses" },
    "live-wall": { tab: "prof-tab-live-wall", btn: "btn-tab-prof-all-live" },
    results: { tab: "prof-tab-results", btn: "btn-tab-prof-exams" },
    profile: { tab: "prof-tab-profile", btn: "btn-tab-prof-profile" },
  };

  Object.entries(map).forEach(([key, cfg]) => {
    const el = document.getElementById(cfg.tab);
    if (el) el.style.display = (key === activeTab) ? "block" : "none";
  });

  ["btn-tab-prof-exams", "btn-tab-prof-builder", "btn-tab-prof-courses", "btn-tab-prof-all-live", "btn-tab-prof-profile"].forEach(btnId => {
    const btn = document.getElementById(btnId);
    if (btn) btn.classList.toggle("active", map[activeTab]?.btn === btnId);
  });

  if (activeTab !== "live-wall" && liveWallSocket) {
    liveWallSocket.close();
    liveWallSocket = null;
  }
}

function showProfExamsTab() {
  switchProfPanelTab("exams");
  loadProfessorExams();
}

async function showProfBuilderTab() {
  switchProfPanelTab("builder");
  await loadProfessorCourses("builder-exam-course");
  const container = document.getElementById("builder-questions-container");
  if (!container || container.children.length === 0) {
    resetExamBuilder();
  }
}

function showProfCoursesTab() {
  switchProfPanelTab("courses");
  loadProfessorCourses();
}

function showProfProfileTab() {
  switchProfPanelTab("profile");
  fillProfileForm("prof");
}

async function loadProfessorCourses(selectId = null) {
  try {
    const res = await fetch("/api/courses", { headers: apiHeaders() });
    if (!res.ok) return;
    profCoursesList = await res.json();

    if (selectId) {
      const sel = document.getElementById(selectId);
      if (sel) {
        if (profCoursesList.length === 0) {
          sel.innerHTML = `<option value="1">پریودانتیکس نظری ۱</option>`;
        } else {
          sel.innerHTML = profCoursesList.map(c =>
            `<option value="${c.id}">${escapeHtml(c.title)} (${escapeHtml(c.code)})</option>`
          ).join("");
        }
      }
    }

    const listEl = document.getElementById("prof-courses-list");
    if (listEl) {
      if (profCoursesList.length === 0) {
        listEl.innerHTML = `<p style="color: var(--text-muted);">هنوز درسی تعریف نشده است.</p>`;
      } else {
        listEl.innerHTML = profCoursesList.map(c => `
          <div style="border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 12px; background: #f8fafc;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <strong style="color: var(--navy);">${escapeHtml(c.title)}</strong>
              <span class="badge" style="background: #e0f2fe; color: #0369a1; direction: ltr;">${escapeHtml(c.code)}</span>
            </div>
            <div style="font-size: 0.8rem; color: var(--text-muted); margin-top: 4px;">
              بخش: ${escapeHtml(c.department)} | استاد مسئول: ${escapeHtml(c.professor_name || "--")} | تعداد آزمون: ${c.exams_count || 0}
            </div>
          </div>
        `).join("");
      }
    }
  } catch (err) {
    console.warn("Failed to load courses:", err);
  }
}

async function handleCreateCourse(e, source) {
  e.preventDefault();
  const prefix = source === "admin" ? "admin-course" : "prof-course";
  const title = document.getElementById(`${prefix}-title`).value.trim();
  const code = document.getElementById(`${prefix}-code`).value.trim();
  const department = document.getElementById(`${prefix}-dept`).value.trim();
  const profEl = document.getElementById("admin-course-prof");
  const professor_id = (source === "admin" && profEl && profEl.value) ? parseInt(profEl.value) : null;

  try {
    const res = await fetch("/api/courses", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ title, code, department, professor_id }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در ثبت درس");
      return;
    }
    const courseFormEl = document.getElementById(source === "admin" ? "admin-create-course-form" : "prof-course-form");
    if (courseFormEl) courseFormEl.reset();
    alert("✅ درس جدید با موفقیت ثبت شد.");
    if (source === "admin") {
      await loadAdminAcademics();
    } else {
      await loadProfessorCourses("builder-exam-course");
    }
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function loadProfessorExams() {
  const container = document.getElementById("prof-exams-list");
  container.innerHTML = "<p>در حال بارگذاری آزمون‌های شما...</p>";

  try {
    const res = await fetch("/api/exams", { headers: apiHeaders() });
    const exams = await res.json();

    if (!exams || exams.length === 0) {
      container.innerHTML = "<p>هنوز آزمونی ثبت نکرده‌اید. با کلیک روی 'طراحی و تدوین آزمون جدید' شروع کنید.</p>";
      return;
    }

    profExamsMap = {};
    exams.forEach(e => { profExamsMap[e.id] = e; });

    container.innerHTML = exams.map(e => `
      <div class="exam-card">
        <div>
          <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 10px;">
            <h4 style="font-weight: 800; font-size: 1.06rem; color: var(--navy); margin: 0; line-height: 1.45;">${escapeHtml(e.title)}</h4>
            <span class="status-pill ${e.is_published ? 'status-pill-active' : 'status-pill-pending'}" style="flex-shrink: 0;">
              ${e.is_published ? 'منتشر شده' : 'پیش‌نویس'}
            </span>
          </div>
          <p style="font-size: 0.86rem; color: var(--text-muted); margin-bottom: 14px; line-height: 1.6;">${escapeHtml(e.description || "بدون توضیحات تکمیلی")}</p>
          <div style="display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px;">
            <span class="meta-chip">📚 ${escapeHtml(e.course_title)}</span>
            <span class="meta-chip">⏱️ ${e.duration_minutes} دقیقه</span>
            <span class="meta-chip">🎯 قبولی: ${e.pass_marks} از ${e.total_marks}</span>
            <span class="meta-chip">📝 ${e.questions_count} سوال</span>
            <span class="meta-chip">👥 ${e.attempts_count} شرکت‌کننده</span>
            <span class="meta-chip">${e.proctoring_enabled ? '🎥 پایش هوشمند فعال' : 'پایش غیرفعال'}</span>
          </div>
        </div>
        <div style="display: flex; gap: 8px; padding-top: 8px; border-top: 1px solid #f1f5f9;">
          <button class="btn btn-primary" style="flex: 1;" onclick="openLiveProctorWall(${e.id})">
            📡 مانیتورینگ زنده
          </button>
          <button class="btn btn-secondary" onclick="openExamResults(${e.id})">
            📊 کارنامه و شواهد
          </button>
          <button class="btn btn-secondary" onclick="deleteProfessorExam(${e.id})" style="color: var(--danger); padding: 8px 12px;" title="حذف آزمون">
            🗑️
          </button>
        </div>
      </div>
    `).join("");
  } catch (err) {
    container.innerHTML = "<p>خطا در بارگذاری آزمون‌ها</p>";
  }
}

// Open Live Proctor Wall (Dynamic Grid for N Concurrent Students)
function openAllLiveProctorWall() {
  openLiveProctorWall(null, "پایش همزمان کل آزمون‌های فعال");
}

function returnFromLiveWall() {
  if (liveWallSocket) {
    liveWallSocket.close();
    liveWallSocket = null;
  }
  const profSidebar = document.getElementById("prof-sidebar");
  if (profSidebar) profSidebar.style.display = "block";

  if (currentUser && currentUser.role === "ADMIN") {
    showView("view-admin");
    showAdminTab("overview");
  } else {
    showProfExamsTab();
  }
}

function setLiveWallFilter(filterKey) {
  liveWallFilter = filterKey;
  const btns = {
    "ALL": document.getElementById("lw-filter-all"),
    "VIOLATIONS": document.getElementById("lw-filter-violation"),
    "ACTIVE": document.getElementById("lw-filter-active"),
  };
  Object.entries(btns).forEach(([k, btn]) => {
    if (!btn) return;
    btn.className = (k === filterKey) ? "btn btn-primary" : "btn btn-secondary";
  });
  renderLiveWallGrid();
}

function pushLiveWallAlert(text, snapshotFilename = null) {
  liveWallAlerts.unshift({ text, snapshotFilename });
  if (liveWallAlerts.length > 20) liveWallAlerts.pop();

  const box = document.getElementById("live-wall-alerts");
  const listEl = document.getElementById("live-wall-alerts-list");
  if (!box || !listEl) return;

  box.style.display = "block";
  listEl.innerHTML = liveWallAlerts.map(item => `
    <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; border-bottom: 1px dashed #fecdd3; padding-bottom: 3px;">
      <span>${escapeHtml(item.text)}</span>
      ${item.snapshotFilename ? `<a href="/uploads/${encodeURIComponent(item.snapshotFilename)}" target="_blank" style="color: #be123c; font-weight: 700; text-decoration: none;">📸 تصویر</a>` : ""}
    </div>
  `).join("");
}

function unlockSupervisorAudio() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (AudioCtx && !supervisorAudioCtx) {
      supervisorAudioCtx = new AudioCtx();
    }
    if (supervisorAudioCtx && supervisorAudioCtx.state === "suspended") {
      supervisorAudioCtx.resume().catch(() => {});
    }
  } catch (err) {
    console.warn("Supervisor audio unlock failed:", err);
  }
}

function toggleSupervisorSound() {
  supervisorAudioEnabled = !supervisorAudioEnabled;
  const btn = document.getElementById("lw-sound-toggle");
  if (btn) {
    btn.textContent = supervisorAudioEnabled ? "🔊 صدای بوق: فعال" : "🔇 صدای بوق: خاموش";
  }
  if (supervisorAudioEnabled) {
    unlockSupervisorAudio();
    playSupervisorBeep(true);
  }
}

function playSupervisorBeep(forceImmediate = false) {
  if (!supervisorAudioEnabled) return;
  const nowMs = performance.now();
  const minGap = forceImmediate ? 800 : 3000;
  if (nowMs - lastSupervisorBeepAt < minGap) return;
  lastSupervisorBeepAt = nowMs;

  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!supervisorAudioCtx) supervisorAudioCtx = new AudioCtx();
    if (supervisorAudioCtx.state === "suspended") {
      supervisorAudioCtx.resume().catch(() => {});
    }
    const now = supervisorAudioCtx.currentTime;
    const osc = supervisorAudioCtx.createOscillator();
    const gain = supervisorAudioCtx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(800, now);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(0.65, now + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.26);
    osc.connect(gain);
    gain.connect(supervisorAudioCtx.destination);
    osc.start(now);
    osc.stop(now + 0.27);
  } catch (err) {
    console.warn("Supervisor beep error:", err);
  }
}

async function openLiveProctorWall(examId, examTitle) {
  unlockSupervisorAudio();
  if (liveWallSocket) {
    liveWallSocket.close();
    liveWallSocket = null;
  }

  liveWallMode = examId ? "EXAM" : "ALL";
  liveStudentsMap = {};
  liveWallAlerts = [];
  liveWallFilter = "ALL";

  const alertsBox = document.getElementById("live-wall-alerts");
  if (alertsBox) alertsBox.style.display = "none";
  const searchEl = document.getElementById("lw-search-input");
  if (searchEl) searchEl.value = "";

  showView("view-professor");
  const profSidebar = document.getElementById("prof-sidebar");
  if (profSidebar) {
    profSidebar.style.display = (currentUser && currentUser.role === "ADMIN") ? "none" : "block";
  }

  const resolvedTitle = examTitle || (profExamsMap[examId] ? profExamsMap[examId].title : `آزمون ${examId}`);
  switchProfPanelTab("live-wall");
  document.getElementById("live-wall-title").textContent = `دیوار نظارت زنده: ${resolvedTitle}`;

  setLiveWallFilter("ALL");

  // 1. Hydrate all existing N sessions from PostgreSQL immediately
  try {
    const query = examId ? `?exam_id=${encodeURIComponent(examId)}` : "";
    const res = await fetch(`/api/proctor/live-sessions${query}`, { headers: apiHeaders() });
    if (res.ok) {
      const sessions = await res.json();
      sessions.forEach(s => {
        liveStudentsMap[s.attempt_id] = {
          attempt_id: s.attempt_id,
          exam_id: s.exam_id,
          exam_title: s.exam_title,
          student_id: s.student_id,
          student_name: s.student_name,
          student_code: s.student_code,
          attempt_status: s.attempt_status,
          status: s.attempt_status === "SUBMITTED" ? "SUBMITTED" : (s.last_proctor_status || "OFFLINE"),
          violationType: s.last_violation_type,
          netYaw: Math.round(s.last_yaw || 0),
          netPitch: Math.round(s.last_pitch || 0),
          gazeDelta: Number(s.last_gaze_delta || 0).toFixed(3),
          mouthDelta: Number(s.last_mouth_delta || 0).toFixed(3),
          totalViolationsCount: s.total_violations_count || 0,
          totalViolationTimeSec: Math.round(s.total_violation_time_sec || 0),
          cheating_risk_level: s.cheating_risk_level || "LOW",
          client_ip: s.client_ip || "--",
          timestamp: s.last_seen_at ? String(s.last_seen_at).replace("T", " ").slice(0, 19) : "--",
        };
      });
      renderLiveWallGrid();
    }
  } catch (err) {
    console.warn("Failed to hydrate live sessions from DB:", err);
  }

  // 2. Connect Supervisor WebSocket (Exam-specific or Global All-Exams via HttpOnly Cookie)
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const host = window.location.host;
  const wsPath = examId ? `/ws/live-wall/${examId}` : `/ws/live-wall/all`;
  liveWallSocket = new WebSocket(`${protocol}//${host}${wsPath}`);

  liveWallSocket.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "STUDENT_TELEMETRY") {
      const data = msg.data;
      const attId = data.attempt_id;
      const prev = liveStudentsMap[attId] || {};
      const isNewViolation = data.status === "VIOLATION" && (prev.status !== "VIOLATION" || prev.violationType !== data.violationType);

      liveStudentsMap[attId] = {
        ...prev,
        ...data,
        attempt_status: data.status === "SUBMITTED" ? "SUBMITTED" : "IN_PROGRESS",
      };

      if (isNewViolation) {
        const label = ClientProctorAI.formatViolationLabel(data.violationType);
        pushLiveWallAlert(`[${data.timestamp || ""}] ${data.student_name} (${data.student_code || ""}): ${label}`);
      }
      if (data.status === "VIOLATION") {
        playSupervisorBeep(isNewViolation);
      }

      renderLiveWallGrid();
    } else if (msg.type === "PROCTOR_EVENT") {
      const ev = msg.data;
      const attId = ev.attempt_id;
      const prev = liveStudentsMap[attId] || {};
      liveStudentsMap[attId] = {
        ...prev,
        attempt_id: attId,
        exam_id: ev.exam_id,
        student_name: ev.student_name || prev.student_name,
        student_code: ev.student_code || prev.student_code,
        status: "VIOLATION",
        violationType: ev.event_type,
        totalViolationsCount: ev.totalViolationsCount,
        totalViolationTimeSec: Math.round(ev.totalViolationTimeSec || 0),
        cheating_risk_level: ev.risk_level || prev.cheating_risk_level,
        timestamp: ev.timestamp || prev.timestamp,
      };
      const label = ClientProctorAI.formatViolationLabel(ev.event_type);
      pushLiveWallAlert(`[${ev.timestamp || ""}] 📸 ${ev.student_name}: ${label}`, ev.snapshot_filename);
      playSupervisorBeep(true);
      renderLiveWallGrid();
    }
  };
}

function renderLiveWallGrid() {
  const allSessions = Object.values(liveStudentsMap);

  let safeCnt = 0;
  let warnCnt = 0;
  let violCnt = 0;
  allSessions.forEach(s => {
    if (s.status === "VIOLATION") violCnt++;
    else if (s.status === "WARNING") warnCnt++;
    else if (s.status === "SAFE") safeCnt++;
  });

  const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  setTxt("lw-count-total", allSessions.length);
  setTxt("lw-count-safe", safeCnt);
  setTxt("lw-count-warning", warnCnt);
  setTxt("lw-count-violation", violCnt);

  const searchVal = (document.getElementById("lw-search-input")?.value || "").trim().toLowerCase();
  const filtered = allSessions.filter(s => {
    if (liveWallFilter === "VIOLATIONS" && s.status !== "VIOLATION" && s.status !== "WARNING" && (s.totalViolationsCount || 0) === 0) {
      return false;
    }
    if (liveWallFilter === "ACTIVE" && (s.attempt_status === "SUBMITTED" || s.status === "SUBMITTED" || s.status === "DISCONNECTED")) {
      return false;
    }
    if (searchVal) {
      const hay = `${s.student_name || ""} ${s.student_code || ""} ${s.exam_title || ""}`.toLowerCase();
      if (!hay.includes(searchVal)) return false;
    }
    return true;
  });

  // Sort priority: VIOLATION -> WARNING -> SAFE -> DISCONNECTED -> SUBMITTED -> OFFLINE
  const priority = { "VIOLATION": 0, "WARNING": 1, "SAFE": 2, "DISCONNECTED": 3, "SUBMITTED": 4, "OFFLINE": 5 };
  filtered.sort((a, b) => {
    const pa = priority[a.status] ?? 5;
    const pb = priority[b.status] ?? 5;
    if (pa !== pb) return pa - pb;
    return (b.totalViolationsCount || 0) - (a.totalViolationsCount || 0);
  });

  const grid = document.getElementById("live-wall-grid");
  if (!grid) return;

  if (filtered.length === 0) {
    grid.innerHTML = `<div style="grid-column: 1 / -1; text-align: center; padding: 36px; color: var(--text-muted); border: 1px dashed var(--border); border-radius: var(--radius-md);">
      در حال حاضر جلسه‌ای مطابق فیلتر انتخاب‌شده وجود ندارد. با ورود هر تعداد دانشجو به آزمون، کارت آن‌ها به‌صورت خودکار اینجا ظاهر می‌شود.
    </div>`;
    return;
  }

  grid.innerHTML = filtered.map((data, idx) => {
    let statusClass = "";
    let indicatorClass = "warning";
    let statusText = "آفلاین";

    if (data.status === "VIOLATION") {
      statusClass = "status-violation";
      indicatorClass = "danger";
      statusText = `🚨 ${ClientProctorAI.formatViolationLabel(data.violationType)}`;
    } else if (data.status === "WARNING") {
      statusClass = "status-warning";
      indicatorClass = "warning";
      statusText = "⚠️ هشدار وضعیت سر/چشم";
    } else if (data.status === "DISCONNECTED") {
      indicatorClass = "warning";
      statusText = "🔌 قطع ارتباط / خروج";
    } else if (data.status === "SUBMITTED") {
      indicatorClass = "safe";
      statusText = "✅ آزمون ثبت نهایی شد";
    } else if (data.status === "SAFE") {
      statusClass = "status-safe";
      indicatorClass = "safe";
      statusText = "🟢 عادی (آنلاین)";
    }

    return `
      <div class="student-card ${statusClass}" id="student-attempt-card-${data.attempt_id}">
        <div class="student-card-header">
          <div>
            <div class="student-name">${idx + 1}. ${escapeHtml(data.student_name || "دانشجو")}</div>
            <div class="student-id">${escapeHtml(data.student_code || "--")} ${data.client_ip && data.client_ip !== "--" ? `| IP: ${escapeHtml(data.client_ip)}` : ""}</div>
            ${liveWallMode === "ALL" && data.exam_title ? `<div style="font-size: 0.72rem; color: var(--primary); margin-top: 2px;">📝 ${escapeHtml(data.exam_title)}</div>` : ""}
          </div>
          <span class="live-indicator ${indicatorClass}"></span>
        </div>
        <div class="telemetry-row">
          <span>وضعیت:</span>
          <span style="font-weight: 700;">${escapeHtml(statusText)}</span>
        </div>
        <div class="telemetry-row">
          <span>انحراف سر (Yaw/Pitch):</span>
          <span>${data.netYaw || 0}° / ${data.netPitch || 0}°</span>
        </div>
        <div class="telemetry-row">
          <span>تخلفات انباشته:</span>
          <span>${data.totalViolationsCount || 0} مورد (${data.totalViolationTimeSec || 0}s)</span>
        </div>
        <div class="telemetry-row">
          <span>آخرین بروزرسانی:</span>
          <span style="font-size: 0.75rem; color: var(--navy);">${escapeHtml(data.timestamp || "--")}</span>
        </div>
        <div style="margin-top: 10px;">
          <button type="button" class="btn btn-secondary" onclick="inspectAttemptTelemetry(${data.attempt_id})" style="width: 100%; padding: 5px 10px; font-size: 0.78rem;">
            🗄️ مشاهده لاگ دیتابیس و شواهد
          </button>
        </div>
      </div>
    `;
  }).join("");
}

async function inspectAttemptTelemetry(attemptId) {
  try {
    const res = await fetch(`/api/proctor/attempts/${attemptId}/telemetry?limit=50`, { headers: apiHeaders() });
    if (!res.ok) {
      alert("خطا در دریافت سوابق پایش از دیتابیس");
      return;
    }
    const data = await res.json();
    viewEvidence(data.events || []);

    const container = document.getElementById("evidence-container");
    const logs = data.telemetry_logs || [];
    const logsHtml = `
      <div class="card" style="grid-column: 1 / -1; margin-bottom: 0; background: #f8fafc; border: 1px solid var(--border);">
        <h4 style="font-size: 0.95rem; font-weight: 700; color: var(--navy); margin-bottom: 8px;">
          🗄️ تاریخچه پایش ثبت‌شده در دیتابیس (${escapeHtml(data.attempt?.student_name || "")} — ${logs.length} رکورد اخیر)
        </h4>
        ${logs.length === 0 ? `<p style="font-size: 0.82rem; color: var(--text-muted);">هنوز لاگ تله‌متری برای این جلسه ثبت نشده است.</p>` : `
          <div style="max-height: 180px; overflow-y: auto; font-size: 0.78rem;">
            <table class="custom-table" style="font-size: 0.78rem;">
              <thead>
                <tr>
                  <th>زمان</th>
                  <th>وضعیت</th>
                  <th>تخلف</th>
                  <th>Yaw / Pitch</th>
                  <th>تعداد کل تخلف</th>
                </tr>
              </thead>
              <tbody>
                ${logs.map(l => `
                  <tr>
                    <td>${escapeHtml(String(l.recorded_at || "").replace("T", " ").slice(0, 19))}</td>
                    <td><strong>${escapeHtml(l.status)}</strong></td>
                    <td>${l.violation_type ? escapeHtml(ClientProctorAI.formatViolationLabel(l.violation_type)) : "--"}</td>
                    <td>${Math.round(l.net_yaw || 0)}° / ${Math.round(l.net_pitch || 0)}°</td>
                    <td>${l.total_violations_count || 0}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
      </div>
    `;
    container.insertAdjacentHTML("afterbegin", logsHtml);
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

// View Exam Results & Snapshots Table
async function openExamResults(examId, examTitle) {
  const resolvedTitle = examTitle || (profExamsMap[examId] ? profExamsMap[examId].title : `آزمون ${examId}`);
  switchProfPanelTab("results");
  document.getElementById("results-exam-title").textContent = `کارنامه و نتایج: ${resolvedTitle}`;

  const tbody = document.getElementById("prof-results-tbody");
  tbody.innerHTML = "<tr><td colspan='7'>در حال بارگذاری نتایج...</td></tr>";

  try {
    const res = await fetch(`/api/exams/${examId}/attempts`, { headers: apiHeaders() });
    const attempts = await res.json();

    if (!attempts || attempts.length === 0) {
      tbody.innerHTML = "<tr><td colspan='7'>هنوز دانشجویی در این آزمون شرکت نکرده است.</td></tr>";
      return;
    }

    attemptEventsMap = {};
    attempts.forEach(a => { attemptEventsMap[a.id] = a.events || []; });

    tbody.innerHTML = attempts.map(a => {
      return `
        <tr>
          <td><strong>${escapeHtml(a.student_name)}</strong></td>
          <td>${escapeHtml(a.student_code)}</td>
          <td><strong>${a.final_score}</strong></td>
          <td>${a.total_violations_count}</td>
          <td>${a.total_violation_time_sec} ثانیه</td>
          <td>
            <span class="role-badge" style="background: ${a.cheating_risk_level === 'HIGH' ? 'var(--danger)' : (a.cheating_risk_level === 'MEDIUM' ? 'var(--warning)' : 'var(--safe)')}; color: white;">
              ${escapeHtml(a.cheating_risk_level)}
            </span>
          </td>
          <td>
            <button class="btn btn-secondary" style="padding: 4px 10px; font-size: 0.8rem;" onclick="viewEvidenceByAttempt(${a.id})">
              📸 مشاهده شواهد (${a.events ? a.events.length : 0})
            </button>
          </td>
        </tr>
      `;
    }).join("");
  } catch (err) {
    tbody.innerHTML = "<tr><td colspan='7'>خطا در دریافت نتایج</td></tr>";
  }
}

function viewEvidenceByAttempt(attemptId) {
  viewEvidence(attemptEventsMap[attemptId] || []);
}

function viewEvidence(events) {
  const container = document.getElementById("evidence-container");
  if (!events || events.length === 0) {
    container.innerHTML = "<p style='grid-column: 1 / -1; text-align: center; color: var(--text-muted); padding: 30px;'>✅ هیچ مورد تخلفی برای این جلسه آزمون ثبت نشده است.</p>";
  } else {
    container.innerHTML = events.map(ev => {
      const title = escapeHtml(ClientProctorAI.formatViolationLabel(ev.event_type));
      const dur = ev.duration_sec ? Number(ev.duration_sec).toFixed(1) : "2.0";
      const safeSnap = ev.snapshot_filename ? encodeURIComponent(ev.snapshot_filename) : "";
      return `
        <div class="card" style="margin-bottom: 0; padding: 12px; border: 1.5px solid var(--border); border-radius: var(--radius-md); box-shadow: var(--shadow-sm); overflow: hidden;">
          <div style="position: relative; border-radius: 6px; overflow: hidden; background: #0f172a; margin-bottom: 10px;">
            ${safeSnap ? `
              <a href="/uploads/${safeSnap}" target="_blank" title="مشاهده در اندازه کامل">
                <img src="/uploads/${safeSnap}" style="width: 100%; height: 210px; object-fit: cover; display: block; transition: transform 0.2s;" onmouseover="this.style.transform='scale(1.02)'" onmouseout="this.style.transform='scale(1)'">
              </a>
            ` : `<div style="height: 180px; display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 0.85rem;">بدون تصویر ثبت‌شده</div>`}
            <span style="position: absolute; top: 8px; right: 8px; background: rgba(225, 29, 72, 0.9); color: white; padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 700;">
              ${escapeHtml(ev.severity || 'WARNING')}
            </span>
          </div>
          
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
            <strong style="font-size: 0.92rem; color: var(--navy);">${title}</strong>
            <span class="badge" style="background: #fef3c7; color: #92400e; font-size: 0.8rem; font-weight: 700;">
              ⏱️ ${dur} ثانیه
            </span>
          </div>
          
          <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.78rem; color: var(--text-muted); border-top: 1px dashed var(--border); padding-top: 8px; margin-top: 4px;">
            <span>📅 زمان ثبت: ${escapeHtml(ev.timestamp || 'نامشخص')}</span>
            ${safeSnap ? `<a href="/uploads/${safeSnap}" target="_blank" style="color: var(--primary); text-decoration: none; font-weight: 700;">🔍 زوم تصویر</a>` : ''}
          </div>
        </div>
      `;
    }).join("");
  }
  document.getElementById("modal-evidence").style.display = "flex";
}

function closeEvidenceModal() {
  document.getElementById("modal-evidence").style.display = "none";
}

// =========================================================
// Exam Studio (Full-Page Builder) Logic
// =========================================================
let builderQuestionCounter = 0;

function openNewExamModal() {
  showProfBuilderTab();
}

function resetExamBuilder() {
  const titleEl = document.getElementById("builder-exam-title");
  if (titleEl) titleEl.value = "";
  const descEl = document.getElementById("builder-exam-desc");
  if (descEl) descEl.value = "";
  const durEl = document.getElementById("builder-exam-duration");
  if (durEl) durEl.value = 25;
  const passEl = document.getElementById("builder-exam-pass");
  if (passEl) passEl.value = 10;
  
  const container = document.getElementById("builder-questions-container");
  if (container) container.innerHTML = "";
  builderQuestionCounter = 0;

  // Add 2 initial question cards by default
  addNewQuestionCard();
  addNewQuestionCard();
}

function addNewQuestionCard() {
  builderQuestionCounter++;
  const qId = builderQuestionCounter;
  const container = document.getElementById("builder-questions-container");
  if (!container) return;

  const card = document.createElement("div");
  card.className = "builder-question-card";
  card.id = `builder-q-${qId}`;
  card.dataset.qid = qId;

  card.innerHTML = `
    <div class="builder-question-header">
      <div style="display: flex; align-items: center; gap: 10px;">
        <span class="builder-q-badge q-number-label">سوال شماره ${container.children.length + 1}</span>
        <div style="display: flex; align-items: center; gap: 6px;">
          <label style="font-size: 0.85rem; color: var(--text-muted); margin: 0;">بارم نمره:</label>
          <input type="number" class="form-control q-points" value="4.0" min="0.5" max="20" step="0.5" style="width: 80px; padding: 4px 8px; text-align: center;" oninput="updateBuilderPointsTotal()">
        </div>
      </div>
      <button type="button" class="btn btn-secondary" onclick="removeQuestionCard(${qId})" style="color: var(--danger); padding: 4px 10px; font-size: 0.82rem;" title="حذف این سوال">
        🗑️ حذف سوال
      </button>
    </div>

    <div class="form-group" style="margin-bottom: 12px;">
      <label class="form-label" style="font-weight: 600;">متن صورت سوال بالینی:</label>
      <textarea class="form-control q-text" rows="2" placeholder="متن کامل سوال بالینی یا تشخیصی را اینجا تایپ کنید..." required></textarea>
    </div>

    <!-- Clinical/Radiological Image Attachment -->
    <div style="background: #f8fafc; border: 1px dashed var(--border); border-radius: var(--radius-sm); padding: 12px; margin-bottom: 16px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
        <span style="font-size: 0.85rem; font-weight: 600; color: var(--navy);">📷 پیوست تصویر کیس بالینی / رادیوگرافی (اختیاری):</span>
        <button type="button" class="btn btn-secondary btn-remove-img" onclick="removeQuestionImage(${qId})" style="display: none; padding: 2px 8px; font-size: 0.75rem; color: var(--danger);">حذف تصویر ✕</button>
      </div>
      <div style="display: flex; align-items: center; gap: 10px;">
        <input type="file" accept="image/*" class="q-img-file" onchange="handleQuestionImageUpload(${qId}, this)" style="font-size: 0.8rem;">
        <input type="hidden" class="q-img-url" value="">
      </div>
      <div class="q-img-preview-container" style="display: none; margin-top: 8px;">
        <img src="" class="clinical-img-preview" alt="پیش‌نمایش تصویر بالینی">
      </div>
    </div>

    <!-- 4 Choices with Dynamic Radio Selector -->
    <div style="margin-top: 10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <label class="form-label" style="font-weight: 600; margin: 0;">گزینه‌های پاسخ (گزینه صحیح را مشخص کنید):</label>
        <span style="font-size: 0.78rem; color: var(--text-muted);">روی رادیوباتن کلیک کنید تا پاسخ صحیح علامت بخورد</span>
      </div>

      <div class="builder-choices-grid">
        ${[1, 2, 3, 4].map((cIdx) => `
          <div class="builder-choice-row ${cIdx === 1 ? 'is-correct' : ''}" id="choice-row-${qId}-${cIdx}">
            <input type="radio" name="correct_choice_${qId}" value="${cIdx - 1}" class="choice-correct-radio" ${cIdx === 1 ? 'checked' : ''} onchange="onCorrectChoiceChanged(${qId}, ${cIdx})">
            <span class="choice-correct-badge" id="badge-correct-${qId}-${cIdx}" style="display: ${cIdx === 1 ? 'inline-block' : 'none'};">✓ پاسخ صحیح</span>
            <input type="text" class="form-control c-text" placeholder="متن گزینه ${cIdx}..." required style="flex: 1;">
          </div>
        `).join("")}
      </div>
    </div>
  `;

  container.appendChild(card);
  renumberBuilderQuestions();
  updateBuilderPointsTotal();
}

function onCorrectChoiceChanged(qId, selectedIdx) {
  for (let i = 1; i <= 4; i++) {
    const row = document.getElementById(`choice-row-${qId}-${i}`);
    const badge = document.getElementById(`badge-correct-${qId}-${i}`);
    if (i === selectedIdx) {
      if (row) row.classList.add("is-correct");
      if (badge) badge.style.display = "inline-block";
    } else {
      if (row) row.classList.remove("is-correct");
      if (badge) badge.style.display = "none";
    }
  }
}

function removeQuestionCard(qId) {
  const container = document.getElementById("builder-questions-container");
  if (container.children.length <= 1) {
    alert("حداقل یک سوال باید در آزمون باقی بماند.");
    return;
  }
  const card = document.getElementById(`builder-q-${qId}`);
  if (card) {
    card.remove();
    renumberBuilderQuestions();
    updateBuilderPointsTotal();
  }
}

function renumberBuilderQuestions() {
  const container = document.getElementById("builder-questions-container");
  const cards = container.querySelectorAll(".builder-question-card");
  cards.forEach((card, idx) => {
    const label = card.querySelector(".q-number-label");
    if (label) label.textContent = `سوال شماره ${idx + 1}`;
  });
  const countEl = document.getElementById("builder-questions-count");
  if (countEl) countEl.textContent = cards.length;
}

function updateBuilderPointsTotal() {
  const container = document.getElementById("builder-questions-container");
  const pointInputs = container.querySelectorAll(".q-points");
  let total = 0;
  pointInputs.forEach(inp => {
    const val = parseFloat(inp.value) || 0;
    total += val;
  });
  total = Math.round(total * 100) / 100;

  const totalEl = document.getElementById("builder-total-points");
  if (totalEl) totalEl.textContent = `${total} / ۲۰`;

  const alertEl = document.getElementById("builder-points-alert");
  if (alertEl) {
    if (total === 20) {
      alertEl.style.display = "block";
      alertEl.style.background = "#d1fae5";
      alertEl.style.color = "#065f46";
      alertEl.style.border = "1px solid #a7f3d0";
      alertEl.textContent = "✓ مجموع بارم کاملاً تراز با نمره استاندارد (۲۰) است.";
    } else {
      alertEl.style.display = "block";
      alertEl.style.background = "#fef3c7";
      alertEl.style.color = "#92400e";
      alertEl.style.border = "1px solid #fde68a";
      alertEl.textContent = `توجه: مجموع بارم فعلی (${total}) با نمره استاندارد (۲۰) تراز نیست.`;
    }
  }
}

async function handleQuestionImageUpload(qId, input) {
  if (!input.files || input.files.length === 0) return;
  const file = input.files[0];
  const formData = new FormData();
  formData.append("file", file);

  try {
    const res = await fetch("/api/upload-image", {
      method: "POST",
      credentials: "same-origin",
      body: formData
    });

    if (res.ok) {
      const data = await res.json();
      const card = document.getElementById(`builder-q-${qId}`);
      if (card) {
        card.querySelector(".q-img-url").value = data.image_url;
        const previewImg = card.querySelector(".clinical-img-preview");
        previewImg.src = data.image_url;
        card.querySelector(".q-img-preview-container").style.display = "block";
        card.querySelector(".btn-remove-img").style.display = "inline-block";
      }
    } else {
      alert("خطا در بارگذاری تصویر سوال");
    }
  } catch (err) {
    alert("خطا در ارتباط با سرور هنگام آپلود تصویر");
  }
}

function removeQuestionImage(qId) {
  const card = document.getElementById(`builder-q-${qId}`);
  if (card) {
    card.querySelector(".q-img-url").value = "";
    card.querySelector(".q-img-file").value = "";
    card.querySelector(".q-img-preview-container").style.display = "none";
    card.querySelector(".btn-remove-img").style.display = "none";
  }
}

async function submitExamBuilder() {
  const title = document.getElementById("builder-exam-title").value.trim();
  const desc = document.getElementById("builder-exam-desc").value.trim();
  const duration = parseInt(document.getElementById("builder-exam-duration").value) || 20;
  const pass = parseFloat(document.getElementById("builder-exam-pass").value) || 10;
  const proctorAI = document.getElementById("builder-proctor-ai") ? document.getElementById("builder-proctor-ai").checked : true;
  const shuffle = document.getElementById("builder-shuffle") ? document.getElementById("builder-shuffle").checked : true;

  if (!title) {
    alert("لطفاً عنوان آزمون را وارد نمایید.");
    document.getElementById("builder-exam-title").focus();
    return;
  }

  const container = document.getElementById("builder-questions-container");
  const cards = container.querySelectorAll(".builder-question-card");

  if (cards.length === 0) {
    alert("آزمون باید حداقل شامل یک سوال باشد.");
    return;
  }

  const questions = [];

  for (let i = 0; i < cards.length; i++) {
    const card = cards[i];
    const qText = card.querySelector(".q-text").value.trim();
    if (!qText) {
      alert(`متن سوال شماره ${i + 1} خالی است.`);
      card.querySelector(".q-text").focus();
      return;
    }

    const points = parseFloat(card.querySelector(".q-points").value) || 1.0;
    const imgUrl = card.querySelector(".q-img-url").value || null;

    // Check which choice is selected as correct
    const checkedRadio = card.querySelector("input[type=radio]:checked");
    const correctIdx = checkedRadio ? parseInt(checkedRadio.value) : 0;

    const choiceInputs = card.querySelectorAll(".c-text");
    const choices = [];
    for (let c = 0; c < choiceInputs.length; c++) {
      const cVal = choiceInputs[c].value.trim();
      if (!cVal) {
        alert(`متن گزینه ${c + 1} در سوال شماره ${i + 1} خالی است.`);
        choiceInputs[c].focus();
        return;
      }
      choices.push({
        choice_text: cVal,
        is_correct: (c === correctIdx)
      });
    }

    questions.push({
      question_text: qText,
      question_type: "MCQ",
      points: points,
      image_url: imgUrl,
      choices: choices
    });
  }

  const selectedCourseId = parseInt(document.getElementById("builder-exam-course")?.value) || 1;

  try {
    const res = await fetch("/api/exams", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        course_id: selectedCourseId,
        title: title,
        description: desc,
        duration_minutes: duration,
        pass_marks: pass,
        proctoring_enabled: proctorAI,
        shuffle_questions: shuffle,
        questions: questions
      })
    });

    if (res.ok) {
      alert("✅ آزمون جدید با موفقیت طراحی، تدوین و در سامانه منتشر گردید.");
      showProfExamsTab();
    } else {
      const errData = await res.json().catch(() => ({}));
      alert(`خطا در ایجاد آزمون: ${errData.detail || "مشکل ناشناخته"}`);
    }
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function deleteProfessorExam(examId, examTitle) {
  const resolvedTitle = examTitle || (profExamsMap[examId] ? profExamsMap[examId].title : `آزمون ${examId}`);
  if (!confirm(`آیا از حذف آزمون «${resolvedTitle}» و کلیه سوابق آن اطمینان دارید؟`)) {
    return;
  }
  try {
    const res = await fetch(`/api/exams/${examId}`, {
      method: "DELETE",
      headers: apiHeaders()
    });
    if (res.ok) {
      alert("آزمون با موفقیت حذف گردید.");
      loadProfessorExams();
    } else {
      const err = await res.json().catch(() => ({}));
      alert(`خطا در حذف آزمون: ${err.detail || "مشکل ناشناخته"}`);
    }
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}


// ---------------------------------------------------------
// 5. Admin Portal Logic (Separated Role & Academic Controls)
// ---------------------------------------------------------
function showAdminTab(tabKey) {
  const tabs = ["overview", "professors", "students", "academics", "profile"];
  tabs.forEach(k => {
    const el = document.getElementById(`admin-tab-${k}`);
    const btn = document.getElementById(`admin-nav-${k}`);
    if (el) el.style.display = (k === tabKey) ? "block" : "none";
    if (btn) btn.classList.toggle("active", k === tabKey);
  });

  if (tabKey === "overview" || tabKey === "professors" || tabKey === "students") {
    loadAdminDashboard();
  } else if (tabKey === "academics") {
    loadAdminAcademics();
  } else if (tabKey === "profile") {
    fillProfileForm("admin");
  }
}

async function loadAdminDashboard() {
  try {
    const [statsRes, usersRes] = await Promise.all([
      fetch("/api/admin/stats", { headers: apiHeaders() }),
      fetch("/api/admin/users", { headers: apiHeaders() }),
    ]);

    if (statsRes.ok) {
      const stats = await statsRes.json();
      const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      setTxt("admin-stat-prof", stats.professors);
      setTxt("admin-stat-students", stats.students);
      setTxt("admin-stat-courses", stats.courses ?? 0);
      setTxt("admin-stat-exams", stats.exams);
      setTxt("admin-stat-violations", stats.violations);

      const pendingCount = stats.pending_professors || 0;
      const badge = document.getElementById("admin-pending-badge");
      if (badge) {
        badge.textContent = pendingCount;
        badge.style.display = pendingCount > 0 ? "inline-block" : "none";
      }
      const pendingAlert = document.getElementById("admin-pending-alert");
      const pendingTxt = document.getElementById("admin-pending-alert-text");
      if (pendingAlert && pendingTxt) {
        pendingAlert.style.display = pendingCount > 0 ? "block" : "none";
        pendingTxt.textContent = `⏳ ${pendingCount} درخواست ثبت‌نام استاد در انتظار تأیید و فعال‌سازی مدیر است.`;
      }
    }

    if (usersRes.ok) {
      adminAllUsers = await usersRes.json();
      renderAdminOverviewUsers();
      renderAdminRoleTables();
    }
  } catch (err) {
    console.error("Failed to load admin stats:", err);
  }
}

function renderStatusPill(isActive) {
  return isActive === 0
    ? `<span class="status-pill status-pill-pending">غیرفعال / در انتظار تأیید</span>`
    : `<span class="status-pill status-pill-active">فعال</span>`;
}

function renderAdminOverviewUsers() {
  const tbody = document.getElementById("admin-overview-recent-users");
  if (!tbody) return;
  const recent = adminAllUsers.slice(0, 8);
  tbody.innerHTML = recent.map(u => `
    <tr>
      <td><strong>${escapeHtml(u.full_name)}</strong></td>
      <td><span class="role-badge role-${escapeHtml(u.role)}">${u.role === 'PROFESSOR' ? 'استاد' : (u.role === 'ADMIN' ? 'مدیر' : 'دانشجو')}</span></td>
      <td>${escapeHtml(u.student_code || u.employee_code || u.national_id)}</td>
      <td style="font-size: 0.82rem;">${escapeHtml(u.email)}</td>
      <td>${renderStatusPill(u.is_active)}</td>
    </tr>
  `).join("");
}

function renderAdminRoleTables() {
  const profSearch = (document.getElementById("admin-prof-search")?.value || "").trim().toLowerCase();
  const stuSearch = (document.getElementById("admin-stu-search")?.value || "").trim().toLowerCase();

  const renderRows = (users, codeKey) => {
    if (users.length === 0) {
      return `<tr><td colspan="4" style="text-align: center; color: var(--text-muted);">موردی یافت نشد.</td></tr>`;
    }
    return users.map(u => {
      const nextStatus = u.is_active === 0 ? 1 : 0;
      const toggleLabel = u.is_active === 0 ? "✓ تأیید و فعال" : "غیرفعال";
      const toggleBtnClass = u.is_active === 0 ? "btn btn-primary" : "btn btn-secondary";
      return `
        <tr>
          <td>
            <strong>${escapeHtml(u.full_name)}</strong>
            <div style="font-size: 0.76rem; color: var(--text-muted);">${escapeHtml(u.email)} ${u.academic_rank ? `| ${escapeHtml(u.academic_rank)}` : ""}</div>
          </td>
          <td>
            <div>${escapeHtml(u[codeKey] || "--")}</div>
            <div style="font-size: 0.75rem; color: var(--text-muted);">ملی: ${escapeHtml(u.national_id)}</div>
          </td>
          <td>${renderStatusPill(u.is_active)}</td>
          <td>
            <div style="display: flex; gap: 6px; flex-wrap: wrap;">
              <button type="button" class="${toggleBtnClass}" onclick="toggleAdminUserStatus(${u.id}, ${nextStatus})" style="padding: 4px 8px; font-size: 0.76rem;">${toggleLabel}</button>
              <button type="button" class="btn btn-secondary" onclick="promptResetUserPassword(${u.id})" style="padding: 4px 8px; font-size: 0.76rem;">🔑 رمز</button>
            </div>
          </td>
        </tr>
      `;
    }).join("");
  };

  const profs = adminAllUsers.filter(u => u.role === "PROFESSOR" && (!profSearch || `${u.full_name} ${u.national_id} ${u.employee_code || ""} ${u.email}`.toLowerCase().includes(profSearch)));
  const stus = adminAllUsers.filter(u => u.role === "STUDENT" && (!stuSearch || `${u.full_name} ${u.national_id} ${u.student_code || ""} ${u.email}`.toLowerCase().includes(stuSearch)));

  const profTbody = document.getElementById("admin-professors-tbody");
  if (profTbody) profTbody.innerHTML = renderRows(profs, "employee_code");

  const stuTbody = document.getElementById("admin-students-tbody");
  if (stuTbody) stuTbody.innerHTML = renderRows(stus, "student_code");
}

async function handleAdminCreateRoleUser(e, role) {
  e.preventDefault();
  const isProf = role === "PROFESSOR";
  const prefix = isProf ? "admin-prof" : "admin-stu";

  const payload = {
    role: role,
    full_name: document.getElementById(`${prefix}-name`).value.trim(),
    national_id: document.getElementById(`${prefix}-nid`).value.trim(),
    email: document.getElementById(`${prefix}-email`).value.trim(),
    phone_number: document.getElementById(`${prefix}-phone`).value.trim(),
    department: document.getElementById(`${prefix}-dept`).value.trim(),
    academic_rank: document.getElementById(`${prefix}-rank`).value.trim(),
    password: document.getElementById(`${prefix}-pass`).value,
    employee_code: isProf ? document.getElementById("admin-prof-code").value.trim() : null,
    student_code: !isProf ? document.getElementById("admin-stu-code").value.trim() : null,
    is_active: 1,
  };

  try {
    const res = await fetch("/api/admin/users", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در ایجاد کاربر");
      return;
    }
    alert(`✅ حساب ${isProf ? "استاد" : "دانشجو"} با موفقیت ایجاد و فعال شد.`);
    document.getElementById(isProf ? "admin-create-prof-form" : "admin-create-stu-form").reset();
    loadAdminDashboard();
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function toggleAdminUserStatus(userId, newStatus) {
  try {
    const res = await fetch(`/api/admin/users/${userId}/status`, {
      method: "PATCH",
      headers: apiHeaders(),
      body: JSON.stringify({ is_active: newStatus }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در تغییر وضعیت کاربر");
      return;
    }
    loadAdminDashboard();
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function promptResetUserPassword(userId) {
  const targetUser = adminAllUsers.find(u => u.id === userId);
  const nameLabel = targetUser ? targetUser.full_name : `کاربر ${userId}`;
  const newPassword = prompt(`رمز عبور جدید برای «${nameLabel}» (حداقل ۶ کاراکتر) را وارد کنید:`);
  if (!newPassword) return;
  if (newPassword.length < 6) {
    alert("رمز عبور جدید باید حداقل ۶ کاراکتر باشد.");
    return;
  }

  try {
    const res = await fetch(`/api/admin/users/${userId}/reset-password`, {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ new_password: newPassword }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "خطا در بازنشانی رمز عبور");
      return;
    }
    alert("✅ رمز عبور با موفقیت بازنشانی شد.");
  } catch (err) {
    alert("خطا در ارتباط با سرور");
  }
}

async function loadAdminAcademics() {
  try {
    if (adminAllUsers.length === 0) {
      const usersRes = await fetch("/api/admin/users", { headers: apiHeaders() });
      if (usersRes.ok) adminAllUsers = await usersRes.json();
    }

    const profSelect = document.getElementById("admin-course-prof");
    if (profSelect) {
      const profs = adminAllUsers.filter(u => u.role === "PROFESSOR");
      profSelect.innerHTML = profs.map(p =>
        `<option value="${p.id}">${escapeHtml(p.full_name)} (${escapeHtml(p.employee_code || p.national_id)})</option>`
      ).join("");
    }

    const [coursesRes, examsRes] = await Promise.all([
      fetch("/api/courses", { headers: apiHeaders() }),
      fetch("/api/admin/exams", { headers: apiHeaders() }),
    ]);

    if (coursesRes.ok) {
      const courses = await coursesRes.json();
      const cTbody = document.getElementById("admin-courses-tbody");
      if (cTbody) {
        cTbody.innerHTML = courses.map(c => `
          <tr>
            <td><strong>${escapeHtml(c.title)}</strong></td>
            <td style="direction: ltr;">${escapeHtml(c.code)}</td>
            <td>${escapeHtml(c.professor_name || "--")}</td>
            <td>${c.exams_count || 0}</td>
          </tr>
        `).join("");
      }
    }

    if (examsRes.ok) {
      const exams = await examsRes.json();
      const eTbody = document.getElementById("admin-all-exams-tbody");
      if (eTbody) {
        eTbody.innerHTML = exams.map(e => `
          <tr>
            <td><strong>${escapeHtml(e.title)}</strong></td>
            <td>${escapeHtml(e.course_title)}</td>
            <td>${escapeHtml(e.professor_name)}</td>
            <td>${e.questions_count} سوال / ${e.duration_minutes} دقیقه</td>
            <td>${e.attempts_count} نفر</td>
          </tr>
        `).join("");
      }
    }
  } catch (err) {
    console.error("Failed to load admin academics:", err);
  }
}
