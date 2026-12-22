"use strict";
const $ = (s, el = document) => el.querySelector(s);
const h = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) el.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : document.createTextNode(c));
  return el;
};
const svg = (paths) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.innerHTML = paths; return s; };
const ICON = {
  ig: '<rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.3" cy="6.7" r=".6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
};

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts });
  let data = {};
  try { data = await r.json(); } catch (_) { /* not JSON */ }
  if (r.status === 401 && path !== "/api/login") { showLock(false); throw new Error("Enter your passcode."); }
  if (!r.ok) throw new Error(data.error || "Something went wrong on the PC.");
  return data;
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const fmt = (n) => n === null || n === undefined ? "–" : n >= 1e6 ? (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : n >= 1e4 ? Math.round(n / 1e3) + "K" : n.toLocaleString();
const igUrl = (handle) => "https://instagram.com/" + encodeURIComponent(handle) + "/";

let toastTimer;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), 3200);
}

/* ---------- passcode ---------- */
let pin = "", firstPin = null, setupMode = false;
function showLock(setup) {
  setupMode = setup; pin = ""; firstPin = null;
  $("#home").hidden = true; $("#result").hidden = true; $("#lock").hidden = false;
  $("#lock-title").textContent = setup ? "Make a passcode" : "Enter passcode";
  $("#lock-hint").textContent = setup ? "Pick 6 digits. You'll type them once on each phone or browser." : "";
  $("#lock-error").textContent = "";
  drawDots();
}
function drawDots() { [...$("#dots").children].forEach((d, i) => d.classList.toggle("on", i < pin.length)); }
function lockError(msg) {
  $("#lock-error").textContent = msg; pin = ""; drawDots();
  const d = $("#dots"); d.classList.remove("shake"); void d.offsetWidth; d.classList.add("shake");
}
$("#keypad").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.k === "del") { pin = pin.slice(0, -1); drawDots(); return; }
  if (pin.length >= 6) return;
  pin += b.textContent; drawDots();
  if (pin.length < 6) return;
  if (setupMode && firstPin === null) {
    firstPin = pin; pin = "";
    $("#lock-title").textContent = "Type it again"; $("#lock-error").textContent = "";
    setTimeout(drawDots, 150); return;
  }
  if (setupMode && pin !== firstPin) { firstPin = null; $("#lock-title").textContent = "Make a passcode"; lockError("Those didn't match. Start again."); return; }
  try { await post(setupMode ? "/api/setup" : "/api/login", { pin }); goHome(); }
  catch (err) { lockError(err.message); }
});

/* ---------- home ---------- */
let people = [];
function goHome() {
  $("#lock").hidden = true; $("#result").hidden = true; $("#home").hidden = false;
  window.scrollTo(0, 0);
  loadPeople();
}
$("#back").addEventListener("click", goHome);

async function loadPeople() {
  let d;
  try { d = await api("/api/people"); } catch (err) { toast(err.message); return; }
  people = d.people;
  $("#names").replaceChildren(...people.map((p) => h("option", { value: p.name })));
  $("#people-sub").textContent = people.length ? `The ${plural(people.length, "friend", "friends")} the app knows.` : "Nobody yet. Scan a photo and name a face to add someone.";
  $("#roster").replaceChildren(...people.map((p) => h("li", {},
    h("button", { class: "item", onclick: () => personSheet(p.name) },
      h("img", { src: p.thumb || "/noface.svg", alt: "", loading: "lazy" }),
      h("div", {}, h("strong", { text: p.name }),
        h("span", { text: `${p.instagram ? "@" + p.instagram : "No Instagram"} · ${plural(p.faces, "face", "faces")}` }))))));
  const n = d.groups_waiting;
  $("#tile-count").textContent = n > 99 ? "99+" : String(n);
  $("#tile-name").classList.toggle("quiet", !n);
  $("#tile-name-text").textContent = n ? "Name new faces" : "All faces named";
}
$("#tile-name").addEventListener("click", () => { skipped = []; groupSheet(); });
$("#tile-fix").addEventListener("click", () => {
  if (!people.length) { toast("Nobody is saved yet."); return; }
  openSheet(h("div", {},
    h("h2", { id: "sheet-title", text: "Whose faces?" }),
    h("p", { class: "sub", text: "Pick someone to remove wrong faces, rename, merge or delete them." }),
    h("ul", { class: "list" }, people.map((p) => h("li", {}, h("button", { class: "item", onclick: () => personSheet(p.name) },
      h("img", { src: p.thumb || "/noface.svg", alt: "" }), h("div", {}, h("strong", { text: p.name }), h("span", { text: plural(p.faces, "face", "faces") }))))))));
});

/* ---------- scanning ---------- */
async function shrink(file) {
  // Send a 1600 px JPEG: plenty for faces, and much faster over the phone's connection.
  const bmp = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
  const c = document.createElement("canvas");
  c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale);
  c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
  bmp.close && bmp.close();
  return new Promise((res) => c.toBlob(res, "image/jpeg", 0.9));
}

async function onPhoto(e) {
  const file = e.target.files[0]; e.target.value = "";
  if (!file) return;
  $("#home").hidden = true; $("#result").hidden = false; window.scrollTo(0, 0);
  $("#busy").hidden = false; $("#matches").replaceChildren(); $("#others-wrap").hidden = true; $("#again").hidden = true;
  let blob;
  try { blob = await shrink(file); } catch (_) { blob = file; }
  try {
    const res = await api("/api/identify", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
    showResult(res);
  } catch (err) {
    $("#busy").hidden = true; toast(err.message); goHome();
  }
}
$("#cam").addEventListener("change", onPhoto);
$("#pick").addEventListener("change", onPhoto);

let lastFaces = [];
function showResult(res) {
  $("#busy").hidden = true; $("#again").hidden = false;
  lastFaces = res.faces.map((f, i) => ({ ...f, n: i + 1 }));
  const matches = lastFaces.filter((f) => f.status === "match");
  const others = lastFaces.filter((f) => f.status !== "match");
  const total = lastFaces.length;
  $("#matches").replaceChildren(...matches.map((f) => matchBlock(f, total)));
  if (!total) {
    $("#matches").replaceChildren(h("div", { class: "hero" }, h("div", {}, h("h1", { text: "No faces found" }),
      h("span", { text: "Try a closer photo with faces looking at the camera." }))));
  } else if (!matches.length) {
    $("#matches").replaceChildren(h("div", { class: "hero" }, h("div", {}, h("h1", { text: total === 1 ? "Not someone you know" : "Nobody you know" }),
      h("span", { text: total === 1 ? "Name them below if you know who it is." : `${total} faces, none of them named yet.` }))));
  }
  $("#others-wrap").hidden = !others.length;
  $("#others-title").textContent = matches.length ? "Also in this photo" : "Faces in this photo";
  $("#others").replaceChildren(...others.map(otherRow));
}

function circle(tag, props, icon, label) { return h(tag, props, h("i", {}, svg(icon)), label); }

function matchBlock(f, total) {
  const saveBtn = f.token ? circle("button", { onclick: async (e) => {
    const b = e.currentTarget; b.disabled = true;
    try {
      const r = await post("/api/name-face", { token: f.token, name: f.name });
      f.token = null; b.classList.add("done"); b.replaceChildren(h("i", {}, svg(ICON.check)), "Saved");
      toast(`${r.name} now has ${plural(r.reference_faces, "face", "faces")}.`);
    } catch (err) { b.disabled = false; toast(err.message); }
  } }, ICON.plus, "Save face") : null;
  const igBtn = f.instagram ? circle("a", { href: igUrl(f.instagram), target: "_blank", rel: "noopener" }, ICON.ig, "Instagram") : null;
  const extra = h("div", {});
  const block = h("section", { class: "match" },
    h("div", { class: "hero" }, h("img", { src: f.thumb, alt: "" }),
      h("div", {}, h("h1", { text: f.name }), h("span", { text: (f.instagram ? "@" + f.instagram + " · " : "") + (total > 1 ? `${f.n} of ${total} faces` : "Recognised") }))),
    h("div", { class: "circles" }, igBtn, saveBtn),
    extra);
  if (f.instagram) loadInstagram(f, extra);
  return block;
}

async function loadInstagram(f, slot) {
  slot.replaceChildren(statTiles({}), h("p", { class: "ig-note", text: "Loading Instagram…" }));
  let c;
  try { c = await api("/api/ig/card/" + encodeURIComponent(f.name)); }
  catch (err) { slot.replaceChildren(h("p", { class: "ig-note", text: err.message })); return; }
  if (c.connect_needed) {
    slot.replaceChildren(h("p", { class: "ig-note", text: "Connect Instagram once on your PC to see their stats and posts here." }),
      h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async () => {
        try { await post("/api/ig/connect"); toast("A Chrome window opened on your PC. Sign in to Instagram there."); }
        catch (err) { toast(err.message); }
      } }, "Connect on my PC")));
    return;
  }
  if (c.error) { slot.replaceChildren(h("p", { class: "ig-note", text: c.error })); return; }
  const recent = c.recent || [];
  slot.replaceChildren(...[
    statTiles(c),
    c.bio ? h("p", { class: "bio", text: c.bio }) : null,
    c.highlights && c.highlights.length ? h("div", { class: "chips" }, c.highlights.map((t) => h("span", { text: t }))) : null,
    c.private ? h("p", { class: "ig-note", text: "Their posts aren't visible to you." }) : null,
    recent.length ? h("div", { class: "posts" }, recent.slice(0, 3).map((p) =>
      h("a", { href: p.url, target: "_blank", rel: "noopener" }, h("img", { src: p.img, alt: p.date ? "Post from " + p.date : "Post" })))) : null].filter(Boolean));
}

function statTiles(c) {
  const last = (c.recent && c.recent[0] && c.recent[0].date) ? c.recent[0].date.replace(/, \d{4}$/, "").replace(/^([A-Za-z]{3})[a-z]*/, "$1") : "–";
  return h("div", { class: "stats" },
    h("div", {}, h("strong", { text: fmt(c.followers) }), h("span", { text: "followers" })),
    h("div", {}, h("strong", { text: fmt(c.posts) }), h("span", { text: "posts" })),
    h("div", {}, h("strong", { text: c.followers === undefined ? "–" : last }), h("span", { text: "last post" })));
}

function otherRow(f) {
  let line, action = null;
  if (f.status === "too_small") line = "Too small or blurry to tell";
  else if (f.status === "not_sure" && f.best_guess) { line = `Might be ${f.best_guess}`; action = "Check"; }
  else { line = "Not named yet"; action = "Name"; }
  const props = { class: "item" };
  if (f.token) props.onclick = () => nameSheet(f);
  return h("li", {}, h(f.token ? "button" : "div", props,
    h("img", { src: f.thumb, alt: "" }),
    h("div", {}, h("strong", { text: `Face ${f.n}` }), h("span", { text: line })),
    f.token && action ? h("span", { class: "go", text: action }) : null));
}

async function nameFace(f, name) {
  try {
    const r = await post("/api/name-face", { token: f.token, name });
    closeSheet();
    toast(r.new_person ? `Saved ${r.name}.` : `Added this face to ${r.name}.`);
    f.status = "match"; f.name = r.name; f.token = null; f.instagram = (people.find((p) => p.name === r.name) || {}).instagram;
    showResult({ faces: lastFaces });
  } catch (err) { toast(err.message); }
}

function nameSheet(f) {
  const input = h("input", { type: "text", list: "names", placeholder: "Their name", autocomplete: "off", autocapitalize: "words", enterkeyhint: "done" });
  const save = h("button", { class: "btn primary", onclick: () => input.value.trim() && nameFace(f, input.value) }, "Save");
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); });
  openSheet(h("div", {},
    h("img", { src: f.thumb, alt: "", class: "sheet-face" }),
    h("h2", { id: "sheet-title", text: "Who is this?" }),
    h("p", { class: "sub", text: f.status === "not_sure" && f.best_guess ? (f.note || `It might be ${f.best_guess}, but the app isn't sure.`) : "Type an existing name to add this face to them, or a new name to save someone new. Only name people you know." }),
    f.status === "not_sure" && f.best_guess ? h("div", { class: "row" }, h("button", { class: "btn primary", onclick: () => nameFace(f, f.best_guess) }, `Yes, it's ${f.best_guess}`)) : null,
    h("div", { class: "field" }, input, save)));
}

/* ---------- a person ---------- */
async function personSheet(name) {
  let p;
  try { p = await api("/api/people/" + encodeURIComponent(name)); } catch (err) { toast(err.message); return; }
  const grid = h("div", { class: "grid" }, p.faces.map((f) => h("div", { class: "cell" },
    h("img", { src: f.thumb, alt: "", loading: "lazy" }),
    p.faces.length > 1 ? h("button", { onclick: async (e) => {
      try { await api("/api/faces/" + f.id, { method: "DELETE" }); e.target.closest(".cell").remove(); toast("Removed that face."); loadPeople(); }
      catch (err) { toast(err.message); }
    } }, "Not them") : null)));
  const rename = h("input", { type: "text", list: "names", value: p.name, autocomplete: "off", autocapitalize: "words" });
  const ig = p.instagram
    ? h("div", { class: "row" },
        h("a", { class: "btn", href: igUrl(p.instagram), target: "_blank", rel: "noopener" }, "@" + p.instagram),
        h("button", { class: "btn", onclick: async () => { try { await post(`/api/people/${encodeURIComponent(p.name)}/instagram`, { handle: "" }); toast("Unlinked Instagram."); personSheet(p.name); loadPeople(); } catch (err) { toast(err.message); } } }, "Unlink"))
    : h("p", { class: "grey small", text: "No Instagram linked. Ask Claude to link it from your Following list." });
  openSheet(h("div", {},
    h("h2", { id: "sheet-title", text: p.name }),
    h("p", { class: "sub", text: `${plural(p.faces.length, "saved face", "saved faces")}. Tap "Not them" on any face that's someone else.` }),
    grid, ig,
    h("div", { class: "section" },
      h("h3", { text: "Rename or merge" }),
      h("p", { class: "grey small", text: "Type someone else's name to merge the two into one person." }),
      h("div", { class: "field" }, rename, h("button", { class: "btn primary", onclick: async () => {
        try {
          const r = await post(`/api/people/${encodeURIComponent(p.name)}/rename`, { to: rename.value });
          toast(r.merged ? `Merged into ${r.name}.` : `Renamed to ${r.name}.`); closeSheet(); loadPeople();
        } catch (err) { toast(err.message); }
      } }, "Save"))),
    h("div", { class: "section" },
      h("button", { class: "btn danger", onclick: async (e) => {
        const b = e.currentTarget;
        if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = `Tap again to delete ${p.name} for good`; return; }
        try { await api("/api/people/" + encodeURIComponent(p.name), { method: "DELETE" }); toast(`Deleted ${p.name}.`); closeSheet(); loadPeople(); }
        catch (err) { toast(err.message); }
      } }, `Delete ${p.name}`))));
}

/* ---------- naming groups from the photo library ---------- */
let skipped = [];
async function groupSheet() {
  let g;
  try { g = await api("/api/groups/next?after=" + skipped.join(",")); } catch (err) { toast(err.message); return; }
  if (!g.group) { closeSheet(); toast("No more faces to name."); loadPeople(); return; }
  const input = h("input", { type: "text", list: "names", placeholder: "Their name", autocomplete: "off", autocapitalize: "words", enterkeyhint: "done" });
  const save = async (name) => {
    if (!name.trim()) return;
    try { const r = await post(`/api/groups/${g.group}/name`, { name }); toast(r.merged_into_existing_person ? `Added to ${r.name}.` : `Saved ${r.name}.`); groupSheet(); }
    catch (err) { toast(err.message); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") save(input.value); });
  openSheet(h("div", {},
    h("h2", { id: "sheet-title", text: "Who is this?" }),
    h("p", { class: "sub", text: `In ${plural(g.photos, "photo", "photos")} of yours.` }),
    h("div", { class: "grid" }, g.thumbs.map((t) => h("img", { src: t, alt: "" }))),
    g.looks_like ? h("p", { class: "guess" }, "Looks a bit like ", h("button", { onclick: () => save(g.looks_like) }, g.looks_like), ". Tap if it's them.") : null,
    h("div", { class: "field" }, input, h("button", { class: "btn primary", onclick: () => save(input.value) }, "Save")),
    h("div", { class: "row" },
      h("button", { class: "btn", onclick: async () => { try { await post(`/api/groups/${g.group}/skip`); groupSheet(); } catch (err) { toast(err.message); } } }, "Don't know them"),
      h("button", { class: "btn", onclick: () => { skipped.push(g.group); groupSheet(); } }, "Later"),
      h("button", { class: "btn", onclick: () => { closeSheet(); loadPeople(); } }, "Done"))));
}

/* ---------- sheet ---------- */
function openSheet(content) {
  $("#sheet-content").replaceChildren(content);
  $("#sheet").hidden = false; document.body.style.overflow = "hidden";
  const first = $("#sheet input"); if (first && !first.value) setTimeout(() => first.focus(), 250);
}
function closeSheet() { $("#sheet").hidden = true; document.body.style.overflow = ""; }
$("#sheet").addEventListener("click", (e) => { if (e.target.closest("[data-close]")) closeSheet(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

/* ---------- start ---------- */
(async () => {
  try {
    const s = await api("/api/session");
    if (s.signed_in) goHome(); else showLock(s.setup_needed);
  } catch (err) {
    document.body.textContent = "Can't reach your PC. Make sure it's on and Tailscale is connected on this phone.";
  }
})();
