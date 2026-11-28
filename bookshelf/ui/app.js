
const $ = s => document.querySelector(s);
let note = "", boot = null, books = [], tab = "all", current = null, bust = Date.now(), version = -1, connected = false;
const isErr = t => /^(Problem|Couldn't|Error|Not added|Plug in)|failed/i.test(t);
const msgHtml = t => t ? `<span class="${isErr(t) ? "err" : ""}">${esc(t)}</span>` : "";
function showErr(t){ note = `<span class="err">${esc(t)}</span>`; $("#msg").innerHTML = note; }
const esc = s => String(s??"").replace(/[&<>"]/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

function cover(b){
  if (b.new_book_pending && !b.new_cover) return b.file_cover ? `<img loading="lazy" src="/cover/${b.id}?t=${bust}" alt="">`
    : `<div class="ph">${b.format==="pdf" ? "New PDF – the book reader will show page 1 as its cover" : "New book – no cover inside"}</div>`;
  if (b.new_cover && !b.on_reader && b.file_cover) return `<img loading="lazy" src="/cover/${b.id}?t=${bust}" alt="">`;
  if (b.reader_thumb) return `<img loading="lazy" src="/reader-thumb/${b.id}?t=${bust}" alt="">`;
  if (b.format==="mobi") return `<div class="ph">The book reader can't open this file</div>`;
  if (b.file_cover) return `<img loading="lazy" src="/cover/${b.id}?t=${bust}" alt="">`;
  return b.redraw_pending ? `<div class="ph">The book reader shows this cover again after you eject it</div>` : `<div class="ph">No cover yet</div>`;
}
function tag(b){
  let t = b.new_cover ? `<span class="tag">${b.cover_source==="online" ? "new original cover" : b.cover_source==="uploaded" ? "uploaded cover" : "generated cover"}</span>`
        : b.cover_pending ? `<span class="tag orig">original cover</span>` : "";
  if (b.delete) return `<span class="tag del">will be deleted</span>`;
  if (b.new_book) t += `<span class="tag nb">new book</span>`;
  if (b.conversions.length) t += `<span class="tag conv">${b.conversions.map(c=>c.to.toUpperCase()).join(" · ")}</span>`;
  return t;
}
const pages = b => { const p=(b.info||{}).pages; return p ? `${(b.info.pages_estimated?"about ":"")}${p} ${p===1?"page":"pages"}` : ""; };
function statusLine(b){
  const conv = b.conversions.filter(c=>!c.on_reader);
  if (b.delete) return ["wait", "Deleted when you click Apply"];
  if (b.new_book_pending) return ["wait", "Not on your book reader yet"];
  if (b.cover_pending) return ["wait", b.new_cover ? "Not applied to your book reader yet" : "Original not back on the book reader yet"];
  if (conv.length) return ["wait", `${conv.map(c=>c.label).join(", ")} copy not on the book reader yet`];
  if (b.problem) return [`bad`, b.format==="mobi" ? "Can't open on the book reader" : "Damaged file"];
  if (b.status==="reading") return ["reading", `Reading · ${b.percent}%`];
  if (b.status==="finished") return ["finished", "Finished"];
  return ["", "Unread"];
}
// every change bookshelf made (or will make) to a book, in words
function changes(b){
  const c = [];
  if (b.delete) c.push("Will be deleted");
  if (b.new_book) c.push(b.from_mobi ? "New book (converted from MOBI)" : "New book");
  if (b.new_cover) c.push(b.cover_source==="online" ? "New original cover" : b.cover_source==="uploaded" ? "Uploaded cover" : "Generated cover");
  else if (b.cover_pending) c.push("Original cover");
  for (const x of b.conversions) c.push(`${x.label} copy`);
  return c;
}
const changed = b => changes(b).length > 0;
function card(b, inChanges){
  let [cls, txt] = statusLine(b);
  if (inChanges) [cls, txt] = [b.pending ? "wait" : "finished", changes(b).join(" · ")];
  return `
    <div class="card${b.delete ? " del" : ""}" data-id="${b.id}">
      <div class="cover">${cover(b)}${tag(b)}</div>
      <div class="t" title="${esc(b.title)}">${esc(b.title)}</div>
      <div class="l" title="${esc(b.authors.join(", "))}">${esc(b.authors.join(", ")||"Unknown author")}</div>
      <div class="l">${pages(b)||"&nbsp;"}</div>
      <div class="l st ${cls}" title="${esc(txt)}">${esc(txt)}</div>
    </div>`;
}
function render(){
  const q = $("#search").value.toLowerCase(), st = $("#status").value;
  const list = books.filter(b =>
    (tab==="all" || changed(b)) &&
    (!st || (st==="pdf" ? b.format==="pdf" : b.status===st)) &&
    (!q || (b.title+" "+b.authors.join(" ")+" "+b.device_path).toLowerCase().includes(q)));
  if (!books.length) {
    const pr = lastStatus.progress;
    $("#grid").innerHTML = `<div class="empty">${connected ? (pr ? `Reading your book reader… ${pr[0]} / ${pr[1]} scanned<div class="bar"><i style="width:${Math.round(100*pr[0]/Math.max(1,pr[1]))}%"></i></div>` : "Reading your book reader…") : "<b>Plug in your book reader</b> and tap <b>Connect</b> on it.<br>bookshelf reads your books automatically. Nothing on the book reader changes until you click “Apply to book reader”.<div class=\"demoline\"><div class=\"q\">No book reader with you?</div><a href=\"#\" id=\"demoBtn\" title=\"Free programming books on a pretend book reader. Your own library isn't touched.\">Try it with sample books →</a><span class=\"or\">or</span><a href=\"https://standardebooks.org/ebooks\" target=\"_blank\" rel=\"noopener\" class=\"textlink\" title=\"Free, public-domain classics with good covers. Download the book reader file (.kepub.epub), plug in your book reader and drop the file on this page.\">get a free book from Standard Ebooks ↗</a></div>"}</div>`;
    $("#tabs").innerHTML = ""; return;
  }
  if (tab==="changes") {
    const wait = list.filter(b=>b.pending), done = list.filter(b=>!b.pending);
    $("#grid").innerHTML = !list.length ? `<div class="empty">No changes yet. Open a book to give it a new cover, or add books.</div>`
      : (wait.length ? `<div class="group">Not on your book reader yet (${wait.length}) – click “Apply to book reader”</div>` + wait.map(b=>card(b,true)).join("") : "")
      + (done.length ? `<div class="group">Done – on your book reader (${done.length})</div>` + done.map(b=>card(b,true)).join("") : "");
  } else {
    $("#grid").innerHTML = list.length ? list.map(b=>card(b,false)).join("") : `<div class="empty">No books here.</div>`;
  }
  const nCh = books.filter(changed).length;
  $("#tabs").innerHTML = `<button data-t="all" class="${tab==="all"?"on":""}">All (${books.length})</button><button data-t="changes" class="${tab==="changes"?"on":""}">Changes (${nCh})</button>`;
}
let lastStatus = {};
function status(s){
  const hadProgress = !!lastStatus.progress; lastStatus = s;
  if (!books.length && (s.progress || hadProgress)) render();
  connected = s.connected; $("#readerPath").textContent = s.demo ? "Demo book reader · sample books" : (s.reader || "");
  $("#demoBar").style.display = s.demo ? "" : "none";
  $("#demoBar").innerHTML = s.demo ? (s.real_reader_plugged ? "<b>Your book reader is plugged in.</b> Click <b>Exit demo</b> to see your own books." : "<b>Demo mode</b> – free sample books on a pretend book reader. Try anything: your own Kobo and library aren't touched. Click <b>Exit demo</b> when you're done.") : "";
  $("#exitDemoBtn").style.display = s.demo ? "" : "none"; $("#readerPath").style.display = s.connected ? "" : "none";
  $("#dot").className = "dot" + (s.busy ? " busy" : s.connected ? " on" : "");
  const pend = books.filter(b=>b.pending).length;
  $("#readerText").textContent = s.busy ? s.busy + (s.progress ? ` ${s.progress[0]} / ${s.progress[1]} scanned` : "")
    : s.connected ? "connected"
    : "No book reader connected";
  $("#msg").innerHTML = s.message ? msgHtml(s.message) : note;
  const miss = s.missing || [];
  $("#missing").style.display = miss.length ? "" : "none";
  const what = {"pypdf": "read your PDFs", "Pillow": "make covers", "mobi": "convert MOBI books"};
  $("#missing").innerHTML = miss.length ? `<b>bookshelf can't ${miss.map(m => what[m] || m).join(" or ")} yet</b> – a helper is missing on this Mac (${miss.join(", ")}) and installing it automatically didn't work. In Terminal, run <code>python3 -m pip install --user ${miss.join(" ")}</code> and bookshelf restarts by itself.` : "";
  $("#syncBtn").disabled = !s.connected || !!s.busy || !pend;
  $("#syncBtn").textContent = pend ? `Apply to book reader (${pend})` : "Apply to book reader";
  $("#syncBtn").className = "sync" + (pend && s.connected ? " go" : "");
  $("#resetBtn").style.display = !s.connected && books.length ? "" : "none";
  $("#ejectBtn").style.display = s.connected && !s.demo ? "" : "none";
  $("#ejectBtn").disabled = !!s.busy;
  $("#syncBtn").title = !pend ? "No changes to apply" : s.connected ? "Copy your new books and cover changes to the book reader (originals are backed up, every copy is checked)" : "Plug in the book reader to apply your changes";
  $("#addBtn").disabled = !s.connected;
}
async function load(){
  const j = await (await fetch("/api/books")).json(); books = j.books; version = j.version; bust = Date.now();
  status(j); render(); if (current) openPanel(current);
}
async function poll(){
  try {
    const s = await (await fetch("/api/status")).json();
    if (boot && s.boot !== boot) { location.reload(); return; }  // bookshelf was updated: show the new version
    boot = s.boot;
    if (s.version !== version) await load(); else status(s);
  } catch(e) {}
  setTimeout(poll, lastStatus.busy ? 700 : 2500);
}
function row(k,v){ return v ? `<tr><td>${k}</td><td>${v}</td></tr>` : ""; }
let candsFor = null;
const keepCands = id => { const k = candsFor === id; candsFor = id; return k; };
function openPanel(id){
  const b = books.find(x=>x.id===id); if(!b) return; current = id; const i = b.info||{};
  $("#pTitle").textContent = b.title;
  $("#pSub").textContent = b.authors.join(", ") || "Unknown author";
  document.querySelector("#panel .two").style.display = b.problem ? "none" : "";
  $("#pReader").innerHTML = b.reader_thumb ? `<img src="/reader-thumb/${b.id}?t=${bust}" alt="">` : `<div class="ph">${b.new_book_pending ? "Not on your book reader yet" : "Not drawn by the book reader yet"}</div>`;
  $("#pNewBook").style.display = b.new_book ? "" : "none";
  $("#pNewBook").innerHTML = !b.new_book ? "" : b.new_book_pending
    ? `New book${b.from_mobi ? " (converted from MOBI, because the book reader can't open MOBI)" : ""} – it is copied to your book reader when you click “Apply to book reader”. <button class="linkbtn" id="removeBtn">Don't add it</button>`
    : `You added this book with bookshelf${b.from_mobi ? " (converted from MOBI)" : ""}. It is on your book reader.`;
  $("#pNew").innerHTML = b.new_cover && b.file_cover ? `<img src="/cover/${b.id}?t=${bust}" alt="">` : `<div class="ph">Generate one, find one online, or drop / paste an image here</div>`;
  $("#pNewCap").textContent = b.new_cover ? "New cover" : "New cover (drop or paste an image here too)";
  $("#actBtn").innerHTML = b.new_cover ? `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg><span>Original</span>` : `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg><span>Generate</span>`;
  $("#actBtn").title = b.new_cover ? "Go back to the book's own cover" : "Make a readable cover: the book's picture with a big title (or a clean title page)";
  const ct = b.convert_targets || [];
  $("#convBtn").disabled = !ct.length;
  $("#convBtn").title = ct.length ? "Make a copy of this book in another format" : "No other format available for this book";
  $("#convMenu").classList.remove("open");
  $("#convMenu").innerHTML = ct.map(t => `<button data-to="${t.to}">Convert to ${t.label}${t.experimental ? "<br><small>experimental – text only, layout is lost</small>" : ""}</button>`).join("");
  $("#actBtn").className = "tool " + (b.new_cover ? "t-orig" : "primary");
  $("#actBtn").dataset.v = b.new_cover ? "0" : "1";
  $("#delBtn").innerHTML = b.delete ? `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg><span>Keep</span>` : `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/></svg><span>Delete</span>`;
  $("#delBtn").className = "tool " + (b.delete ? "t-orig" : "t-del");
  $("#delBtn").title = b.delete ? "Keep this book on your book reader" : b.new_book_pending ? "Don't add this book to your book reader" : "Delete this book from your book reader (when you click Apply to book reader)";
  for (const id of ["actBtn","findBtn","upBtn","convBtn"]) $("#"+id).disabled = b.delete || (id==="convBtn" && !ct.length);
  const mobi = b.format === "mobi";
  $("#choiceBox").style.display = "";   // damaged files: only Delete; MOBI: Convert and Delete
  document.querySelector("#panel .btnrow").style.display = "";
  for (const id of ["actBtn","findBtn","upBtn"]) $("#"+id).style.display = b.problem ? "none" : "";
  $("#convBtn").parentElement.style.display = b.problem && !mobi ? "none" : "";
  $("#problem").style.display = b.problem ? "" : "none";
  $("#problem").textContent = b.format==="mobi" ? "This is a MOBI file. The book reader can't open MOBI files, so this book can't be read on it yet. Choose “Convert to… EPUB” below, then click “Apply to book reader”." : "This file is damaged: " + (b.problem||"") + ". Download it again.";
  if (!keepCands(id)) $("#cands").innerHTML = "";
  $("#pState").textContent = b.delete ? "This book is deleted from your book reader when you click “Apply to book reader”. bookshelf keeps a copy of the file." : (b.new_book_pending && !b.new_cover ? "" : !b.new_cover ? (b.cover_pending ? "Click “Apply to book reader” at the top to put the original cover back." : "Your book reader shows the book's own cover.")
    : b.on_reader ? "The new cover is on your book reader."
    : "Not on your book reader yet. Click “Apply to book reader” at the top when you're ready.")
    + b.conversions.map(c => c.on_reader ? ` A ${c.label} copy is on your book reader.` : ` A ${c.label} copy is ready – it is added to your book reader next to the original when you click “Apply to book reader”.`).join("");
  $("#info").innerHTML = row("Pages", pages(b).replace(/ pages?$/,"")) + row("Published", [i.year, i.publisher, i.place].filter(Boolean).map(esc).join(", "))
    + row("Author from", i.country ? `${i.flag} ${esc(i.country)}` : "") + row("Reading", b.problem ? "" : (b.status==="reading" ? `Reading · ${b.percent}%` : b.status==="finished" ? "Finished" : "Unread") + (b.annotations ? ` · ${b.annotations} highlights` : ""))
    + row("On the book reader as", b.reader_title && b.reader_title!==b.title ? esc(b.reader_title) : "") + row("File", esc(b.device_path));
  $("#panel").classList.add("open"); document.body.classList.add("panel");
}
$("#panel").addEventListener("click", async e => {
  if (e.target.id !== "removeBtn" || !current) return;
  const r = await fetch(`/api/books/${current}/remove`, {method:"POST", headers:{"X-Bookshelf":"1"}});
  if (!r.ok) { showErr((await r.json()).error); return; }
  closePanel(); await load();
});
async function addBooks(files){
  files = [...files]; if (!files.length) return;
  if (!connected) { showErr("Plug in your book reader first, then add books."); return; }
  const errs = []; let ok = 0;
  for (const [i, f] of files.entries()) {
    $("#msg").innerHTML = note = `<span class="muted">Adding ${files.length > 1 ? `${i+1} / ${files.length}: ` : ""}${esc(f.name)}…</span>`;
    if (!/\.(epub|pdf|mobi|azw3?)$/i.test(f.name)) { errs.push(`${f.name}: not a book (EPUB, KEPUB, PDF or MOBI)`); continue; }
    const r = await fetch("/api/add-book", {method:"POST", headers:{"X-Bookshelf":"1", "X-Filename": encodeURIComponent(f.name)}, body: f});
    if (r.ok) ok++; else errs.push((await r.json()).error || f.name);
  }
  await load();
  if (ok) { tab = "changes"; render(); }
  note = (ok ? `<span>Added ${ok} ${ok===1?"book":"books"}. Click “Apply to book reader” to copy ${ok===1?"it":"them"} to your book reader.</span>` : "") + (errs.length ? ` <span class="err">Not added – ${esc(errs.join("; "))}</span>` : "");
  $("#msg").innerHTML = note;
}
$("#addBtn").onclick = () => $("#addFile").click();
$("#addFile").onchange = e => { addBooks(e.target.files); e.target.value = ""; };
// The overlay stays only while a file is dragged over the page: browsers keep sending "dragover",
// so when those stop (file dragged away, drop cancelled, page re-drawn) it hides by itself.
let dragTimer = null;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
const hideDrop = () => { clearTimeout(dragTimer); $("#dropAll").classList.remove("on"); };
document.addEventListener("dragover", e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  if (e.target.closest?.("#pNew")) { hideDrop(); return; }
  $("#dropAll").classList.add("on");
  clearTimeout(dragTimer); dragTimer = setTimeout(hideDrop, 250);
});
document.addEventListener("dragleave", e => { if (!e.relatedTarget) hideDrop(); });
document.addEventListener("drop", e => {
  hideDrop();
  if (!hasFiles(e) || e.target.closest?.("#pNew")) return;
  e.preventDefault(); addBooks(e.dataTransfer.files);
});
["dragend", "mousemove", "keydown", "blur"].forEach(t => window.addEventListener(t, hideDrop));
function closePanel(){ $("#panel").classList.remove("open"); document.body.classList.remove("panel"); current = null; }
$("#delBtn").onclick = async () => {
  const b = books.find(x=>x.id===current); if (!b) return;
  const value = !b.delete;
  if (value && !confirm(b.new_book_pending
      ? `Don't add “${b.title}” to your book reader?`
      : `Delete “${b.title}” from your book reader?\n\nIt is deleted when you click “Apply to book reader”. Its reading progress and highlights on the book reader are lost. bookshelf keeps a copy of the file in library/deleted, so you can add it again later.`)) return;
  const r = await fetch(`/api/books/${current}/delete`, {method:"POST", headers:{"Content-Type":"application/json","X-Bookshelf":"1"}, body:JSON.stringify({value})});
  const j = await r.json();
  if (!r.ok) { showErr(j.error || r.status); return; }
  if (j.removed) closePanel();
  await load();
};
async function setDemo(on){
  showErr(""); $("#msg").innerHTML = `<span class="muted">${on ? "Starting the demo…" : "Leaving the demo…"}</span>`;
  const r = await fetch("/api/demo", {method:"POST", headers:{"Content-Type":"application/json","X-Bookshelf":"1"}, body:JSON.stringify({on})});
  if (!r.ok) { showErr((await r.json()).error); return; }
  closePanel(); books = []; tab = "all";  // the page reloads by itself when bookshelf has restarted
}
$("#exitDemoBtn").onclick = () => setDemo(false);
$("#grid").addEventListener("click", e => { if (e.target.id === "demoBtn") { e.preventDefault(); setDemo(true); } });
$("#grid").onclick = e => { const c = e.target.closest(".card"); if (c) openPanel(c.dataset.id); };
$("#tabs").onclick = e => { const t = e.target.closest("button"); if (!t) return; tab = t.dataset.t; render(); };
$("#status").onchange = render; $("#search").oninput = render;
$("#closeBtn").onclick = () => { closePanel(); };
document.addEventListener("keydown", e => { if (e.key==="Escape") $("#closeBtn").click(); });
$("#ejectBtn").onclick = async () => {
  const pend = books.filter(b=>b.pending).length;
  if (pend && !confirm(`${pend} ${pend===1?"change is":"changes are"} not applied to the book reader yet.\n\nEject anyway? They stay saved and can be applied next time.`)) return;
  const r = await fetch("/api/eject", {method:"POST", headers:{"X-Bookshelf":"1"}});
  if (!r.ok) showErr((await r.json()).error);
  await load();
};
$("#syncBtn").onclick = async () => { note = ""; const r = await fetch("/api/sync", {method:"POST", headers:{"X-Bookshelf":"1"}}); if (!r.ok) showErr((await r.json()).error); };
$("#resetBtn").onclick = async () => {
  if (!confirm("Start over?\n\nThis deletes everything bookshelf stored: the book list, your cover choices, the new covers and the backups of the original books.\n\nBooks on your book reader are not touched. Covers already changed on the book reader stay as they are.")) return;
  const r = await fetch("/api/reset", {method:"POST", headers:{"X-Bookshelf":"1"}});
  if (!r.ok) { showErr((await r.json()).error); return; }
  closePanel(); await load();
};
async function uploadCover(file){
  if (!current || !file || !file.type.startsWith("image/")) return;
  $("#pState").textContent = "Uploading…";
  const r = await fetch(`/api/books/${current}/upload-cover`, {method:"POST", headers:{"X-Bookshelf":"1", "Content-Type": file.type}, body: file});
  if (!r.ok) { $("#pState").textContent = "Couldn't use that image: " + ((await r.json()).error || r.status); return; }
  $("#cands").innerHTML = ""; await load();
}
$("#upBtn").onclick = () => $("#upFile").click();
$("#upFile").onchange = e => { uploadCover(e.target.files[0]); e.target.value = ""; };
$("#pNew").addEventListener("dragover", e => { e.preventDefault(); e.currentTarget.classList.add("drop"); });
$("#pNew").addEventListener("dragleave", e => e.currentTarget.classList.remove("drop"));
$("#pNew").addEventListener("drop", e => { e.preventDefault(); e.stopPropagation(); e.currentTarget.classList.remove("drop"); hideDrop(); uploadCover(e.dataTransfer.files[0]); });
document.addEventListener("paste", e => {   // paste a screenshot while a book is open
  if (!current || !$("#panel").classList.contains("open")) return;
  const item = [...(e.clipboardData?.items || [])].find(i => i.type.startsWith("image/"));
  if (item) { e.preventDefault(); uploadCover(item.getAsFile()); }
});
$("#findBtn").onclick = async () => {
  if (!current) return; const btn = $("#findBtn"); btn.disabled = true; btn.querySelector("span").textContent = "Searching…";
  try {
    const r = await fetch(`/api/books/${current}/lookup`); const j = await r.json();
    if (!r.ok) throw new Error(j.error);
    $("#cands").innerHTML = j.results.length ? j.results.map(x => `<div class="cand" data-url="${esc(x.cover_url)}"><img src="${esc(x.thumb_url)}" alt=""><div>${esc(x.title)}${x.year ? " (" + x.year + ")" : ""}</div></div>`).join("")
      + `<div class="none">Click a cover to use it. It is applied to the book reader when you click “Apply to book reader”.</div>`
      : `<div class="none">No covers found online for this book.</div>`;
  } catch (e) { $("#cands").innerHTML = `<div class="none">${esc(e.message)}</div>`; }
  btn.disabled = false; btn.querySelector("span").textContent = "Search";
};
$("#cands").onclick = async e => {
  const c = e.target.closest(".cand"); if (!c || !current) return;
  c.style.opacity = .5;
  const r = await fetch(`/api/books/${current}/online-cover`, {method:"POST", headers:{"Content-Type":"application/json","X-Bookshelf":"1"}, body:JSON.stringify({url: c.dataset.url})});
  if (!r.ok) { showErr("Error: " + ((await r.json()).error||r.status)); c.style.opacity = 1; return; }
  $("#cands").innerHTML = ""; await load();
};
$("#convBtn").onclick = e => { e.stopPropagation(); $("#convMenu").classList.toggle("open"); };
document.addEventListener("click", e => { if (!e.target.closest(".convwrap")) $("#convMenu").classList.remove("open"); });
$("#convMenu").onclick = async e => {
  const o = e.target.closest("button"); if (!o || !current) return;
  $("#convMenu").classList.remove("open");
  const btn = $("#convBtn"); btn.disabled = true; btn.querySelector("span").textContent = "Converting…";
  $("#pState").textContent = "Converting… this can take a minute for big books.";
  const r = await fetch(`/api/books/${current}/convert`, {method:"POST", headers:{"Content-Type":"application/json","X-Bookshelf":"1"}, body:JSON.stringify({to: o.dataset.to})});
  btn.disabled = false; btn.querySelector("span").textContent = "Convert";
  if (!r.ok) { $("#pState").textContent = "Couldn't convert: " + ((await r.json()).error || r.status); return; }
  await load();
};
$("#actBtn").onclick = async e => {
  const t = e.currentTarget; if (!current) return;
  t.disabled = true;
  const r = await fetch(`/api/books/${current}/new-cover`, {method:"POST", headers:{"Content-Type":"application/json","X-Bookshelf":"1"}, body:JSON.stringify({value: t.dataset.v==="1"})});
  t.disabled = false; if (!r.ok) { showErr("Error: " + ((await r.json()).error||r.status)); return; }
  await load();
};
load(); poll();
