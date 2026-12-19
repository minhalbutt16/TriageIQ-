(function () {
  if (!document.querySelector('script[src*="live3d.js"]')) {
    const s = document.createElement("script");
    s.src = "/static/live3d.js";
    document.head.appendChild(s);
  }

  window.initTriageShell = function (pageTitle) {
    const token = localStorage.getItem("triageiq_token");
    const user = JSON.parse(localStorage.getItem("triageiq_user") || "null");
    if (!token || !user) {
      window.location.href = "/";
      return null;
    }

    const path = window.location.pathname;
    const isAdmin = user.role === "admin";
    const isDoctor = user.role === "doctor" || isAdmin;

    const sidebarHTML = `
      <aside class="sidebar" id="triageSidebar">
        <div class="sidebar-brand">
          <img src="/static/logo.svg" alt="TriageIQ" class="sidebar-logo" style="background:none;" />
          <div>
            <div class="sidebar-title">TriageIQ</div>
            <div class="sidebar-sub">Smart Hospital v3.0</div>
          </div>
        </div>

        <div class="nav-section">Dashboards &amp; Care</div>
        ${isAdmin ? `<a class="side-link ${path === '/admin' ? 'active' : ''}" href="/admin">Admin Dashboard</a>` : ""}
        <a class="side-link ${path === '/statistics' ? 'active' : ''}" href="/statistics">Hospital Statistics</a>
        <a class="side-link ${path === '/appointments' ? 'active' : ''}" href="/appointments">Appointments</a>
        <a class="side-link ${path === '/patients' ? 'active' : ''}" href="/patients">Patients &amp; History</a>
        <a class="side-link ${path === '/doctors' ? 'active' : ''}" href="/doctors">Doctors &amp; Skills</a>
        <a class="side-link ${path === '/qr-scan' ? 'active' : ''}" href="/qr-scan">QR Scanner (Cross-Hosp)</a>

        <div class="nav-section">Emergency Triage Flow</div>
        <a class="side-link ${path === '/reception' ? 'active' : ''}" href="/reception">1. Reception &amp; Auto-QR</a>
        <a class="side-link ${path === '/scan-room' ? 'active' : ''}" href="/scan-room">2. Scan Room AI</a>
        <a class="side-link ${path === '/lab' ? 'active' : ''}" href="/lab">3. Lab &amp; Support</a>
        <a class="side-link ${path === '/departments' ? 'active' : ''}" href="/departments">4. Departments</a>
        <a class="side-link ${path === '/alerts' ? 'active' : ''}" href="/alerts">5. Alerts &amp; Beds</a>
        ${isDoctor ? `<a class="side-link ${path === '/doctor' ? 'active' : ''}" href="/doctor">6. Doctor Mobile/Tab</a>` : ""}
        <a class="side-link ${path === '/monitor' ? 'active' : ''}" href="/monitor">7. Bedside Monitor</a>
        <a class="side-link ${path === '/discharge' ? 'active' : ''}" href="/discharge">8. Discharge &amp; PDF</a>

        ${isAdmin ? `
          <div class="nav-section">Administration</div>
          <a class="side-link ${path === '/admin/users' ? 'active' : ''}" href="/admin/users">Hospitals &amp; Users</a>
          <a class="side-link ${path === '/admin/governance' ? 'active' : ''}" href="/admin/governance">Correction &amp; Deletes</a>
        ` : ""}
        <div class="nav-section">Account</div>
        <a class="side-link ${path === '/settings' ? 'active' : ''}" href="/settings">Profile &amp; Settings</a>
      </aside>
    `;

    const existingRoot = document.getElementById("shellRoot");
    if (existingRoot) {
      const content = existingRoot.innerHTML;
      existingRoot.outerHTML = `
        <div class="app-shell">
          ${sidebarHTML}
          <div class="main-area">
            <header class="topbar">
              <div style="display:flex; align-items:center; gap:10px;">
                <button class="mobile-menu-btn" onclick="document.getElementById('triageSidebar').classList.toggle('open')">☰</button>
                <div class="brand">${pageTitle} <span>${user.hospital_id ? `Hospital #${user.hospital_id}` : 'Multi-Hospital'}</span></div>
              </div>
              <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                <a href="/qr-scan" class="btn btn-teal btn-sm">Scan QR Code</a>
                <button class="notif-pill" id="shellNotifBtn" onclick="window.location.href='/alerts'"><span class="live-dot"></span>3D Live Telemetry</button>
                <span style="font-size:13px; color:#e2e8f0; font-weight:600;">${user.full_name} <span class="badge badge-blue">${user.role}</span></span>
                <button class="btn btn-outline btn-sm" onclick="shellLogout()">Logout</button>
              </div>
            </header>
            <main class="container">${content}</main>
          </div>
        </div>
      `;
    }

    window.shellLogout = function () {
      if (window.TriageAlarm) window.TriageAlarm.stopSiren();
      localStorage.clear();
      window.location.href = "/";
    };

    return { token, user };
  };
})();
