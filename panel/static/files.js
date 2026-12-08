"use strict";
// The Files tab: filter and sort the folder, tick things to delete or move them, and drop files on the list to upload.

const table = document.querySelector("[data-files-table]");
if (table) {
  const body = table.tBodies[0];
  const rows = [...body.querySelectorAll("tr[data-name]")];
  const nomatch = body.querySelector(".files-nomatch");
  const filter = document.querySelector("[data-files-filter]");
  const picked = document.querySelector("[data-files-picked]");
  const count = document.querySelector("[data-picked-count]");
  const all = document.querySelector("[data-pick-all]");
  const boxes = rows.map((row) => row.querySelector("input[name=pick]"));

  function filterRows() {
    const words = filter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const row of rows) {
      const hit = words.every((w) => row.dataset.name.includes(w));
      row.hidden = !hit;
      shown += hit;
    }
    nomatch.hidden = shown > 0 || !rows.length;
    tick();
  }
  filter.addEventListener("input", filterRows);
  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && !event.target.closest("input, textarea, select")) { event.preventDefault(); filter.focus(); }
  });

  let sortedBy = "name", up = true;
  for (const button of table.querySelectorAll("[data-sort]")) {
    button.addEventListener("click", () => {
      const key = button.dataset.sort;
      up = key === sortedBy ? !up : key === "name";
      sortedBy = key;
      rows.sort((a, b) => {
        if (a.dataset.dir !== b.dataset.dir) return b.dataset.dir - a.dataset.dir;
        const x = key === "name" ? a.dataset.name.localeCompare(b.dataset.name) : a.dataset[key] - b.dataset[key];
        return up ? x : -x;
      });
      for (const row of rows) body.insertBefore(row, nomatch);
      for (const other of table.querySelectorAll("[data-sort]")) other.removeAttribute("aria-sort");
      button.setAttribute("aria-sort", up ? "ascending" : "descending");
    });
  }

  function tick() {
    const ticked = boxes.filter((box, i) => box.checked && !rows[i].hidden);
    for (const [i, box] of boxes.entries()) if (rows[i].hidden) box.checked = false;
    picked.hidden = !ticked.length;
    count.textContent = `${ticked.length} ticked`;
    const visible = boxes.filter((box, i) => !rows[i].hidden);
    all.checked = visible.length > 0 && ticked.length === visible.length;
    all.indeterminate = ticked.length > 0 && ticked.length < visible.length;
    for (const [i, box] of boxes.entries()) rows[i].classList.toggle("ticked", box.checked);
  }
  all.addEventListener("change", () => {
    for (const [i, box] of boxes.entries()) if (!rows[i].hidden) box.checked = all.checked;
    tick();
  });
  for (const box of boxes) box.addEventListener("change", tick);
  document.querySelector("[data-picked-clear]").addEventListener("click", () => {
    for (const box of boxes) box.checked = false;
    tick();
  });
  // Clicking a row's empty space ticks it, like a file manager.
  body.addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-name]");
    if (!row || event.target.closest("a, button, input, details, summary, label")) return;
    const box = row.querySelector("input[name=pick]");
    box.checked = !box.checked;
    tick();
  });
  // One row menu open at a time.
  document.addEventListener("toggle", (event) => {
    if (!event.target.matches?.(".row-menu") || !event.target.open) return;
    for (const menu of document.querySelectorAll(".row-menu[open]")) if (menu !== event.target) menu.open = false;
  }, true);

  const form = document.querySelector("[data-files-upload]");
  const chooser = form.querySelector("input[type=file]");
  const drop = document.querySelector("[data-files-drop]");
  const hint = document.querySelector("[data-drop-hint]");

  function upload(list) {
    if (!list.length) return;
    const data = new FormData();
    let size = 0;
    for (const file of list) { data.append("file", file, file.name); size += file.size; }
    const names = list.length === 1 ? list[0].name : `${list.length} files`;
    const request = new XMLHttpRequest();
    request.open("POST", form.action);
    hint.classList.add("busy");
    hint.textContent = `Uploading ${names}…`;
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable) hint.textContent = `Uploading ${names}… ${Math.round(100 * event.loaded / event.total)} %`;
    });
    request.addEventListener("load", () => location.reload());
    request.addEventListener("error", () => { hint.classList.remove("busy"); hint.textContent = `The upload of ${names} failed. Try again.`; });
    request.send(data);
  }
  chooser.addEventListener("change", () => upload([...chooser.files]));
  let depth = 0;
  drop.addEventListener("dragenter", (event) => {
    if (![...event.dataTransfer.types].includes("Files")) return;
    depth += 1;
    drop.classList.add("over");
  });
  drop.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) drop.classList.remove("over"); });
  drop.addEventListener("dragover", (event) => { if ([...event.dataTransfer.types].includes("Files")) event.preventDefault(); });
  drop.addEventListener("drop", (event) => {
    event.preventDefault();
    depth = 0;
    drop.classList.remove("over");
    upload([...event.dataTransfer.files]);
  });
}
