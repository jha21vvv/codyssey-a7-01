"use strict";
// 상태는 이 화면의 메모리에만 둔다. 서버에서 온 글과 사용자의 글은 모두 textContent로 넣는다. innerHTML은 쓰지 않는다.
const $ = (id) => document.getElementById(id);
const WHAT = { answer: "답", ask: "확인이 필요해요", not_found: "공고에서 찾지 못함", no_notice: "맞는 공고가 없음", chat: "안내", held: "답하지 않는 공고", error: "답하지 못함" };
let state = null, labels = {}, limit = 1000, busy = false, turn = 0;

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

// 답의 글 → 문단, 목록, 제목. 꾸밈은 줄의 첫 글자로만 정하고 글은 그대로 넣는다.
function written(text) {
  const box = make("div", "", "words");
  let list = null;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*[-•]\s+(.*)$/), head = line.match(/^#{1,4}\s+(.*)$/);
    if (item) {
      if (!list) box.append((list = make("ul")));
      list.append(make("li", item[1]));
      continue;
    }
    list = null;
    if (head) box.append(make("h3", head[1]));
    else if (line.trim()) box.append(make("p", line));
  }
  return box;
}

function sourcesOf(sources) {
  const box = make("div", "", "sources");
  box.append(make("h3", "출처"));
  const list = make("ul");
  for (const s of sources) {
    const item = make("li", s.name + " ");
    for (const page of s.pages) {
      const button = make("button", `${page}쪽`, "page");
      button.type = "button";
      button.setAttribute("aria-label", `${s.name} ${page}쪽 보기`);
      button.addEventListener("click", () => openSource(s.doc_id, page, s.name));
      item.append(button);
    }
    list.append(item);
  }
  box.append(list);
  return box;
}

function show(who, content, className) {
  const item = make("li", "", `turn ${className}`);
  item.append(make("span", who, "who"), content);
  $("log").append(item);
  item.scrollIntoView({ block: "nearest" });
}

function showReply(reply) {
  const box = make("div");
  box.append(written(reply.text));
  if (reply.warnings && reply.warnings.length) box.append(make("p", `근거에서 확인하지 못한 값: ${reply.warnings.join(", ")}. 공고문에서 꼭 확인하세요.`, "warning"));
  if (reply.sources && reply.sources.length) box.append(sourcesOf(reply.sources));
  if (reply.model_note) box.append(make("p", reply.model_note, "small"));
  if (reply.notice && (reply.action === "answer" || reply.action === "not_found")) box.append(make("p", reply.notice, "small"));
  show(WHAT[reply.action] || "답", box, `reply ${reply.action === "ask" ? "asking" : reply.action === "error" ? "failed" : ""}`);
}

function showMemory() {
  const list = $("memory");
  list.replaceChildren();
  const groups = new Set((state ? state.search : []).map((r) => r.notice)).size;
  const add = (kind, index, name, value) => {
    const item = make("li");
    item.append(make("span", name, "name"), make("span", value, "value"));
    const button = make("button", "지우기", "quiet");
    button.type = "button";
    button.setAttribute("aria-label", `${name} ${value} 지우기`);
    button.disabled = busy;
    button.addEventListener("click", () => forget(kind, index, `${name} ${value}`));
    item.append(button);
    list.append(item);
  };
  const money = (v) => (/^\d+원$/.test(v) ? `${Number(v.slice(0, -1)).toLocaleString("ko-KR")}원` : v.replace(/^(월|연) (\d+)원$/, (_, when, n) => `${when} ${Number(n).toLocaleString("ko-KR")}원`));
  for (const [i, r] of (state ? state.search : []).entries()) add("search", i, `${groups > 1 ? `${r.notice}번째 ` : ""}${labels[r.field] || r.field}`, money(r.value));
  for (const [i, r] of (state ? state.applicant : []).entries()) add("applicant", i, `${r.whose}의 ${labels[r.field] || r.field}`, money(r.value));
  $("memory-empty").hidden = list.children.length > 0;
}

async function send(path, body) {
  const response = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const found = await response.json();
  if (!response.ok) throw new Error(found.message || "처리하지 못했습니다.");
  return found;
}

function setBusy(on) {
  busy = on;
  $("send").disabled = on;
  $("reset").disabled = on;
  $("waiting").hidden = !on;
  for (const button of document.querySelectorAll("#memory button, .example")) button.disabled = on;
}

async function ask(text) {
  if (busy || !text.trim()) return;
  if (text.length > limit) return showReply({ action: "error", text: `물음은 ${limit.toLocaleString("ko-KR")}자까지 적을 수 있습니다.` });
  const mine = ++turn;
  $("empty").hidden = true;
  $("question").value = "";
  show("나", make("p", text), "mine");
  setBusy(true);
  const start = Date.now();
  // 기다린 시간은 눈으로만 보인다. 읽어 주는 글이 초마다 바뀌면 방해가 된다
  $("waiting-text").textContent = "공고문을 찾고 답을 쓰는 중입니다. 보통 10초에서 30초쯤 걸립니다.";
  const timer = setInterval(() => $("waiting").style.setProperty("--seconds", `"${Math.round((Date.now() - start) / 1000)}초"`), 1000);
  try {
    const reply = await send("/api/ask", { question: text, state });
    if (mine !== turn) return;
    state = reply.state || state;
    showReply(reply);
  } catch (error) {
    showReply({ action: "error", text: error instanceof TypeError ? "서버에 닿지 않습니다. 서버가 켜져 있는지 확인해 주세요." : error.message });
    $("question").value = text;                                       // 다시 보낼 수 있게 돌려놓는다
  } finally {
    clearInterval(timer);
    $("waiting").style.removeProperty("--seconds");
    setBusy(false);
    showMemory();
    $("question").focus({ preventScroll: true });
  }
}

async function forget(kind, index, name) {
  if (busy) return;
  const place = [...$("memory").querySelectorAll("button")].indexOf(document.activeElement);
  try {
    state = (await send("/api/forget", { state, kind, index })).state;
    $("told").textContent = `${name} 지웠습니다.`;
  } catch (error) {
    showReply({ action: "error", text: "조건을 지우지 못했습니다. 다시 눌러 주세요." });
  }
  showMemory();
  const left = $("memory").querySelectorAll("button");
  (left[Math.min(Math.max(place, 0), left.length - 1)] || $("question")).focus();          // 누른 단추가 사라지므로 그 자리의 다음 것으로 옮겨 준다
}

let opened = 0;                                   // 늦게 온 앞의 쪽이 지금 연 쪽을 덮지 않게 한다

async function openSource(docId, page, name) {
  const mine = ++opened;
  $("source-title").textContent = `${name} ${page}쪽`;
  $("source-text").textContent = "읽는 중입니다.";
  $("source-links").replaceChildren();
  $("source").showModal();
  try {
    const found = await send(`/api/source/${encodeURIComponent(docId)}/${encodeURIComponent(page)}`);
    if (mine !== opened) return;
    $("source-text").textContent = found.found ? found.text + (found.truncated ? "\n\n(뒤가 길어 여기까지만 보입니다)" : "") : found.message;
    const link = (href, text) => {
      const a = make("a", text);
      a.href = href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      $("source-links").append(a);
    };
    if (found.pdf) link(`/pdf/${encodeURIComponent(found.doc_id)}#page=${Number(page)}`, "공고문 PDF에서 보기");
    if (/^https:\/\//.test(found.url)) link(found.url, "공고를 올린 곳");
  } catch (error) {
    if (mine === opened) $("source-text").textContent = "이 쪽을 읽지 못했습니다. 다시 눌러 주세요.";
  }
}

function reset() {
  if (busy) return;
  state = null;
  $("log").replaceChildren();
  $("empty").hidden = false;
  showMemory();
  $("question").value = "";
  $("question").focus();
}

$("form").addEventListener("submit", (event) => { event.preventDefault(); ask($("question").value); });
$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); ask($("question").value); }          // 한글을 짜 맞추는 중의 Enter는 보내지 않는다
});
$("reset").addEventListener("click", reset);
$("source-close").addEventListener("click", () => $("source").close());
for (const button of document.querySelectorAll(".example")) button.addEventListener("click", () => ask(button.textContent));
send("/api/info").then((info) => {
  labels = info.labels;
  limit = info.limit;
  const [y, m, d] = info.as_of.split("-").map(Number);
  $("as-of").textContent = `${y}년 ${m}월 ${d}일`;
  $("scope").textContent = `서울의 SH와 LH 공고 ${info.notices}개만 봅니다.` + (info.held ? ` 그 가운데 ${info.held}개는 평가용으로 떼어 두어 답하지 않습니다.` : "");
  showMemory();
}).catch(() => { $("as-of").textContent = "확인하지 못함"; });
