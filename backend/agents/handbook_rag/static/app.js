"use strict";
// El texto del modelo y del manual solo entra en la página como texto, nunca como HTML.

const HANDBOOK = "https://handbook.gitlab.com/";
const MAX_CHARS = 500;
const $ = (id) => document.getElementById(id);

let meta = null;
let pending = null; // AbortController de la pregunta en curso

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

const path = (source) => source.heading_path.replaceAll(" > ", " › ");
const role = () => meta.roles.find((r) => r.id === $("role").value);

function sourceLink(source, props, ...children) {
  if (!source.url.startsWith(HANDBOOK)) return el("span", props, ...children);
  return el(
    "a",
    { ...props, href: source.url, target: "_blank", rel: "noopener noreferrer" },
    ...children,
  );
}

// --- Respuesta ---------------------------------------------------------------------------

function answerText(segments, sources) {
  const box = el("div", { className: "answer" });
  // ** es negrita solo si hay un número par; el código no cuenta ni se toca
  const text = segments.filter((s) => s.kind === "text").map((s) => s.text).join("");
  const paired = (text.split("**").length - 1) % 2 === 0;
  let bold = false;
  const add = (node) => box.append(bold ? el("strong", {}, node) : node);
  for (const s of segments) {
    if (s.kind === "cite") {
      for (const n of s.ns) {
        const source = sources.find((x) => x.n === n);
        const link = sourceLink(source, { className: "cite", title: source.title }, String(n));
        link.setAttribute("aria-label", `Source ${n}: ${source.title}`);
        box.append(link);
      }
    } else if (s.kind === "code") {
      const code = el("code", {}, s.text);
      if (s.block) box.append(el("pre", {}, code));
      else add(code);
    } else if (paired) {
      s.text.split("**").forEach((part, i) => {
        if (i) bold = !bold;
        if (part) add(document.createTextNode(part));
      });
    } else {
      box.append(s.text);
    }
  }
  return box;
}

function citedSections(sources) {
  const list = el("ul", { className: "sources" });
  for (const s of sources.filter((x) => x.cited)) {
    const link = el("span", {}, sourceLink(s, {}, s.title), el("small", {}, path(s)));
    list.append(el("li", {}, el("span", { className: "cite" }, String(s.n)), link));
  }
  return el("aside", {}, el("h2", {}, "Cited sections"), list);
}

function heading(question, label, cached) {
  const line = el("p", { className: "meta" }, `Answered as ${label}`);
  if (cached) line.append(el("span", { className: "tag" }, "Cached"));
  return [el("h2", { className: "asked" }, question), line];
}

function showAnswer(question, label, data) {
  const head = heading(question, label, data.cached);
  if (data.refused) {
    $("result").replaceChildren(
      ...head,
      el("p", { className: "refusal" }, data.segments.map((s) => s.text).join("")),
      el(
        "p",
        { className: "hint" },
        "The answer may not exist in the handbook, or this role may not be able to see it. " +
          "The message is the same in both cases.",
      ),
    );
  } else {
    const main = el("div", {}, ...head, answerText(data.segments, data.sources));
    $("result").replaceChildren(
      el("div", { className: "grid" }, main, citedSections(data.sources)),
    );
  }
  if (data.sources.length) $("panel").replaceChildren(howFound(data));
}

// --- Cómo se encontró --------------------------------------------------------------------

const COLUMNS = ["#", "Section", "Meaning", "Keywords", "Score (RRF)", "In answer"];

function howFound({ sources, timings, cached, refused }) {
  // Los roles van a mano: en móvil las filas son grid y el navegador deja de verlas como tabla
  const cell = (tag, r, props, ...children) => {
    const node = el(tag, props, ...children);
    node.setAttribute("role", r);
    return node;
  };
  const row = (...cells) => cell("tr", "row", {}, ...cells);
  const body = el("tbody");
  for (const s of sources) {
    const number = (label, value) => {
      const td = cell("td", "cell", { className: "n" }, value);
      td.dataset.label = label;
      return td;
    };
    const tr = row(
      cell("td", "cell", {}, String(s.n)),
      cell("td", "cell", {}, s.title, el("small", {}, path(s))),
      number("Meaning", String(s.dense_rank ?? "–")),
      number("Keywords", String(s.lexical_rank ?? "–")),
      number("Score", s.score.toFixed(4)),
      cell("td", "cell", { className: "n" }, s.cited ? "Cited" : ""),
    );
    if (s.cited) tr.className = "cited";
    body.append(tr);
  }
  const head = COLUMNS.map((c, i) =>
    cell("th", "columnheader", { scope: "col", className: i > 1 ? "n" : "" }, c),
  );
  const time = (label, s) => el("span", {}, `${label} `, el("b", {}, `${s.toFixed(2)} s`));
  const times = el(
    "div",
    { className: "times" },
    time("Question embedding", timings.embed_s),
    time("Search", timings.search_s),
    time("Generation", timings.generation_s),
  );
  if (cached) times.append(el("span", {}, "from the original run"));
  return el(
    "details",
    { open: !refused },
    el("summary", {}, "How this was found"),
    el(
      "p",
      {},
      "These are the excerpts the model read. Two searches rank the sections this role can " +
        "see, one by meaning and one by keywords, and their positions are merged into a " +
        "single score.",
    ),
    el(
      "p",
      {},
      "The keyword search requires all significant words of the question, so it often finds " +
        "nothing. A dash means the excerpt was not among that search's top 50, not that it " +
        "is missing from the index.",
    ),
    cell("table", "table", {}, el("thead", {}, row(...head)), body),
    times,
    el(
      "p",
      {},
      "Reranking (C5) and question splitting (C6) were evaluated too; neither showed a " +
        "measurable improvement in answers.",
    ),
  );
}

// --- Estados -----------------------------------------------------------------------------

function clear() {
  pending?.abort();
  pending = null;
  $("submit").removeAttribute("aria-disabled");
  $("result").replaceChildren();
  $("panel").replaceChildren();
}

function showExamples() {
  clear();
  $("examples").hidden = false;
  $("again").hidden = true;
}

function showMessage(title, text) {
  $("result").replaceChildren(
    el("div", { className: "error" }, el("b", {}, title), el("p", {}, text)),
  );
}

const showUnavailable = () =>
  showMessage("The service is temporarily unavailable.", "Please try again.");

function showRole() {
  const groups = role().groups;
  $("shelf").replaceChildren(
    ...meta.groups.map((g) => {
      const on = groups.includes(g.id);
      const item = el("li", { className: on ? "on" : "off" }, g.label);
      if (!on) item.append(el("span", { className: "sr" }, " (not searched)"));
      return item;
    }),
  );
}

async function ask() {
  if (pending) return;
  const question = $("question").value.trim();
  if (!question) return $("question").focus();
  if (!meta && !(await loadMeta())) return;
  const label = role().label;
  clear();
  $("examples").hidden = true;
  $("again").hidden = false;
  if ([...question].length > MAX_CHARS) {
    showMessage(
      "That question is too long.",
      `It has ${[...question].length} characters and the limit is ${MAX_CHARS}.`,
    );
    return;
  }
  const mine = (pending = new AbortController());
  $("submit").setAttribute("aria-disabled", "true"); // sin disabled: no se pierde el foco
  $("result").replaceChildren(
    el("h2", { className: "asked" }, question),
    el("p", { className: "thinking" }, "Thinking…"),
    el("p", { className: "hint" }, "The first answer can take longer while the model loads."),
  );
  try {
    const response = await fetch("api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, role: $("role").value }),
      signal: mine.signal,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (pending === mine) showAnswer(question, label, data);
  } catch {
    // si se cambió de rol, esta pregunta ya no es la de la pantalla
    if (pending === mine) {
      $("panel").replaceChildren();
      showUnavailable();
    }
  } finally {
    if (pending === mine) {
      pending = null;
      $("submit").removeAttribute("aria-disabled");
    }
  }
}

async function loadMeta() {
  try {
    const response = await fetch("api/meta");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    meta = await response.json();
  } catch {
    showUnavailable();
    return false;
  }
  $("role").replaceChildren(
    ...meta.roles.map((r) => el("option", { value: r.id }, r.label)),
  );
  showRole();
  $("example-list").replaceChildren(
    ...meta.examples.map((x) => {
      const button = el("button", { type: "button", className: "link" }, x.question);
      button.addEventListener("click", () => {
        $("question").value = x.question;
        $("role").value = x.role;
        showRole();
        ask();
        $("result").focus(); // el botón pulsado desaparece
      });
      const label = meta.roles.find((r) => r.id === x.role).label;
      return el("li", {}, button, el("span", {}, `as ${label}`));
    }),
  );
  if (meta.index) {
    const date = new Date(meta.index.indexed_at).toLocaleDateString("en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    });
    $("index").textContent = `Index ${meta.index.commit.slice(0, 7)}, ${date}. `;
  }
  return true;
}

$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  ask();
});
$("question").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  ask();
});
$("role").addEventListener("change", () => {
  showRole();
  showExamples();
});
$("again").addEventListener("click", () => {
  showExamples();
  $("question").focus();
});
loadMeta().then((ok) => ok && showExamples());
