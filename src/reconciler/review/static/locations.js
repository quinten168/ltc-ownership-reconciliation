// Sort, filter and group the locations table in the browser. The server sends every row once.
const grid = document.getElementById("grid");
const body = grid.tBodies[0];
const rows = [...body.rows].map((tr) => ({ tr, d: tr.dataset, text: tr.innerText.toLowerCase() }));
const COLUMNS = grid.tHead.rows[0].cells.length;
const ORDER = { category: [...document.querySelectorAll("#f-category option")].map((o) => o.value).filter(Boolean),
                confidence: ["high", "medium", "low", ""], status: ["pending", "failed", "approved", "rejected", "none"] };
const el = (id) => document.getElementById(id);
const state = { sort: null, dir: 1, closed: new Set() };

function rank(key, value) {
  const list = ORDER[key];
  return list ? list.indexOf(value) : value.toLowerCase();
}
function compare(key) {
  return (a, b) => {
    const x = rank(key, a.d[key] || ""), y = rank(key, b.d[key] || "");
    return (x < y ? -1 : x > y ? 1 : 0) * state.dir;
  };
}

function render() {
  const q = el("q").value.trim().toLowerCase();
  const filters = ["category", "state", "status", "confidence"].map((k) => [k, el("f-" + k).value]);
  let shown = rows.filter((r) => (!q || r.text.includes(q)) && filters.every(([k, v]) => !v || r.d[k] === v));
  if (state.sort) shown.sort(compare(state.sort));
  const by = el("group").value;
  const out = [];
  if (!by) shown.forEach((r) => out.push(r.tr));
  else {
    const groups = new Map();
    shown.forEach((r) => { const key = r.d[by] || ""; (groups.get(key) || groups.set(key, []).get(key)).push(r); });
    const keys = [...groups.keys()].sort((a, b) => {
      const list = ORDER[by];
      return list ? list.indexOf(a) - list.indexOf(b) : (a || "~").localeCompare(b || "~");
    });
    for (const key of keys) {
      const head = document.createElement("tr");
      head.className = "grp";
      const closed = state.closed.has(by + key);
      head.innerHTML = `<td colspan="${COLUMNS}"><button type="button">${closed ? "&#9656;" : "&#9662;"} </button></td>`;
      const label = key || (by === "parent" ? "No parent" : "(blank)");
      head.querySelector("button").append(label + " ");
      const count = document.createElement("span");
      count.className = "chip";
      count.textContent = groups.get(key).length;
      head.querySelector("button").append(count);
      head.querySelector("button").onclick = () => { closed ? state.closed.delete(by + key) : state.closed.add(by + key); render(); };
      out.push(head);
      if (!closed) groups.get(key).forEach((r) => out.push(r.tr));
    }
  }
  body.replaceChildren(...out);
  el("count").textContent = `${shown.length} of ${rows.length} shown`;
  grid.querySelectorAll("th button").forEach((b) => {
    const on = b.dataset.sort === state.sort;
    b.querySelector("i").textContent = on ? (state.dir > 0 ? "\u25B2" : "\u25BC") : "";
    b.closest("th").setAttribute("aria-sort", on ? (state.dir > 0 ? "ascending" : "descending") : "none");
  });
}

grid.querySelectorAll("th button").forEach((b) => b.addEventListener("click", () => {
  state.dir = state.sort === b.dataset.sort ? -state.dir : 1;
  state.sort = b.dataset.sort;
  render();
}));
["q", "group", "f-category", "f-state", "f-status", "f-confidence"].forEach((id) => el(id).addEventListener("input", render));
document.querySelectorAll(".stat").forEach((s) => s.addEventListener("click", () => {
  el("f-category").value = el("f-category").value === s.dataset.category ? "" : s.dataset.category;
  render();
}));
el("clear").addEventListener("click", () => {
  el("q").value = ""; ["f-category", "f-state", "f-status", "f-confidence"].forEach((id) => (el(id).value = ""));
  state.sort = null; render();
});
render();
