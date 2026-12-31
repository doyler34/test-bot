document.addEventListener("submit", (event) => {
  const message = (event.submitter && event.submitter.dataset.confirm) || event.target.dataset.confirm;
  if (message && !confirm(message)) {
    event.preventDefault();
    if (event.target.querySelector("[data-autosubmit]")) event.target.reset();
  }
});

document.addEventListener("change", (event) => {
  if (event.target.matches("[data-check-all]")) {
    for (const box of document.querySelectorAll(`input[type=checkbox][name="${event.target.dataset.checkAll}"]`)) box.checked = event.target.checked;
  }
  if (event.target.matches("[data-autosubmit]")) {
    if (location.hash) event.target.form.action = location.pathname + location.hash;
    event.target.form.requestSubmit();
  }
});

async function refresh(box) {
  const pane = box.closest("[data-joiners]") ? null : box.closest("[data-filter]");
  const url = pane ? `${box.dataset.refresh}?show=${encodeURIComponent(pane.dataset.filter)}` : box.dataset.refresh;
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (response.status === 401) return location.reload();
    if (response.ok) {
      box.innerHTML = await response.text();
      box.dispatchEvent(new Event("refreshed"));
      for (const input of document.querySelectorAll("[data-filter-rows]")) filterRows(input);
    }
  } catch (err) {}
}

// A part that's out of sight (a closed tab, a hidden side panel) isn't asked for;
// it's brought up to date as soon as it can be seen again.
const shown = (box) => box.getClientRects().length > 0;
const missed = new Set();

for (const box of document.querySelectorAll("[data-refresh]")) {
  const every = Number(box.dataset.every) || 10000;
  setInterval(() => {
    if (document.hidden || box.contains(document.activeElement) || box.querySelector(".kick-pick[open]")) return;
    if (!shown(box)) return missed.add(box);
    refresh(box);
  }, every);
}

// The joins tool lists nobody until Run is pressed, and only asks again when Run is pressed again, so it
// has no refresh address until then. Its time, PC-only and Steam choices are remembered for next time.
// Run also has the server check more Steam accounts than it would otherwise.
for (const card of document.querySelectorAll("[data-joiners]")) {
  const body = card.querySelector(".joiner-results");
  const form = card.querySelector("form");
  const saved = () => {
    try { return JSON.parse(localStorage.getItem("joiners") || "{}"); } catch (err) { return {}; }
  };
  const was = saved();
  if (was.amount) form.elements.amount.value = was.amount;
  if (was.unit) form.elements.unit.value = was.unit;
  if ("pc" in was) form.elements.pc.checked = was.pc;
  form.elements.steam.checked = Boolean(was.steam);
  const query = () => {
    const amount = Math.max(1, Number(form.elements.amount.value) || 30);
    const mins = Math.min(amount * Number(form.elements.unit.value), 10080);
    return `mins=${mins}&pc=${form.elements.pc.checked ? 1 : 0}&steam=${form.elements.steam.checked ? 1 : 0}`;
  };
  const remember = () => {
    const { amount, unit, pc, steam } = form.elements;
    try { localStorage.setItem("joiners", JSON.stringify({ amount: amount.value, unit: unit.value, pc: pc.checked, steam: steam.checked })); } catch (err) {}
  };
  const empty = body.innerHTML;
  const close = form.querySelector("[data-close]");
  form.addEventListener("change", remember);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    remember();
    body.dataset.refresh = `${body.dataset.base}?${query()}&run=1`;
    await refresh(body);
    close.hidden = false;
  });
  close.addEventListener("click", () => {
    delete body.dataset.refresh;
    body.innerHTML = empty;
    close.hidden = true;
  });
}

function catchUp() {
  for (const box of missed) {
    if (!shown(box)) continue;
    missed.delete(box);
    refresh(box);
  }
}
document.addEventListener("click", () => setTimeout(catchUp, 0));
window.addEventListener("hashchange", catchUp);
document.addEventListener("visibilitychange", () => { if (!document.hidden) catchUp(); });

function closeFull() {
  for (const open of document.querySelectorAll(".pane.full, .card.full, .ctl-panel.full")) open.classList.remove("full");
  document.body.classList.remove("has-full");
}

for (const pane of document.querySelectorAll("[data-expand]")) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "expand";
  button.title = "Full screen";
  button.setAttribute("aria-label", "Full screen");
  button.textContent = "⤢";
  button.addEventListener("click", () => {
    const opening = !pane.classList.contains("full");
    closeFull();
    if (opening) {
      pane.classList.add("full");
      document.body.classList.add("has-full");
      button.textContent = "✕";
      button.title = "Close";
      button.setAttribute("aria-label", "Close full screen");
    }
  });
  pane.prepend(button);
}

// Phones have no Escape key: the ✕ button, a tap outside the panel, or the
// back button all leave full screen, so the page never stays locked.
document.addEventListener("click", (event) => {
  if (!document.body.classList.contains("has-full")) return;
  if (event.target.closest(".pane.full, .card.full, .ctl-panel.full")) return;
  closeFull();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeFull();
});
window.addEventListener("popstate", closeFull);
function resetExpandButtons() {
  for (const pane of document.querySelectorAll(".expand")) {
    const open = pane.parentElement.classList.contains("full");
    pane.textContent = open ? "✕" : "⤢";
  }
}
document.addEventListener("click", () => setTimeout(resetExpandButtons, 0));

document.addEventListener("click", (event) => {
  const chip = event.target.closest("[data-show]");
  if (!chip) return;
  const pane = chip.closest("[data-filter]");
  pane.dataset.filter = chip.dataset.show;
  const box = pane.querySelector("[data-refresh]");
  if (box) refresh(box);
});

function showTab(name) {
  const panels = document.querySelectorAll("[data-tab-panel]");
  if (!panels.length) return;
  const link = document.querySelector(`[data-tab="${CSS.escape(name)}"]`);
  if (![...panels].some((panel) => panel.dataset.tabPanel === name) || (link && !link.closest(".hdr-menu") && !link.offsetParent)) name = panels[0].dataset.tabPanel;
  for (const panel of panels) panel.hidden = panel.dataset.tabPanel !== name;
  for (const tab of document.querySelectorAll("[data-tab]")) tab.classList.toggle("on", tab.dataset.tab === name);
  const label = document.querySelector("[data-menu-label]");
  if (label && link) label.textContent = document.querySelector(`[data-tab="${CSS.escape(name)}"]`).textContent;
}

// Phone: a page's tabs and a server's power buttons each open from one button in its header.
function closeMenus() {
  for (const button of document.querySelectorAll("[data-menu-for]")) {
    button.setAttribute("aria-expanded", "false");
    document.getElementById(button.dataset.menuFor).classList.remove("open");
  }
}
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-menu-for]");
  if (!button) {
    if (!event.target.closest(".hdr-menu") || event.target.closest(".hdr-menu a")) closeMenus();
    return;
  }
  const opening = button.getAttribute("aria-expanded") !== "true";
  closeMenus();
  if (!opening) return;
  button.setAttribute("aria-expanded", "true");
  document.getElementById(button.dataset.menuFor).classList.add("open");
});

showTab(location.hash.slice(1));
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

for (const input of document.querySelectorAll("[data-player-search]")) {
  const box = input.closest(".picker");
  const hidden = box.querySelector("input[name=identity]");
  const chosen = box.querySelector(".chosen");
  const list = box.querySelector(".suggest");
  let timer, active = -1, asked = "";

  const pick = (item) => {
    input.value = item.dataset.name;
    hidden.value = item.dataset.identity;
    chosen.textContent = item.dataset.identity;
    list.hidden = true;
  };
  const highlight = (index) => {
    const items = list.querySelectorAll("li");
    active = Math.max(-1, Math.min(index, items.length - 1));
    items.forEach((li, i) => li.classList.toggle("active", i === active));
  };

  input.addEventListener("input", () => {
    hidden.value = "";
    chosen.textContent = "";
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { list.hidden = true; return; }
    timer = setTimeout(async () => {
      asked = q;
      const response = await fetch("/players/search.json?q=" + encodeURIComponent(q), { credentials: "same-origin" });
      if (!response.ok || asked !== input.value.trim()) return;
      const matches = await response.json();
      list.replaceChildren(...matches.map((m) => {
        const li = document.createElement("li");
        li.dataset.name = m.name;
        li.dataset.identity = m.identity;
        const name = document.createElement("b");
        name.textContent = m.name;
        const detail = document.createElement("span");
        detail.className = "muted";
        detail.textContent = [m.matched && "went by " + m.matched, m.online ? "on " + m.online : m.seen && "seen " + m.seen,
          !m.matched && m.aka.length && "also " + m.aka.join(", "), m.identity.slice(0, 8) + "…"].filter(Boolean).join(" · ");
        li.append(name, " ", detail);
        if (m.close) { const tag = document.createElement("span"); tag.className = "pill"; tag.textContent = "Close match"; li.append(" ", tag); }
        if (m.online) li.classList.add("online");
        if (m.banned) { const tag = document.createElement("span"); tag.className = "pill down"; tag.textContent = "Banned"; li.append(" ", tag); }
        li.addEventListener("mousedown", (event) => { event.preventDefault(); pick(li); });
        return li;
      }));
      if (!matches.length) {
        const li = document.createElement("li");
        li.className = "muted empty";
        li.textContent = "Nobody close to that name has been seen on the servers. Try part of it, or paste their identity ID.";
        list.append(li);
      }
      list.hidden = false;
      // The best match is ready to take with Enter.
      highlight(matches.length ? 0 : -1);
    }, 150);
  });

  input.addEventListener("keydown", (event) => {
    if (list.hidden) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      highlight(active + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      pick(list.querySelectorAll("li")[active]);
    } else if (event.key === "Escape") {
      list.hidden = true;
    }
  });
  input.addEventListener("blur", () => { list.hidden = true; });
}

function filterRows(input) {
  const q = input.value.trim().toLowerCase();
  for (const row of document.querySelectorAll(input.dataset.filterRows + " tbody tr")) {
    row.hidden = Boolean(q) && !row.textContent.toLowerCase().includes(q);
  }
}

for (const input of document.querySelectorAll("[data-filter-rows]")) {
  input.addEventListener("input", () => filterRows(input));
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const box = document.querySelector(button.dataset.copy);
    box.select();
    try { await navigator.clipboard.writeText(box.value); } catch { document.execCommand("copy"); }
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  });
}

for (const select of document.querySelectorAll("[data-jump]")) {
  select.addEventListener("change", () => { location.href = select.value; });
}

for (const select of document.querySelectorAll("[data-reason-pick]")) {
  select.addEventListener("change", () => { if (select.value) select.form.elements.reason.value = select.value; });
}

for (const select of document.querySelectorAll("[data-ban-length]")) {
  const custom = select.form.querySelector("[data-ban-custom]");
  const show = () => {
    custom.hidden = select.value !== "custom";
    custom.querySelector("input").required = select.value === "custom";
  };
  select.addEventListener("change", show);
  show();
}

// Links and buttons that start something slow say so straight away.
for (const el of document.querySelectorAll("[data-loading]")) {
  el.dataset.label = el.textContent;
  const start = () => {
    el.classList.add("busy");
    el.textContent = el.dataset.loading;
  };
  if (el.tagName === "A") el.addEventListener("click", start);
  else if (el.form) el.form.addEventListener("submit", start);
}
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  for (const el of document.querySelectorAll(".busy")) {
    el.classList.remove("busy");
    el.textContent = el.dataset.label;
  }
});

// The bell and name menus close when you click anywhere else.
document.addEventListener("click", (event) => {
  for (const open of document.querySelectorAll(".pop-wrap[open], .dock-more[open]")) {
    if (!open.contains(event.target)) open.removeAttribute("open");
  }
});

for (const toggle of document.querySelectorAll("[data-show-password]")) {
  const input = toggle.parentElement.querySelector("input");
  toggle.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    toggle.textContent = show ? "Hide" : "Show";
    toggle.setAttribute("aria-pressed", String(show));
    toggle.setAttribute("aria-label", show ? "Hide password" : "Show password");
    input.focus();
  });
}

for (const input of document.querySelectorAll("[data-capslock]")) {
  const warn = input.closest("label").querySelector(".caps-warn");
  const check = (event) => { if (event.getModifierState) warn.hidden = !event.getModifierState("CapsLock"); };
  input.addEventListener("keydown", check);
  input.addEventListener("keyup", check);
  input.addEventListener("blur", () => { warn.hidden = true; });
}

document.querySelectorAll("[data-guide-search]").forEach((input) => {
  const none = document.querySelector("[data-guide-none]");
  input.addEventListener("input", () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    document.querySelectorAll("[data-guide-group]").forEach((group) => {
      let left = 0;
      group.querySelectorAll("[data-guide-item]").forEach((item) => {
        const text = item.textContent.toLowerCase();
        const match = words.every((w) => text.includes(w));
        item.hidden = !match;
        if (match) left++;
      });
      group.hidden = !left;
      shown += left;
    });
    if (none) none.hidden = shown > 0;
  });
});

// When something you sent is turned down, the form comes back with what you typed still in it.
const formKey = (form) => [form.getAttribute("action"), ...[...form.elements]
  .filter((el) => el.type === "hidden" && !["csrf", "identity"].includes(el.name)).map((el) => `${el.name}=${el.value}`)].join("|");
const isPost = (form) => form.getAttribute("method") === "post";
const keepable = (el) => el.name && el.name !== "csrf" && !["password", "file", "submit", "button"].includes(el.type)
  && !/password/.test(el.name);
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (event.defaultPrevented || !isPost(form)) return;
  const fields = [...form.elements].filter(keepable).map((el) => [el.name, el.type === "checkbox" || el.type === "radio" ? el.checked : el.value]);
  try {
    sessionStorage.setItem("sent-form", JSON.stringify({ key: formKey(form), at: Date.now(), fields }));
  } catch (err) {}
});
{
  let sent = null;
  try {
    sent = JSON.parse(sessionStorage.getItem("sent-form"));
    sessionStorage.removeItem("sent-form");
  } catch (err) {}
  const form = sent && Date.now() - sent.at < 60000 && document.querySelector(".flash.error")
    && [...document.forms].find((f) => isPost(f) && formKey(f) === sent.key);
  if (form) {
    const fields = [...form.elements].filter(keepable);
    if (fields.length === sent.fields.length && fields.every((el, i) => el.name === sent.fields[i][0])) {
      fields.forEach((el, i) => {
        const value = sent.fields[i][1];
        if (typeof value === "boolean") el.checked = value;
        else el.value = value;
        if (el.matches("[data-ban-length]")) el.dispatchEvent(new Event("change"));
      });
      for (let el = form.closest("details"); el; el = el.parentElement.closest("details")) el.open = true;
    }
  }
}

// Arsenal and vehicle rows: saving one reloads the page, so go back to it, open, with the message in view.
{
  const rows = [...document.querySelectorAll(".inv-row[data-row]")];
  if (rows.length) {
    document.addEventListener("submit", (event) => {
      const row = event.target.closest(".inv-row");
      if (event.defaultPrevented || !row) return;
      try {
        sessionStorage.setItem("inv-row", JSON.stringify({ row: row.dataset.row, open: !event.target.matches(".inv-toggle"), at: Date.now() }));
      } catch (err) {}
    });
    let last = null;
    try {
      last = JSON.parse(sessionStorage.getItem("inv-row"));
      sessionStorage.removeItem("inv-row");
    } catch (err) {}
    if (last && Date.now() - last.at < 60000) {
      const row = rows.find((el) => el.dataset.row === last.row);
      if (row) {
        row.querySelector("details").open = last.open;
        row.scrollIntoView({ block: "center" });
        document.querySelectorAll("main .flash").forEach((el) => el.classList.add("toast"));
      }
    }
  }
}

// Staff alerts and Sus checks on a phone: each rule folds down to its name until it's tapped.
for (const rule of document.querySelectorAll(".rule-grid > .rule")) {
  const head = rule.querySelector(".rule-head");
  const title = head && head.querySelector("h2");
  if (!title) continue;
  const open = (on) => { rule.classList.toggle("open", on); title.setAttribute("aria-expanded", String(on)); };
  rule.classList.add("folds");
  title.tabIndex = 0;
  title.setAttribute("role", "button");
  open(false);
  head.addEventListener("click", (event) => { if (!event.target.closest(".rule-switch")) open(!rule.classList.contains("open")); });
  title.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(!rule.classList.contains("open")); }
  });
  rule.addEventListener("invalid", () => open(true), true);
}

// Discord editors: leaving with something typed and not saved asks first.
{
  const editor = document.getElementById("dc-editor");
  if (editor) {
    let dirty = false;
    const touched = () => { dirty = true; };
    editor.addEventListener("input", touched);
    editor.addEventListener("change", touched);
    editor.addEventListener("click", (event) => { if (event.target.closest(".dc-move button")) touched(); });
    window.addEventListener("submit", (event) => { if (event.target === editor && !event.defaultPrevented) dirty = false; });
    window.addEventListener("beforeunload", (event) => { if (dirty) event.preventDefault(); });
  }
}
