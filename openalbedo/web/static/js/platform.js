/* OpenAlbedo shared platform behaviours.
   Progressive enhancement only: every page remains readable without JavaScript. */

(() => {
  "use strict";

  const doc = document;

  function toastRegion() {
    let region = doc.querySelector(".toast-region");
    if (!region) {
      region = doc.createElement("div");
      region.className = "toast-region";
      region.setAttribute("aria-live", "polite");
      region.setAttribute("aria-atomic", "false");
      doc.body.appendChild(region);
    }
    return region;
  }

  function toast(message, tone = "info", timeout = 5000) {
    const node = doc.createElement("div");
    node.className = "toast";
    node.dataset.tone = tone;
    node.setAttribute("role", tone === "error" ? "alert" : "status");
    const text = doc.createElement("span");
    text.textContent = message;
    const close = doc.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Dismiss notification");
    close.textContent = "×";
    node.append(text, close);

    let timer = null;
    const stop = () => {
      if (timer) {
        window.clearTimeout(timer);
        timer = null;
      }
    };
    const start = () => {
      if (timeout <= 0 || timer || !node.isConnected) return;
      timer = window.setTimeout(() => node.remove(), timeout);
    };
    close.addEventListener("click", () => node.remove());
    node.addEventListener("mouseenter", stop);
    node.addEventListener("mouseleave", start);
    node.addEventListener("focusin", stop);
    node.addEventListener("focusout", () => {
      if (!node.contains(doc.activeElement)) start();
    });
    toastRegion().appendChild(node);
    start();
    return node;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    let body = {};
    try {
      body = await response.json();
    } catch (_) {
      body = {};
    }
    if (!response.ok) {
      if (response.status === 429) {
        toast("Too many requests. Please wait a minute and try again.", "error", 8000);
      }
      const detail = typeof body.detail === "string" ? body.detail : `Request failed (${response.status}).`;
      throw new Error(detail);
    }
    return body;
  }

  function setMessage(form, message, tone) {
    const el = form.querySelector(".form-message");
    if (!el) return;
    el.textContent = message || "";
    if (tone) el.dataset.tone = tone;
    else delete el.dataset.tone;
  }

  function payloadFrom(form) {
    const data = new FormData(form);
    const payload = {};
    data.forEach((value, key) => {
      const text = String(value);
      if (!text.trim()) return;
      // Passwords and recovery phrases may intentionally contain edge spaces.
      payload[key] = /password|phrase/i.test(key) ? text : text.trim();
    });
    return payload;
  }

  let flagSeq = 0;

  function fieldAnchor(field) {
    return field.parentElement && field.parentElement.classList.contains("password-control") ? field.parentElement : field;
  }

  function flagField(form, name, message) {
    const field = form.elements.namedItem(name);
    if (!field || typeof field.focus !== "function") return;
    field.setAttribute("aria-invalid", "true");
    if (!field.dataset.describedByOriginal) {
      field.dataset.describedByOriginal = field.getAttribute("aria-describedby") || "";
    }
    let hint = form.querySelector(`[data-field-error="${name}"]`);
    if (!hint) {
      hint = doc.createElement("p");
      hint.className = "field-hint field-error";
      hint.dataset.fieldError = name;
      hint.setAttribute("role", "alert");
      fieldAnchor(field).insertAdjacentElement("afterend", hint);
    }
    hint.textContent = message;
    hint.id = `field-error-${++flagSeq}`;
    const describedBy = [...new Set([field.dataset.describedByOriginal, hint.id].filter(Boolean))];
    field.setAttribute("aria-describedby", describedBy.join(" "));
    field.focus();
  }

  function clearFieldFlags(form) {
    form.querySelectorAll('[aria-invalid="true"]').forEach(field => {
      field.removeAttribute("aria-invalid");
      if (field.dataset.describedByOriginal) {
        field.setAttribute("aria-describedby", field.dataset.describedByOriginal);
        delete field.dataset.describedByOriginal;
      } else {
        field.removeAttribute("aria-describedby");
      }
    });
    form.querySelectorAll("[data-field-error]").forEach(hint => hint.remove());
  }

  /* --- Account menu -------------------------------------------------------- */

  function bindSignout(button) {
    if (!button || button.dataset.signoutBound === "true") return;
    button.dataset.signoutBound = "true";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await api("/api/v1/auth/logout", { method: "POST", body: "{}" });
        window.location.assign("/");
      } catch (error) {
        toast(error.message || "Sign out failed.", "error");
        button.disabled = false;
      }
    });
  }

  function initAccountMenu() {
    const menu = doc.querySelector("[data-account-menu]");
    if (!menu) return;
    const trigger = menu.querySelector("[data-account-menu-trigger]");
    const panel = menu.querySelector("[data-account-menu-panel]");
    if (!trigger || !panel) return;

    const close = () => {
      trigger.setAttribute("aria-expanded", "false");
      panel.hidden = true;
    };
    const open = () => {
      trigger.setAttribute("aria-expanded", "true");
      panel.hidden = false;
    };

    trigger.addEventListener("click", () => {
      if (panel.hidden) open();
      else close();
    });
    doc.addEventListener("click", (event) => {
      if (!menu.contains(event.target)) close();
    });
    doc.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !panel.hidden) {
        close();
        trigger.focus();
      }
    });
    menu.addEventListener("focusout", (event) => {
      if (!menu.contains(event.relatedTarget)) close();
    });

    bindSignout(panel.querySelector("[data-signout]"));
  }

  /* --- Authentication and support forms ------------------------------------ */

  // Only same-site paths: "/x" but not "//host", "/\host" or anything with a scheme.
  const safeNextPath = () => {
    const requested = new URLSearchParams(window.location.search).get("next") || "";
    const second = requested.charAt(1);
    const ok = requested.charAt(0) === "/" && second !== "/" && second !== String.fromCharCode(92)
      && !/[\s\u0000-\u001f]/.test(requested);
    return ok ? requested : "";
  };

  const formHandlers = {
    signin: async (form) => {
      const payload = payloadFrom(form);
      if (!payload.portal_type) delete payload.portal_type;
      const result = await api("/api/v1/auth/login", { method: "POST", body: JSON.stringify(payload) });
      setMessage(form, "Signed in. Redirecting…", "success");
      window.location.assign(safeNextPath() || result.redirect_to || "/account");
    },
    signup: async (form) => {
      const payload = payloadFrom(form);
      delete payload.confirm_password;
      if (payload.password !== (new FormData(form).get("confirm_password") || "")) {
        flagField(form, "confirm_password", "Passwords do not match.");
        throw new Error("Passwords do not match.");
      }
      await api("/api/v1/auth/register", { method: "POST", body: JSON.stringify(payload) });
      setMessage(form, "Account created. Redirecting…", "success");
      window.location.assign(safeNextPath() || "/explorer/deep");
    },
    forgot: async (form) => {
      const payload = payloadFrom(form);
      const newPassword = payload.new_password || "";
      if (payload.email && payload.recovery_phrase && newPassword) {
        await api("/api/v1/auth/password-reset/phrase", { method: "POST", body: JSON.stringify(payload) });
        setMessage(form, "Password updated. You can now sign in.", "success");
        return;
      }
      setMessage(form, "Enter your email, recovery phrase and a new password to reset access.", "error");
    },
    reset: async (form) => {
      const payload = payloadFrom(form);
      if (payload.password !== payload.confirm_password) {
        flagField(form, "confirm_password", "Passwords do not match.");
        throw new Error("Passwords do not match.");
      }
      const body = {
        email: payload.email,
        reset_token: payload.reset_token,
        new_password: payload.password,
      };
      await api("/api/v1/auth/password-reset/confirm", { method: "POST", body: JSON.stringify(body) });
      setMessage(form, "Password updated. You can now sign in.", "success");
    },
    profile: async (form) => {
      const payload = payloadFrom(form);
      if (payload.new_password && payload.new_password !== payload.confirm_password) {
        flagField(form, "confirm_password", "Passwords do not match.");
        throw new Error("Passwords do not match.");
      }
      if (payload.confirm_password) delete payload.confirm_password;
      await api("/api/v1/auth/profile", { method: "PATCH", body: JSON.stringify(payload) });
      setMessage(form, "Profile updated.", "success");
      toast("Profile saved.", "success");
    },
    contact: async (form) => {
      const payload = payloadFrom(form);
      const result = await api("/api/v1/support/contact", { method: "POST", body: JSON.stringify(payload) });
      form.reset();
      setMessage(form, `Inquiry ${result.inquiry_id} received. Our team will follow up.`, "success");
      toast("Inquiry submitted.", "success");
    },
  };

  function initSigninPortalAssist() {
    const form = doc.querySelector('form[data-api-form="signin"]');
    if (!form) return;
    const email = form.querySelector('input[name="email"]');
    const portal = form.querySelector('select[name="portal_type"]');
    if (!email || !portal) return;

    const hint = doc.createElement("span");
    hint.className = "field-hint signin-portal-hint";
    hint.setAttribute("role", "status");
    hint.setAttribute("aria-live", "polite");
    portal.parentElement.appendChild(hint);

    portal.addEventListener("change", () => { portal.dataset.manual = "true"; });
    email.addEventListener("input", () => {
      const value = email.value.trim().toLowerCase();
      const municipal = /@[^@\s]+\.gov(\.[a-z]{2})?$/.test(value) || /@bmc\./.test(value);
      if (municipal && portal.dataset.manual !== "true" && portal.value !== "municipal") {
        portal.value = "municipal";
        hint.textContent = "Municipal email detected — portal switched for you.";
      } else if (!municipal) {
        hint.textContent = "";
      }
    });
  }

  function initPasswordAffordances() {
    doc.querySelectorAll('input[type="password"]').forEach((input) => {
      if (input.dataset.passwordReady === "true") return;
      input.dataset.passwordReady = "true";
      const control = doc.createElement("span");
      control.className = "password-control";
      input.parentNode.insertBefore(control, input);
      control.appendChild(input);

      const toggle = doc.createElement("button");
      toggle.type = "button";
      toggle.className = "password-toggle";
      toggle.textContent = "Show";
      toggle.setAttribute("aria-label", "Show password");
      toggle.setAttribute("aria-pressed", "false");
      toggle.addEventListener("click", () => {
        const visible = input.type === "text";
        input.type = visible ? "password" : "text";
        toggle.textContent = visible ? "Show" : "Hide";
        toggle.setAttribute("aria-label", visible ? "Show password" : "Hide password");
        toggle.setAttribute("aria-pressed", String(!visible));
        input.focus();
      });
      control.appendChild(toggle);
    });
  }

  function initPasswordStrength() {
    doc.querySelectorAll("input[data-password-strength]").forEach((input) => {
      if (input.dataset.strengthReady === "true") return;
      input.dataset.strengthReady = "true";
      const meter = doc.createElement("div");
      meter.className = "password-strength";
      meter.setAttribute("role", "progressbar");
      meter.setAttribute("aria-valuemin", "0");
      meter.setAttribute("aria-valuemax", "100");
      const bar = doc.createElement("span");
      bar.className = "password-strength-bar";
      const label = doc.createElement("span");
      label.className = "password-strength-label";
      meter.append(bar, label);
      fieldAnchor(input).insertAdjacentElement("afterend", meter);

      const update = () => {
        const value = input.value || "";
        let score = 0;
        if (value.length >= 8) score += 1;
        if (value.length >= 12) score += 1;
        if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score += 1;
        if (/\d/.test(value)) score += 1;
        if (/[^A-Za-z0-9]/.test(value)) score += 1;
        if (!value) score = 0;
        const names = ["Enter a password", "Too short", "Fair", "Good", "Strong", "Excellent"];
        meter.dataset.level = String(score);
        meter.setAttribute("aria-valuenow", String(score * 20));
        meter.setAttribute("aria-valuetext", names[score]);
        label.textContent = names[score];
        bar.style.width = `${score * 20}%`;
      };
      input.addEventListener("input", update);
      update();
    });
  }

  function initForms() {
    doc.querySelectorAll("form[data-api-form]").forEach((form) => {
      const handler = formHandlers[form.dataset.apiForm];
      if (!handler) return;
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        clearFieldFlags(form);
        setMessage(form, "", null);

        if (!form.checkValidity()) {
          const invalid = [...form.querySelectorAll(":invalid")].find(el => el.offsetParent !== null) || form.querySelector(":invalid");
          if (invalid) {
            invalid.setAttribute("aria-invalid", "true");
            const reason = invalid.validationMessage;
            if (reason && invalid.name) flagField(form, invalid.name, reason);
            else invalid.focus();
          }
          setMessage(form, "Please check the highlighted fields.", "error");
          return;
        }

        const button = form.querySelector('button[type="submit"]');
        const originalLabel = button ? button.textContent : "";
        if (button) {
          button.disabled = true;
          button.setAttribute("aria-busy", "true");
          button.textContent = "Working…";
        }
        try {
          await handler(form);
        } catch (error) {
          setMessage(form, error.message || "The request could not be completed.", "error");
        } finally {
          if (button && button.isConnected) {
            button.disabled = false;
            button.removeAttribute("aria-busy");
            button.textContent = originalLabel;
          }
        }
      });
    });
  }

  /* --- Reflection Lab ------------------------------------------------------ */

  function initLab() {
    const scene = doc.querySelector("[data-lab-scene]");
    if (!scene) return;
    const sunInput = doc.querySelector("[data-lab-sun]");
    const status = doc.querySelector("[data-lab-status]");
    const reset = doc.querySelector("[data-lab-reset]");
    const surfaceButtons = [...doc.querySelectorAll("[data-lab-surface]")];
    const zoomButtons = [...doc.querySelectorAll("[data-lab-zoom]")];
    const state = { sun: 62, rotation: -28, zoom: 1, surface: "roof" };
    const labels = { roof: "Reflective roof coating", street: "Dark street asphalt", green: "Vegetated surface" };
    const colors = { roof: "#d5e0ec", street: "#5b6472", green: "#7fa477" };
    let pointer = null;

    function render() {
      scene.style.setProperty("--sun-position", `${state.sun}%`);
      scene.style.setProperty("--lab-rotation", `${state.rotation}deg`);
      scene.style.setProperty("--lab-zoom", String(state.zoom));
      scene.style.setProperty("--surface-color", colors[state.surface]);
      scene.style.setProperty("--shadow-opacity", state.surface === "green" ? "0.14" : "0.3");
      if (sunInput) sunInput.value = String(state.sun);
      surfaceButtons.forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.labSurface === state.surface));
        button.classList.toggle("is-active", button.dataset.labSurface === state.surface);
      });
      if (status) {
        status.textContent = `${labels[state.surface]} · sun ${state.sun}% · ${Math.round(state.rotation)}° rotation`;
      }
    }

    if (sunInput) sunInput.addEventListener("input", () => { state.sun = Number(sunInput.value); render(); });
    surfaceButtons.forEach((button) => button.addEventListener("click", () => { state.surface = button.dataset.labSurface; render(); }));
    zoomButtons.forEach((button) => button.addEventListener("click", () => {
      const delta = button.dataset.labZoom === "in" ? 0.06 : -0.06;
      state.zoom = Math.max(0.82, Math.min(1.18, state.zoom + delta));
      render();
    }));

    scene.addEventListener("pointerdown", (event) => {
      if (event.target.closest("[data-lab-zoom]")) return;
      pointer = { x: event.clientX, rotation: state.rotation };
      scene.classList.add("is-dragging");
      scene.setPointerCapture(event.pointerId);
    });
    scene.addEventListener("pointermove", (event) => {
      if (!pointer) return;
      state.rotation = Math.max(-70, Math.min(70, pointer.rotation + (event.clientX - pointer.x) * 0.35));
      render();
    });
    const endPointer = () => { pointer = null; scene.classList.remove("is-dragging"); };
    scene.addEventListener("pointerup", endPointer);
    scene.addEventListener("pointercancel", endPointer);
    scene.addEventListener("wheel", (event) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      state.zoom = Math.max(0.82, Math.min(1.18, state.zoom - event.deltaY * 0.0006));
      render();
    }, { passive: false });
    scene.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft") state.rotation = Math.max(-70, state.rotation - 4);
      else if (event.key === "ArrowRight") state.rotation = Math.min(70, state.rotation + 4);
      else if (event.key === "ArrowUp") state.zoom = Math.min(1.18, state.zoom + 0.03);
      else if (event.key === "ArrowDown") state.zoom = Math.max(0.82, state.zoom - 0.03);
      else return;
      event.preventDefault();
      render();
    });
    if (reset) reset.addEventListener("click", () => { state.sun = 62; state.rotation = -28; state.zoom = 1; state.surface = "roof"; render(); });
    render();
  }

  /* --- Report catalogue ---------------------------------------------------- */

  function initReports() {
    const search = doc.querySelector("[data-report-search]");
    const filters = [...doc.querySelectorAll("[data-report-filter]")];
    const items = [...doc.querySelectorAll("[data-report-item]")];
    const empty = doc.querySelector("[data-report-empty]");
    const status = doc.querySelector("[data-report-status]");
    if (!search || items.length === 0) return;
    let active = "all";

    function apply() {
      const query = search.value.trim().toLowerCase();
      let visible = 0;
      items.forEach((item) => {
        const matchesQuery = !query || item.textContent.toLowerCase().includes(query);
        const matchesFilter = active === "all" || (item.dataset.reportStatus || "").toLowerCase() === active;
        const show = matchesQuery && matchesFilter;
        item.hidden = !show;
        if (show) visible += 1;
      });
      if (empty) empty.hidden = visible !== 0;
      if (status) status.textContent = `${visible} of ${items.length} report(s) shown.`;
    }

    filters.forEach((button) => button.setAttribute("aria-pressed", button.classList.contains("is-active") ? "true" : "false"));
    search.addEventListener("input", apply);
    filters.forEach((button) => button.addEventListener("click", () => {
      active = button.dataset.reportFilter;
      filters.forEach((other) => {
        const isActive = other === button;
        other.classList.toggle("is-active", isActive);
        other.setAttribute("aria-pressed", String(isActive));
      });
      apply();
    }));
    apply();
  }

  function initSectionNav() {
    const nav = doc.querySelector(".editorial-toc");
    if (!nav) return;
    const links = [...nav.querySelectorAll('a[href^="#"]')];
    const sections = links
      .map((link) => doc.querySelector(link.getAttribute("href")))
      .filter(Boolean);
    if (!sections.length) return;

    const setActive = (id) => {
      links.forEach((link) => {
        const isActive = link.getAttribute("href") === `#${id}`;
        link.classList.toggle("is-active", isActive);
        if (isActive) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      });
    };

    let ticking = false;
    const update = () => {
      const marker = window.innerHeight * 0.35;
      let current = sections[0].id;
      sections.forEach((section) => {
        if (section.getBoundingClientRect().top <= marker) current = section.id;
      });
      setActive(current);
    };
    const schedule = () => {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(() => {
        ticking = false;
        update();
      });
    };

    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    update();
  }

  /* --- Municipal governance administration --------------------------------- */

  async function initAdminGovernance() {
    const root = doc.querySelector("[data-governance]");
    if (!root) return;
    const bootstrapStatus = root.querySelector("[data-bootstrap-status]");
    const bootstrapForm = root.querySelector("[data-bootstrap-form]");
    const bootstrapMessage = root.querySelector("[data-bootstrap-message]");
    const officerList = root.querySelector("[data-officer-list]");
    const officerStatus = root.querySelector("[data-officer-status]");
    const createForm = root.querySelector("[data-create-user-form]");
    const createMessage = root.querySelector("[data-create-user-message]");
    const updateForm = root.querySelector("[data-update-user-form]");
    const updateMessage = root.querySelector("[data-update-user-message]");
    const selectedOfficer = root.querySelector("[data-selected-officer]");
    const resetToken = root.querySelector("[data-reset-token]");
    let selectedOfficerId = "";

    async function loadBootstrapStatus() {
      if (!bootstrapStatus) return;
      try {
        const data = await api("/api/v1/auth/municipal/bootstrap-status");
        bootstrapStatus.textContent = data.has_municipal_admin
          ? "A municipal administrator already exists. Bootstrap is permanently closed."
          : data.bootstrap_enabled
            ? "No municipal administrator exists. Bootstrap is enabled with the configured server key."
            : "No municipal administrator exists. Configure OPENALBEDO_ADMIN_KEY or use the CLI provisioning utility.";
      } catch (error) {
        bootstrapStatus.textContent = error.message || "Could not read bootstrap status.";
      }
    }

    async function loadOfficers() {
      if (!officerList) return;
      try {
        const data = await api("/api/v1/municipal/officers");
        officerList.replaceChildren();
        const officers = data.officers || [];
        if (officerStatus) {
          officerStatus.textContent = `${officers.length} municipal officer${officers.length === 1 ? "" : "s"} found.`;
        }
        if (!officers.length) {
          officerList.appendChild(node("p", "muted-small", "No municipal officers visible to this session."));
          return;
        }
        officers.forEach((officer) => {
          const row = node("div", "distribution-row");
          const select = node("button", "button button-light", `${officer.full_name || officer.email} · ${officer.role}`);
          select.type = "button";
          select.addEventListener("click", () => {
            selectedOfficerId = officer.user_id;
            if (selectedOfficer) selectedOfficer.textContent = `${officer.full_name || officer.email} (${officer.jurisdiction || "no jurisdiction"})`;
            if (updateForm && updateForm.elements.role) updateForm.elements.role.value = officer.role || "";
            if (updateForm && updateForm.elements.jurisdiction) updateForm.elements.jurisdiction.value = officer.jurisdiction || "";
          });
          row.append(select, node("span", "muted-small", officer.jurisdiction || ""));
          officerList.appendChild(row);
        });
      } catch (error) {
        officerList.replaceChildren(node("p", "muted-small", error.message || "Sign in as a municipal administrator to manage officers."));
        if (officerStatus) officerStatus.textContent = "Officer directory unavailable for this session.";
      }
    }

    if (bootstrapForm) {
      bootstrapForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await api("/api/v1/auth/municipal/bootstrap", { method: "POST", body: JSON.stringify(payloadFrom(bootstrapForm)) });
          setMessage(bootstrapForm, "First municipal administrator created.", "success");
          bootstrapForm.reset();
          await loadBootstrapStatus();
          await loadOfficers();
        } catch (error) { setMessage(bootstrapForm, error.message, "error"); }
      });
    }

    if (createForm) {
      createForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          const payload = payloadFrom(createForm);
          if (!payload.department) payload.department = "Bhubaneswar Municipal Corporation";
          const data = await api("/api/v1/municipal/admin/users", { method: "POST", body: JSON.stringify(payload) });
          setMessage(createForm, `Created ${data.user?.email || "officer"}.`, "success");
          await loadOfficers();
        } catch (error) { setMessage(createForm, error.message, "error"); }
      });
    }

    if (updateForm) {
      updateForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!selectedOfficerId) { setMessage(updateForm, "Select an officer first.", "error"); return; }
        try {
          const payload = payloadFrom(updateForm);
          Object.keys(payload).forEach((key) => { if (payload[key] === "") delete payload[key]; });
          if (payload.is_active !== undefined) payload.is_active = payload.is_active === "true";
          const data = await api(`/api/v1/municipal/admin/users/${encodeURIComponent(selectedOfficerId)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
          });
          setMessage(updateForm, `Updated ${data.user?.email || "officer"}.`, "success");
          await loadOfficers();
        } catch (error) { setMessage(updateForm, error.message, "error"); }
      });
    }

    if (resetToken) {
      resetToken.addEventListener("click", async () => {
        if (!selectedOfficerId) { setMessage(updateForm, "Select an officer first.", "error"); return; }
        try {
          const data = await api(`/api/v1/municipal/admin/users/${encodeURIComponent(selectedOfficerId)}/reset-token`, { method: "POST", body: "{}" });
          setMessage(updateForm, `Reset token issued. Expires in ${data.expires_in_seconds} seconds: ${data.reset_token}`, "success");
        } catch (error) { setMessage(updateForm, error.message, "error"); }
      });
    }

    await loadBootstrapStatus();
    await loadOfficers();
  }

  /* --- Shared DOM helpers --------------------------------------------------- */

  function node(tag, className, text) {
    const element = doc.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function formatTime(value) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric) || numeric <= 0) return value ? String(value) : "";
    return new Date(numeric * 1000).toLocaleString();
  }

  function metricCard(value, label) {
    const card = node("div", "metric-card");
    card.appendChild(node("strong", "", value));
    card.appendChild(node("span", "", label));
    return card;
  }

  function emptyCard(title, message) {
    const empty = node("div", "empty-state");
    empty.appendChild(node("h2", "", title));
    empty.appendChild(node("p", "", message));
    return empty;
  }

  /* --- Saved buildings ----------------------------------------------------- */

  async function initSaved() {
    const root = doc.querySelector("[data-saved-list]");
    if (!root) return;
    try {
      const data = await api("/api/v1/homeowner/saved-buildings");
      const items = data.items || [];
      root.replaceChildren();
      if (!items.length) {
        root.appendChild(emptyCard("No saved buildings yet", "Open the Explorer, select a building and save it to your account."));
        return;
      }
      items.forEach((item) => {
        const buildingId = item.building_id || item.id || "Building";
        const row = node("div", "distribution-row");
        const label = node("span", "", `${buildingId} · ${item.substrate || item.material || item.custom_label || "substrate pending"}`);
        const spacer = node("span", "");
        const actions = node("span", "");
        const open = node("a", "button button-light", "Open profile");
        open.href = `/buildings/${encodeURIComponent(buildingId)}`;
        const remove = node("button", "button button-danger", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          try {
            await api(`/api/v1/homeowner/saved-buildings/${encodeURIComponent(buildingId)}`, { method: "DELETE" });
            toast("Saved building removed.", "success");
            await initSaved();
          } catch (error) { toast(error.message, "error"); }
        });
        actions.append(open, remove);
        row.append(label, spacer, actions);
        root.appendChild(row);
      });
    } catch (error) {
      root.replaceChildren(node("p", "admin-status", error.message || "Could not load saved buildings."));
    }
  }

  /* --- Homeowner analysis history ------------------------------------------ */

  async function initHomeownerHistory() {
    const root = doc.querySelector("[data-homeowner-history]");
    if (!root) return;
    try {
      const data = await api("/api/v1/homeowner/history");
      const items = data.items || [];
      root.replaceChildren();
      if (!items.length) {
        root.appendChild(emptyCard("No analyses yet", "Open the Explorer and inspect a building to create your first analysis record."));
        return;
      }
      const list = node("div", "");
      items.slice(0, 12).forEach((item) => {
        const row = node("div", "distribution-row");
        row.appendChild(node("span", "", item.building_id || item.id || "Building"));
        row.appendChild(node("span", "muted-small", formatTime(item.created_at) || item.analysis_id || "Recent analysis"));
        row.appendChild(node("a", "button button-light", "View"));
        row.lastChild.href = `/buildings/${encodeURIComponent(item.building_id || item.id || "")}`;
        list.appendChild(row);
      });
      root.appendChild(list);
    } catch (error) {
      root.replaceChildren(node("p", "admin-status", error.message || "Could not load analysis history."));
    }
  }

  /* --- Municipal workspace -------------------------------------------------- */

  async function initMunicipalWorkspace() {
    const root = doc.querySelector("[data-municipal-workspace]");
    if (!root) return;
    const select = root.querySelector("[data-municipal-jurisdiction]");
    const status = root.querySelector("[data-municipal-status]");
    const metrics = root.querySelector("[data-municipal-metrics]");
    const materials = root.querySelector("[data-municipal-materials]");
    const localities = root.querySelector("[data-municipal-localities]");
    const audit = root.querySelector("[data-municipal-audit]");
    const refresh = root.querySelector("[data-municipal-refresh]");
    const searchForm = root.querySelector("[data-municipal-search-form]");
    const buildingsBody = root.querySelector("[data-municipal-building-list]");
    const buildingsStatus = root.querySelector("[data-municipal-buildings-status]");
    const pageStatus = root.querySelector("[data-municipal-page-status]");
    const pageButtons = [...root.querySelectorAll("[data-municipal-page]")];
    const casePanel = root.querySelector("[data-municipal-case-panel]");
    const caseId = root.querySelector("[data-case-building-id]");
    const caseSummary = root.querySelector("[data-case-summary]");
    const caseForm = root.querySelector("[data-case-form]");
    const caseStatus = root.querySelector("[data-case-status]");
    const caseHistory = root.querySelector("[data-case-history]");
    const assignForm = root.querySelector("[data-assign-form]");
    const officerSelect = root.querySelector("[data-case-officers]");
    const remarkForm = root.querySelector("[data-remark-form]");
    const registryForm = root.querySelector("[data-registry-form]");
    const registryStatus = root.querySelector("[data-registry-status]");
    const registryPurpose = root.querySelector("[data-registry-purpose]");
    const reportLink = root.querySelector("[data-case-report-link]");
    const profileLink = root.querySelector("[data-case-profile-link]");
    const rebateForm = root.querySelector("[data-rebate-form]");
    const changeForm = root.querySelector("[data-change-form]");
    const telemetryForm = root.querySelector("[data-telemetry-form]");
    const advancedOutput = root.querySelector("[data-advanced-output]");
    const advancedStatus = root.querySelector("[data-advanced-status]");
    const exports = [...root.querySelectorAll("[data-municipal-export]")];
    const exportPaths = { csv: "csv", shapefile: "shapefile", geotiff: "geotiff", "arcgis-toolbox": "arcgis-toolbox" };
    const pageSize = 20;
    let offset = 0;
    let totalBuildings = 0;
    let selectedBuilding = null;
    let officers = [];

    function currentJurisdiction() {
      return select && select.value ? select.value : "";
    }

    function updateExportLinks() {
      const jurisdiction = currentJurisdiction();
      exports.forEach((link) => {
        const suffix = exportPaths[link.dataset.municipalExport];
        if (!suffix) return;
        const needsJurisdiction = suffix !== "arcgis-toolbox";
        link.href = `/api/v1/municipal/export/${suffix}${needsJurisdiction && jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : ""}`;
      });
    }

    function showAdvanced(label, data) {
      if (!advancedOutput) return;
      advancedOutput.style.display = "block";
      advancedOutput.textContent = `${label}\n${JSON.stringify(data, null, 2)}`;
      if (advancedStatus) {
        advancedStatus.dataset.tone = /fail|error/i.test(label) ? "error" : "success";
        advancedStatus.textContent = `${label} ready.`;
      }
    }

    function setFormValue(form, name, value) {
      const field = form && form.elements && form.elements[name];
      if (field && value !== undefined && value !== null) field.value = String(value);
    }

    async function loadOverview() {
      const jurisdiction = currentJurisdiction();
      const suffix = jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : "";
      if (status) status.textContent = "Loading live jurisdiction data…";
      try {
        const data = await api(`/api/v1/municipal/overview${suffix}`);
        if (select) {
          const options = data.available_jurisdictions || [];
          select.replaceChildren(...options.map((entry) => {
            const option = node("option", "", entry.label || entry.code);
            option.value = entry.code;
            return option;
          }));
          if (jurisdiction) select.value = jurisdiction;
          else if (data.jurisdiction) select.value = data.jurisdiction;
        }
        updateExportLinks();

        if (metrics) {
          metrics.replaceChildren(
            metricCard(data.total_mapped_buildings || 0, "Buildings in jurisdiction"),
            metricCard(data.buildings_with_satellite_analysis || 0, "Satellite-calibrated assessments"),
            metricCard(data.high_wetbulb_risk_buildings || 0, "Buildings above 32 °C indoor wet-bulb"),
            metricCard(data.canyon_gated_buildings || 0, "Canyons excluded from diffuse coatings"),
            metricCard(`${data.mean_data_completeness_pct || 0}%`, "Mean data completeness"),
            metricCard(`${data.mean_indoor_temp_relief_c || 0} °C`, "Mean indoor dry-bulb relief"),
          );
        }

        if (materials) {
          materials.replaceChildren();
          const distribution = data.material_distribution || {};
          const max = Math.max(1, ...Object.values(distribution).map(Number));
          Object.entries(distribution).forEach(([name, count]) => {
            const row = node("div", "distribution-row");
            row.appendChild(node("span", "", name));
            const track = node("span", "distribution-track");
            const fill = node("span", "distribution-fill");
            fill.style.width = `${(Number(count) / max) * 100}%`;
            track.appendChild(fill);
            row.appendChild(track);
            row.appendChild(node("span", "", count));
            materials.appendChild(row);
          });
          if (!Object.keys(distribution).length) materials.appendChild(node("p", "muted-small", "No substrate distribution available for this jurisdiction."));
        }

        if (localities) {
          localities.replaceChildren();
          const rows = data.locality_distribution || [];
          if (!rows.length) {
            const row = node("tr", "");
            const cell = node("td", "muted-small", "No locality data available.");
            cell.colSpan = 4;
            row.appendChild(cell);
            localities.appendChild(row);
          } else {
            rows.forEach((entry) => {
              const tr = node("tr", "");
              tr.append(
                node("td", "", entry.locality || "Unassigned"),
                node("td", "", entry.buildings || 0),
                node("td", "", entry.calibrated_count || 0),
                node("td", "", `${entry.mean_twb_c || 0} °C`),
              );
              localities.appendChild(tr);
            });
          }
        }

        if (status) {
          delete status.dataset.tone;
          status.textContent = `Live overview loaded for ${data.jurisdiction_label || data.jurisdiction || "your jurisdiction"}.`;
        }
      } catch (error) {
        if (status) {
          status.dataset.tone = "error";
          status.textContent = error.message || "Could not load the jurisdiction overview.";
        }
      }
    }

    async function loadAudit() {
      if (!audit) return;
      try {
        const data = await api("/api/v1/municipal/audit-logs?limit=12");
        audit.replaceChildren();
        const logs = data.logs || [];
        if (!logs.length) {
          audit.appendChild(node("p", "muted-small", "No audit events recorded yet."));
          return;
        }
        logs.forEach((entry) => {
          const row = node("div", "distribution-row");
          row.appendChild(node("span", "", entry.action || "audit_event"));
          row.appendChild(node("span", "muted-small", `${entry.resource_type || "resource"} · ${formatTime(entry.created_at)}`));
          row.appendChild(node("span", "muted-small", entry.actor_email || entry.actor_user_id || "system"));
          audit.appendChild(row);
        });
      } catch (error) {
        audit.replaceChildren(node("p", "muted-small", "Audit trail is available to municipal administrators only."));
      }
    }

    function buildingQuery() {
      const params = new URLSearchParams();
      const jurisdiction = currentJurisdiction();
      if (jurisdiction) params.set("jurisdiction", jurisdiction);
      if (searchForm) {
        const values = payloadFrom(searchForm);
        Object.entries(values).forEach(([key, value]) => {
          if (value && key !== "min_twb") params.set(key, value);
        });
        if (values.min_twb) params.set("min_twb", String(Number(values.min_twb)));
      }
      params.set("limit", String(pageSize));
      params.set("offset", String(offset));
      return params.toString();
    }

    async function loadBuildings(options = {}) {
      if (!buildingsBody) return;
      if (buildingsStatus) buildingsStatus.textContent = "Loading assessment queue…";
      try {
        const data = await api(`/api/v1/municipal/buildings?${buildingQuery()}`);
        totalBuildings = Number(data.total || 0);
        const items = data.items || [];
        buildingsBody.replaceChildren();
        if (!items.length) {
          const row = node("tr", "");
          const cell = node("td", "muted-small", "No parcels match these filters.");
          cell.colSpan = 5;
          row.appendChild(cell);
          buildingsBody.appendChild(row);
        }
        items.forEach((item) => {
          const tr = node("tr", "");
          const nameCell = node("td", "");
          const button = node("button", "button button-light", item.name || item.building_id);
          button.type = "button";
          button.dataset.buildingId = item.building_id;
          button.addEventListener("click", () => selectBuilding(item));
          nameCell.appendChild(button);
          if (item.canyon_gated) nameCell.appendChild(node("span", "muted-small", " · canyon"));
          tr.append(
            nameCell,
            node("td", "", item.locality || "—"),
            node("td", "", item.material || "—"),
            node("td", "", `${item.t_wb_base_c ?? "—"} °C`),
            node("td", "", item.verification_status || "unreviewed"),
          );
          buildingsBody.appendChild(tr);
        });
        const first = items.length ? offset + 1 : 0;
        const last = offset + items.length;
        if (pageStatus) pageStatus.textContent = `${first}–${last} of ${totalBuildings}`;
        pageButtons.forEach((button) => {
          const isNext = button.dataset.municipalPage === "next";
          button.disabled = isNext ? last >= totalBuildings : offset <= 0;
        });
        if (buildingsStatus) {
          delete buildingsStatus.dataset.tone;
          buildingsStatus.textContent = `${totalBuildings} parcel(s) in scope. Showing ${first}–${last}.`;
        }
        if (options.focusFirst) {
          const firstButton = buildingsBody.querySelector("button");
          if (firstButton) firstButton.focus();
        }
      } catch (error) {
        if (buildingsStatus) {
          buildingsStatus.dataset.tone = "error";
          buildingsStatus.textContent = error.message || "Could not load the assessment queue.";
        }
      }
    }

    async function loadOfficers() {
      if (!officerSelect) return;
      try {
        const data = await api("/api/v1/municipal/officers");
        officers = data.officers || [];
        officerSelect.replaceChildren(node("option", "", "No assignment"));
        officerSelect.firstChild.value = "";
        officers.forEach((officer) => {
          const option = node("option", "", `${officer.full_name || officer.email} · ${officer.role}`);
          option.value = officer.user_id;
          officerSelect.appendChild(option);
        });
      } catch (_) {
        officerSelect.replaceChildren(node("option", "", "Officer directory unavailable"));
        officerSelect.firstChild.value = "";
      }
    }

    async function selectBuilding(building) {
      selectedBuilding = building;
      if (casePanel) casePanel.hidden = false;
      if (caseId) {
        caseId.setAttribute("tabindex", "-1");
        caseId.textContent = building.building_id;
        caseId.focus({ preventScroll: true });
      }
      if (caseStatus) caseStatus.textContent = `Selected ${building.building_id}. Case form is ready.`;
      if (caseSummary) {
        caseSummary.textContent = [
          building.locality || "Unassigned locality",
          building.material || "material pending",
          `${building.area_m2 ?? 0} m²`,
          `surface albedo ${building.albedo_surface ?? "—"}`,
          `verification ${building.verification_status || "unreviewed"}`,
        ].join(" · ");
      }
      if (reportLink) reportLink.href = `/api/v1/municipal/buildings/${encodeURIComponent(building.building_id)}/report`;
      if (profileLink) profileLink.href = `/buildings/${encodeURIComponent(building.building_id)}`;
      setFormValue(caseForm, "verification_status", building.verification_status || "unreviewed");
      setFormValue(caseForm, "inspection_status", building.inspection_status || "not_scheduled");
      setFormValue(rebateForm, "claimed_area_m2", building.area_m2 || 1);
      setFormValue(rebateForm, "verified_albedo", building.albedo_surface || 0.2);
      setFormValue(changeForm, "basemap_albedo", building.albedo_surface || 0.2);
      await loadCaseHistory();
    }

    async function loadCaseHistory() {
      if (!caseHistory || !selectedBuilding) return;
      try {
        const data = await api(`/api/v1/municipal/buildings/${encodeURIComponent(selectedBuilding.building_id)}/history`);
        const currentCase = data.case || {};
        caseHistory.replaceChildren();
        const summary = node("div", "distribution-row");
        summary.append(
          node("span", "", `${currentCase.verification_status || "unreviewed"} · ${currentCase.inspection_status || "not_scheduled"}`),
          node("span", "muted-small", currentCase.priority_tier || "no priority"),
          node("span", "muted-small", currentCase.latest_remark || ""),
        );
        caseHistory.appendChild(summary);
        (currentCase.history || []).slice(0, 12).forEach((entry) => {
          const row = node("div", "distribution-row");
          row.append(
            node("span", "", entry.action || "case_updated"),
            node("span", "muted-small", formatTime(entry.created_at)),
            node("span", "muted-small", entry.remark || entry.actor_email || ""),
          );
          caseHistory.appendChild(row);
        });
        const analyses = data.analyses || [];
        caseHistory.appendChild(node("p", "muted-small", `${analyses.length} calibration record(s) on file.`));
      } catch (error) {
        caseHistory.replaceChildren(node("p", "muted-small", error.message || "Case history unavailable."));
      }
    }

    function selectedId() {
      if (!selectedBuilding) throw new Error("Select a parcel from the assessment queue first.");
      return encodeURIComponent(selectedBuilding.building_id);
    }

    function withBuildingId(payload) {
      return { building_id: selectedBuilding.building_id, ...payload };
    }

    async function submitCaseForm(form, path, label) {
      if (!form) return;
      const payload = payloadFrom(form);
      Object.keys(payload).forEach((key) => {
        if (payload[key] === "") delete payload[key];
      });
      if (form === caseForm && payload.data_quality_flags) {
        payload.data_quality_flags = String(payload.data_quality_flags).split(",").map((flag) => flag.trim()).filter(Boolean);
      }
      const result = await api(path, { method: "POST", body: JSON.stringify(withBuildingId(payload)) });
      setMessage(form, `${label} saved.`, "success");
      if (caseStatus) caseStatus.textContent = `${label} saved.`;
      await loadCaseHistory();
      await loadBuildings();
      return result;
    }

    if (searchForm) {
      searchForm.addEventListener("submit", (event) => {
        event.preventDefault();
        offset = 0;
        loadBuildings();
      });
    }
    pageButtons.forEach((button) => {
      button.addEventListener("click", () => {
        const next = offset + (button.dataset.municipalPage === "next" ? pageSize : -pageSize);
        offset = Math.max(0, Math.min(next, Math.max(0, totalBuildings - 1)));
        loadBuildings({ focusFirst: true });
      });
    });
    if (caseForm) {
      caseForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await submitCaseForm(caseForm, `/api/v1/municipal/buildings/${selectedId()}/verify`, "Verification");
        } catch (error) { setMessage(caseForm, error.message, "error"); }
      });
    }
    if (assignForm) {
      assignForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await submitCaseForm(assignForm, `/api/v1/municipal/buildings/${selectedId()}/assign`, "Assignment");
        } catch (error) { setMessage(assignForm, error.message, "error"); }
      });
    }
    if (remarkForm) {
      remarkForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await submitCaseForm(remarkForm, `/api/v1/municipal/buildings/${selectedId()}/remarks`, "Remark");
          remarkForm.reset();
        } catch (error) { setMessage(remarkForm, error.message, "error"); }
      });
    }
    if (registryForm) {
      const registryRead = root.querySelector("[data-registry-load]");
      const purposeQuery = () => `access_purpose=${encodeURIComponent(registryPurpose && registryPurpose.value ? registryPurpose.value : "")}`;
      if (registryRead) {
        registryRead.addEventListener("click", async () => {
          if (!selectedBuilding) { setMessage(registryForm, "Select a parcel first.", "error"); return; }
          try {
            const data = await api(`/api/v1/municipal/property-registry/${selectedId()}?${purposeQuery()}`);
            ["municipal_holding_no", "verified_owner_name", "lawful_contact_ref", "verified_postal_address", "source_registry", "consent_or_legal_basis"].forEach((key) => {
              setFormValue(registryForm, key, data[key] || "");
            });
            setMessage(registryForm, data.record_available ? "Registry record loaded." : "No registry record on file.", "success");
          } catch (error) { setMessage(registryForm, error.message, "error"); }
        });
      }
      registryForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!selectedBuilding) { setMessage(registryForm, "Select a parcel first.", "error"); return; }
        const payload = payloadFrom(registryForm);
        delete payload.access_purpose;
        try {
          const data = await api(`/api/v1/municipal/property-registry/${selectedId()}?${purposeQuery()}`, {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          setMessage(registryForm, "Registry record saved with an audited purpose.", "success");
          showAdvanced("Property registry", data);
        } catch (error) { setMessage(registryForm, error.message, "error"); }
      });
    }
    if (rebateForm) {
      rebateForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          const payload = withBuildingId(payloadFrom(rebateForm));
          ["claimed_area_m2", "verified_albedo", "baseline_albedo"].forEach((key) => { payload[key] = Number(payload[key]); });
          const data = await api("/api/v1/municipal/rebates/verification-dossier", { method: "POST", body: JSON.stringify(payload) });
          showAdvanced("Rebate verification dossier", data);
        } catch (error) { showAdvanced("Rebate verification dossier failed", { detail: error.message }); }
      });
    }
    if (changeForm) {
      changeForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          const payload = withBuildingId(payloadFrom(changeForm));
          payload.basemap_albedo = Number(payload.basemap_albedo);
          Object.keys(payload).forEach((key) => { if (payload[key] === "") delete payload[key]; });
          const data = await api("/api/v1/municipal/change-detection", { method: "POST", body: JSON.stringify(payload) });
          showAdvanced("Rooftop change detection", data);
        } catch (error) { showAdvanced("Change detection failed", { detail: error.message }); }
      });
    }
    if (telemetryForm) {
      telemetryForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          const payload = payloadFrom(telemetryForm);
          const records = JSON.parse(payload.records || "[]");
          const data = await api("/api/v1/municipal/calibration/iot-fleet", { method: "POST", body: JSON.stringify(records) });
          showAdvanced("IoT fleet calibration", data);
        } catch (error) { showAdvanced("IoT fleet calibration failed", { detail: error.message }); }
      });
    }

    if (select) select.addEventListener("change", () => {
      offset = 0;
      loadOverview();
      loadBuildings();
    });
    if (refresh) refresh.addEventListener("click", () => {
      loadOverview();
      loadAudit();
      loadBuildings();
      loadOfficers();
    });
    await loadOverview();
    await loadBuildings();
    await loadOfficers();
    await loadAudit();
  }

  function initBuildingEngine() {
    const root = doc.querySelector("[data-building-engine]");
    if (!root) return;
    const scriptNode = doc.querySelector("#building-evidence-data");
    const metrics = root.querySelector("[data-building-engine-metrics]");
    const status = root.querySelector("[data-building-engine-status]");
    const output = root.querySelector("[data-building-engine-output]");
    let building = {};
    try {
      building = JSON.parse((scriptNode && scriptNode.textContent) || "{}");
    } catch (_) {
      building = {};
    }

    const bounded = (value, fallback, min, max) => {
      const parsed = Number(value);
      if (!Number.isFinite(parsed)) return fallback;
      return Math.max(min, Math.min(max, parsed));
    };
    const exactGeometry = building.geometry && building.geometry.type === "Polygon"
      ? building.geometry
      : building.geometry && building.geometry.type === "MultiPolygon" && building.geometry.coordinates && building.geometry.coordinates[0]
        ? { type: "Polygon", coordinates: building.geometry.coordinates[0] }
        : null;

    // Public profiles intentionally omit exact parcel geometry. Offer an
    // area-matched proxy footprint so the live endpoints still demonstrate the
    // same physics, and label that approximation clearly in the UI.
    const areaM2 = Number(building.area_m2);
    const lat = Number(building.centroid_lat);
    const lon = Number(building.centroid_lon);
    let proxyGeometry = null;
    if (!exactGeometry && Number.isFinite(areaM2) && areaM2 > 0 && Number.isFinite(lat) && Number.isFinite(lon)) {
      const halfSideM = Math.sqrt(areaM2) / 2;
      const halfLat = halfSideM / 111320;
      const halfLon = halfSideM / (111320 * Math.max(0.05, Math.cos(lat * Math.PI / 180)));
      proxyGeometry = {
        type: "Polygon",
        coordinates: [[
          [lon - halfLon, lat - halfLat],
          [lon + halfLon, lat - halfLat],
          [lon + halfLon, lat + halfLat],
          [lon - halfLon, lat + halfLat],
          [lon - halfLon, lat - halfLat],
        ]],
      };
    }
    const geometry = exactGeometry || proxyGeometry;
    const engineButtons = [...root.querySelectorAll("[data-building-simulate], [data-building-roi]")];
    const note = root.querySelector("[data-building-engine-note]");

    if (!geometry) {
      engineButtons.forEach((button) => {
        button.disabled = true;
        button.setAttribute("aria-disabled", "true");
        button.title = "Exact footprint geometry is not available for this public parcel.";
      });
      if (status) {
        status.dataset.tone = "error";
        status.textContent = "Live engine verification needs a footprint. Open the Explorer to inspect a mapped rooftop.";
      }
    } else if (!exactGeometry && note) {
      note.textContent = "Live engine verification uses an area-matched proxy footprint derived from public metadata; exact parcel geometry is private.";
    }

    const payload = {
      building_id: building.building_id || "BLD_001",
      geometry,
      height_m: bounded(building.height_m, 6, 1, 300),
      street_width_m: bounded(building.street_width_m, 14, 1, 100),
      observed_albedo: bounded(building.albedo_observed ?? building.albedo_surface, 0.18, 0.01, 1),
      t_amb: 41.5,
      rh_amb: 55,
      i_solar: 920,
      ach: 3,
    };

    async function run(path, label, button) {
      if (!geometry || (button && button.disabled)) return;
      engineButtons.forEach((item) => {
        item.disabled = true;
        item.setAttribute("aria-busy", "true");
      });
      if (status) {
        delete status.dataset.tone;
        status.textContent = `${label} running…`;
      }
      try {
        const data = await api(path, { method: "POST", body: JSON.stringify(payload) });
        if (output) {
          output.style.display = "block";
          output.replaceChildren();
          const summaryGrid = doc.createElement("dl");
          summaryGrid.className = "engine-breakdown";
          const addKv = (k, v) => {
            const wrap = doc.createElement("div");
            wrap.className = "engine-kv";
            const dt = doc.createElement("dt");
            dt.textContent = k;
            const dd = doc.createElement("dd");
            dd.textContent = v;
            wrap.append(dt, dd);
            summaryGrid.appendChild(wrap);
          };
          if (path.endsWith("/roi/building")) {
            addKv("Recommended Coat", data.recommended_intervention || "Cool Roof Membrane");
            addKv("Payback Period", data.financials?.payback_years != null ? `${data.financials.payback_years} yrs` : "—");
            addKv("Annual Carbon Offset", data.impact?.annual_co2_offset_kg != null ? `${data.impact.annual_co2_offset_kg} kg CO₂` : "—");
            addKv("Sky View Factor", data.sky_view_factor != null ? Number(data.sky_view_factor).toFixed(2) : "—");
          } else {
            addKv("Recommended Action", data.recommended_intervention || "—");
            addKv("Baseline Indoor", data.baseline_indoor_temp_c != null ? `${data.baseline_indoor_temp_c} °C` : "—");
            addKv("Cooled Indoor", data.post_retrofit_indoor_temp_c != null ? `${data.post_retrofit_indoor_temp_c} °C` : "—");
            addKv("Policy Gate", data.canyon_gate_passed ? "Passed (Safe)" : "Gated / Protected");
          }
          output.appendChild(summaryGrid);
          const details = doc.createElement("details");
          details.className = "engine-json-details";
          const sum = doc.createElement("summary");
          sum.textContent = "View raw API response (JSON)";
          const pre = doc.createElement("pre");
          pre.textContent = JSON.stringify(data, null, 2);
          details.append(sum, pre);
          output.appendChild(details);
        }
        if (metrics) {
          if (path.endsWith("/roi/building")) {
            metrics.replaceChildren(
              metricCard(`${data.impact?.indoor_temp_drop_c ?? "—"} °C`, "Indoor dry-bulb drop"),
              metricCard(`${data.impact?.indoor_wet_bulb_drop_c ?? "—"} °C`, "Indoor wet-bulb drop"),
              metricCard(data.impact?.estimated_annual_kwh_saved ?? "—", "Estimated kWh saved annually"),
              metricCard(data.canyon_gate_passed ? "Passed" : "Blocked", "Sky-view canyon gate"),
            );
          } else {
            metrics.replaceChildren(
              metricCard(data.material || "—", "CNN substrate class"),
              metricCard(`${data.indoor_dry_bulb_relief_c ?? "—"} °C`, "Dry-bulb relief"),
              metricCard(`${data.indoor_wet_bulb_relief_c ?? "—"} °C`, "Wet-bulb relief"),
              metricCard(`${Math.round(data.effective_cool_area_m2 || 0)} m²`, "Effective cool area"),
            );
          }
        }
        if (status) status.textContent = `${label} completed.`;
      } catch (error) {
        if (status) {
          status.dataset.tone = "error";
          status.textContent = error.message || `${label} failed.`;
        }
        if (output) {
          output.style.display = "block";
          output.textContent = `${label} failed\n${JSON.stringify({ detail: error.message }, null, 2)}`;
        }
      } finally {
        engineButtons.forEach((item) => {
          item.disabled = !geometry;
          item.removeAttribute("aria-busy");
        });
      }
    }

    root.querySelectorAll("[data-building-simulate]").forEach((button) => {
      button.addEventListener("click", (event) => run("/api/v1/simulate/building", "Engine simulation", event.currentTarget));
    });
    root.querySelectorAll("[data-building-roi]").forEach((button) => {
      button.addEventListener("click", (event) => run("/api/v1/roi/building", "Cool-roof ROI", event.currentTarget));
    });
  }

  async function initBenchmark() {
    const panel = doc.querySelector("[data-benchmark-panel]");
    if (!panel) return;
    const status = doc.querySelector("[data-benchmark-status]");
    const endpointNode = doc.querySelector("#cnn-benchmark-endpoint");
    const endpoint = (endpointNode && endpointNode.textContent.trim()) || "/api/v1/science/cnn-benchmark";
    try {
      const data = await api(endpoint);
      const models = data.models || {};
      const cards = [];
      Object.entries(models).forEach(([key, model]) => {
        const best = model.best_validation || {};
        const label = model.backbone || key;
        if (best.accuracy !== undefined) cards.push(metricCard(`${(Number(best.accuracy) * 100).toFixed(1)}%`, `${label} validation accuracy`));
        if (best.macro_f1 !== undefined) cards.push(metricCard(`${(Number(best.macro_f1) * 100).toFixed(1)}%`, `${label} macro F1`));
      });
      const dataset = data.dataset || {};
      if (dataset.total_patches) cards.push(metricCard(dataset.total_patches, "Labelled rooftop patches"));
      if (dataset.val_patches) cards.push(metricCard(dataset.val_patches, "Held-out validation patches"));
      panel.replaceChildren(...cards);
      if (!cards.length) panel.replaceChildren(node("p", "muted-small", "Benchmark metrics are available in the linked JSON report."));
      if (status) status.textContent = "Live model metrics loaded from the benchmark report.";
    } catch (error) {
      panel.replaceChildren(node("p", "muted-small", "Benchmark metrics could not be loaded."));
      if (status) {
        status.dataset.tone = "error";
        status.textContent = error.message || "Benchmark report unavailable.";
      }
    }
  }

  doc.addEventListener("DOMContentLoaded", () => {
    toastRegion();
    initAccountMenu();
    doc.querySelectorAll("[data-signout]").forEach(bindSignout);
    initSigninPortalAssist();
    initPasswordAffordances();
    initPasswordStrength();
    initForms();
    initLab();
    initReports();
    initSectionNav();
    initAdminGovernance();
    initSaved();
    initHomeownerHistory();
    initMunicipalWorkspace();
    initBuildingEngine();
    initBenchmark();
  });
})();
