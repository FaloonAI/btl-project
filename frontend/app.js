let currentChatId = null;

const THEME_KEY = "btlTheme";
const themeToggle = document.querySelector("#themeToggle");
const themeColorMeta = document.querySelector('meta[name="theme-color"]');
const statusEl = document.querySelector("#status");
const simpleEl = document.querySelector("#simple");
const detailsEl = document.querySelector("#details");
const chatsEl = document.querySelector("#chats");
const deleteChatButton = document.querySelector("#deleteChatButton");
const clearDataButton = document.querySelector("#clearDataButton");
const clearCacheButton = document.querySelector("#clearCacheButton");
const selfPickerEl = document.querySelector("#selfPicker");
const llmButton = document.querySelector("#llmButton");
const llmRefreshButton = document.querySelector("#llmRefreshButton");
const llmPreviewButton = document.querySelector("#llmPreviewButton");
const exportMarkdownButton = document.querySelector("#exportMarkdownButton");
const exportHtmlButton = document.querySelector("#exportHtmlButton");
const includePreviewTextEl = document.querySelector("#includePreviewText");
const includeAnnotationsEl = document.querySelector("#includeAnnotations");
const llmEl = document.querySelector("#llm");
const llmSettingsEl = document.querySelector("#llmSettings");
const cacheStatusEl = document.querySelector("#cacheStatus");
const llmSettingsForm = document.querySelector("#llmSettingsForm");
const cacheSettingsForm = document.querySelector("#cacheSettingsForm");
const annotationForm = document.querySelector("#annotationForm");
const annotationSubmitButton = document.querySelector("#annotationSubmitButton");
const annotationCancelButton = document.querySelector("#annotationCancelButton");
const annotationsEl = document.querySelector("#annotations");
const profileButton = document.querySelector("#profileButton");
const profileLlmButton = document.querySelector("#profileLlmButton");
const profileEl = document.querySelector("#profile");
const profileLlmEl = document.querySelector("#profileLlm");
const appDialog = document.querySelector("#appDialog");
const dialogTitle = document.querySelector("#dialogTitle");
const dialogText = document.querySelector("#dialogText");
const dialogActions = document.querySelector("#dialogActions");
const tabButtons = document.querySelectorAll(".tab-button");
const tabPanels = document.querySelectorAll(".tab-panel");
let currentParticipants = [];
let selfIdentifier = null;
let currentMetrics = null;
let currentAnnotations = [];
let llmSettings = null;
const ETHICS_NOTICE_KEY = "btlEthicsNoticeAccepted";

function applyTheme(theme) {
  const isDark = theme === "dark";
  document.documentElement.dataset.theme = isDark ? "dark" : "light";
  themeToggle.textContent = isDark ? "Светлая тема" : "Тёмная тема";
  themeToggle.setAttribute("aria-pressed", String(isDark));
  if (themeColorMeta) themeColorMeta.setAttribute("content", isDark ? "#0b1020" : "#f5f7fb");
}

function initialTheme() {
  if (document.documentElement.dataset.theme) return document.documentElement.dataset.theme;
  const stored = localStorage.getItem(THEME_KEY);
  if (stored === "dark" || stored === "light") return stored;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

applyTheme(initialTheme());

function escapeHtml(value) {
  return String(value ?? "-").replace(/[&<>"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[char]);
}

function askDialog(title, text, actions) {
  return new Promise((resolve) => {
    dialogTitle.textContent = title;
    dialogText.textContent = text;
    dialogActions.innerHTML = actions.map((action) => `<button value="${escapeHtml(action.value)}" class="${action.danger ? "danger" : "secondary"}">${escapeHtml(action.label)}</button>`).join("");
    const onClose = () => {
      appDialog.removeEventListener("close", onClose);
      resolve(appDialog.returnValue || null);
    };
    appDialog.addEventListener("close", onClose);
    appDialog.showModal();
  });
}

function llmUnavailableReason() {
  if (!llmSettings) return "LLM-настройки ещё не загружены.";
  if (!llmSettings.api_key_configured) return "LLM_API_KEY не задан в .env.";
  if (!llmSettings.model_allowed) return "Текущая модель не входит в allowed_llm_models в config.json.";
  return null;
}

function updateLlmButtons() {
  const reason = llmUnavailableReason();
  const disabled = Boolean(reason);
  [llmButton, llmRefreshButton, profileLlmButton].forEach((button) => {
    button.disabled = disabled;
    button.title = reason || "";
  });
}

function activateTab(tab) {
  tabButtons.forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
  tabPanels.forEach((panel) => panel.classList.toggle("active", panel.dataset.panel === tab));
}

async function ensureEthicsNoticeAccepted() {
  if (localStorage.getItem(ETHICS_NOTICE_KEY) === "true") return true;
  const accepted = await askDialog(
    "Перед загрузкой",
    "Вы загружаете личную переписку, где есть сообщения другого человека. Приложение считает статистику текста локально, но метрики не являются оценкой человека или отношений. LLM-запросы запускаются только по кнопке и получают анонимизированную облегчённую версию.",
    [
      { value: "accept", label: "Понимаю, продолжить" },
      { value: "cancel", label: "Отменить" },
    ],
  );
  if (accepted === "accept") {
    localStorage.setItem(ETHICS_NOTICE_KEY, "true");
    return true;
  }
  return false;
}

function minutes(value) {
  if (value === null || value === undefined) return "н/д";
  if (value < 60) return `${value} мин`;
  return `${Math.round((value / 60) * 10) / 10} ч`;
}

function percent(value) {
  if (value === null || value === undefined) return "н/д";
  return `${Math.round(value * 100)}%`;
}

function daysFromSeconds(value) {
  return `${Math.round((value / 86400) * 10) / 10} дн.`;
}

function rows(items) {
  return `<div class="metric-list">${items.map(([label, value]) => `
    <div class="metric-row"><span class="metric-label">${escapeHtml(label)}</span><span class="metric-value">${escapeHtml(value)}</span></div>
  `).join("")}</div>`;
}

function card(title, items, wide = false) {
  return `<section class="metric-card ${wide ? "wide-card" : ""}"><h3>${escapeHtml(title)}</h3>${rows(items)}</section>`;
}

function customCard(title, content, wide = false) {
  return `<section class="metric-card ${wide ? "wide-card" : ""}"><h3>${escapeHtml(title)}</h3>${content}</section>`;
}

function profileStat(label, value) {
  return `<div class="profile-stat"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
}

function topEntries(object, limit = 6) {
  return Object.entries(object || {}).sort((a, b) => b[1] - a[1]).slice(0, limit);
}

function renderHeatmap(heatmap) {
  const values = Object.values(heatmap || {});
  const max = Math.max(1, ...values);
  const hours = `<div class="heatmap-hours"><span></span>${Array.from({ length: 24 }, (_, hour) => `<span class="heatmap-hour">${hour}</span>`).join("")}</div>`;
  const rows = Array.from({ length: 7 }, (_, day) => `<div class="heatmap-row"><span class="heatmap-day">${weekdayName(day)}</span>${Array.from({ length: 24 }, (_, hour) => {
    const value = heatmap?.[`${day}-${hour}`] || 0;
    return `<span class="heat-cell" title="${weekdayName(day)} ${hour}:00 · ${value}" style="--level:${value / max}"></span>`;
  }).join("")}</div>`).join("");
  return `<div class="heatmap-wrap" aria-label="Активность по дням недели и часам">${hours}${rows}</div>`;
}

function renderBars(entries) {
  const max = Math.max(1, ...entries.map(([, value]) => value));
  return `<div class="bar-list">${entries.map(([label, value]) => `
    <div class="bar-row"><span class="metric-label">${escapeHtml(label)}</span><span class="bar-track"><span class="bar-fill" style="--width:${Math.round(value / max * 100)}%"></span></span><span class="metric-value">${escapeHtml(value)}</span></div>
  `).join("")}</div>`;
}

function renderTimeline(metrics, annotations = currentAnnotations) {
  const months = Object.entries(metrics.activity?.by_month || {}).sort(([a], [b]) => a.localeCompare(b));
  const maxMonth = Math.max(1, ...months.map(([, value]) => value));
  const monthBars = months.map(([month, value]) => `
    <div class="timeline-month" title="${escapeHtml(month)} · ${value} сообщений">
      <span class="timeline-bar" style="--height:${Math.max(4, Math.round(value / maxMonth * 120))}px"></span>
      <span class="timeline-label">${escapeHtml(month)}</span>
    </div>
  `).join("");
  const pauses = (metrics.pauses?.top || []).slice(0, 4).map((pause) => `
    <div class="timeline-item"><strong>${pause.hours} ч</strong><br>${new Date(pause.from).toLocaleDateString()} → ${new Date(pause.to).toLocaleDateString()}<br>Возобновил(а): ${escapeHtml(pause.resumed_by)}</div>
  `).join("") || `<div class="timeline-item">Долгих пауз по текущему порогу не найдено.</div>`;
  const annotationItems = annotations.slice(0, 4).map((item) => `
    <div class="timeline-item"><strong>${escapeHtml(item.label)}</strong><br>${escapeHtml(item.date_from)} → ${escapeHtml(item.date_to)}<br>${escapeHtml(item.comment || "Без комментария")}</div>
  `).join("") || `<div class="timeline-item">Аннотации пока не добавлены.</div>`;
  return `<div class="timeline">
    <div class="timeline-months">${monthBars}</div>
    <div class="timeline-lists">
      <div><h3>Самые длинные паузы</h3><div class="timeline-list">${pauses}</div></div>
      <div><h3>Аннотации</h3><div class="timeline-list">${annotationItems}</div></div>
    </div>
  </div>`;
}

function showMetrics(metrics) {
  currentMetrics = metrics;
  simpleEl.classList.remove("empty-state");
  detailsEl.classList.remove("empty-state");
  simpleEl.innerHTML = metrics.simple.map((item) => `<p>${escapeHtml(item)}</p>`).join("");

  const participants = metrics.participants || Object.keys(metrics.balance || {});
  const balanceCards = participants.map((name) => {
    const item = metrics.balance[name] || {};
    return card(`Участие: ${name}`, [
      ["Сообщений", item.messages],
      ["Доля", percent(item.share)],
      ["Средняя длина", `${item.avg_length ?? 0} симв.`],
      ["Медианная длина", `${item.median_length ?? 0} симв.`],
      ["Максимальная длина", `${item.max_length ?? 0} симв.`],
      ["Доля медиа", percent(item.media_share)],
      ["Доля с реакциями", percent(item.reaction_share)],
    ]);
  }).join("");

  const responseCards = participants.map((name) => {
    const item = metrics.responses[name] || {};
    return card(`Ответы: ${name}`, [
      ["Среднее", minutes(item.avg_minutes)],
      ["Медиана", minutes(item.median_minutes)],
      ["90-й перцентиль", minutes(item.p90_minutes)],
      ["95-й перцентиль", minutes(item.p95_minutes)],
      ["Медиана без ночи", minutes(item.median_no_night_minutes)],
    ]);
  }).join("");

  const longestPauses = (metrics.pauses?.top || []).slice(0, 5).map((pause) => [
    `${new Date(pause.from).toLocaleDateString()} → ${new Date(pause.to).toLocaleDateString()}`,
    `${pause.hours} ч, возобновил(а): ${pause.resumed_by}`,
  ]);

  const activityRows = [
    ["Всего сообщений", metrics.messages_total],
    ["Динамика", metrics.activity?.trend],
    ["Дней подряд с сообщениями", metrics.streaks?.active_days],
    ["Дней подряд без сообщений", metrics.streaks?.inactive_days],
  ];

  const periodRows = participants.flatMap((name) => [
    [`${name}: первая треть`, percent(metrics.periods?.first_third?.shares?.[name])],
    [`${name}: последняя треть`, percent(metrics.periods?.last_third?.shares?.[name])],
    [`${name}: изменение доли`, `${Math.round((metrics.periods?.delta?.shares?.[name] || 0) * 100)} п.п.`],
  ]);
  periodRows.unshift(["Средняя длина в первой трети", `${metrics.periods?.first_third?.avg_length ?? 0} симв.`]);
  periodRows.unshift(["Средняя длина в последней трети", `${metrics.periods?.last_third?.avg_length ?? 0} симв.`]);
  periodRows.unshift(["Изменение средней длины", `${metrics.periods?.delta?.avg_length ?? 0} симв.`]);

  const mediaRows = topEntries(metrics.media).map(([key, value]) => [key, value]);
  const mediaSenderRows = topEntries(metrics.media_by_sender).map(([key, value]) => [key, value]);
  const reactionRows = topEntries(metrics.reactions).map(([key, value]) => [key, value]);
  const monthRows = topEntries(metrics.activity?.by_month, 8).map(([key, value]) => [key, `${value} сообщений`]);
  const weekEntries = topEntries(metrics.activity?.by_week, 12).sort((a, b) => a[0].localeCompare(b[0]));
  const lengthRows = participants.flatMap((name) => Object.entries(metrics.balance?.[name]?.length_distribution || {}).map(([bucket, value]) => [`${name}: ${bucket}`, value]));

  detailsEl.innerHTML = [
    customCard("Хронология переписки", renderTimeline(metrics), true).replace("metric-card", "metric-card timeline-card"),
    balanceCards,
    responseCards,
    card("Активность", activityRows),
    customCard("Heatmap по часам", renderHeatmap(metrics.activity?.heatmap), true),
    customCard("Активные недели", renderBars(weekEntries), true),
    card("Паузы", longestPauses.length ? longestPauses : [["Долгие паузы", "не найдены"]]),
    card("Первая и последняя треть", periodRows, true),
    card("Распределение длины", lengthRows, true),
    card("Медиа", mediaRows.length ? mediaRows : [["Медиа", "нет данных"]]),
    card("Медиа по участникам", mediaSenderRows.length ? mediaSenderRows : [["Медиа", "нет данных"]]),
    card("Реакции", reactionRows.length ? reactionRows : [["Реакции", "нет данных"]]),
    card("Месяцы с наибольшей активностью", monthRows.length ? monthRows : [["Активность", "нет данных"]], true),
  ].join("");
  llmButton.hidden = !currentChatId;
  llmRefreshButton.hidden = !currentChatId;
  llmPreviewButton.hidden = !currentChatId;
  exportMarkdownButton.hidden = !currentChatId;
  exportHtmlButton.hidden = !currentChatId;
  updateLlmButtons();
}

function renderSelfPicker(participants = currentParticipants) {
  currentParticipants = participants || [];
  if (!currentParticipants.length) {
    selfPickerEl.textContent = selfIdentifier ? `Сейчас выбрано: ${selfIdentifier}` : "Появится после загрузки чата.";
    return;
  }
  selfPickerEl.innerHTML = currentParticipants.map((name) => `
    <button data-self="${escapeHtml(name)}" class="${name === selfIdentifier ? "active" : ""}">
      ${escapeHtml(name)}${name === selfIdentifier ? " · выбрано" : ""}
    </button>
  `).join("");
}

function renderAnnotations(items) {
  if (!currentChatId) {
    annotationsEl.classList.add("empty-state");
    annotationsEl.textContent = "Выберите чат, чтобы добавить заметки к периодам.";
    return;
  }
  if (!items.length) {
    annotationsEl.classList.add("empty-state");
    annotationsEl.textContent = "Для этого чата пока нет аннотаций.";
    return;
  }
  annotationsEl.classList.remove("empty-state");
  annotationsEl.innerHTML = items.map((item) => `
    <article class="annotation-item">
      <div><strong>${escapeHtml(item.label)}</strong> <span class="muted">${escapeHtml(item.date_from)} → ${escapeHtml(item.date_to)}</span><p>${escapeHtml(item.comment || "Без комментария")}</p></div>
      <div class="annotation-actions">
        <button data-annotation-edit="${item.id}" aria-label="Изменить аннотацию">Изменить</button>
        <button data-annotation-delete="${item.id}" aria-label="Удалить аннотацию">Удалить</button>
      </div>
    </article>
  `).join("");
}

function resetAnnotationForm() {
  annotationForm.reset();
  annotationForm.elements.annotation_id.value = "";
  annotationSubmitButton.textContent = "Добавить заметку";
  annotationCancelButton.hidden = true;
}

function editAnnotation(item) {
  annotationForm.elements.annotation_id.value = item.id;
  annotationForm.elements.date_from.value = item.date_from;
  annotationForm.elements.date_to.value = item.date_to;
  annotationForm.elements.label.value = item.label;
  annotationForm.elements.comment.value = item.comment || "";
  annotationSubmitButton.textContent = "Сохранить заметку";
  annotationCancelButton.hidden = false;
  annotationForm.scrollIntoView({ behavior: "smooth", block: "center" });
}

function resetAnalysisState(message = "Загрузите файл или выберите чат из истории.") {
  currentChatId = null;
  currentParticipants = [];
  currentMetrics = null;
  currentAnnotations = [];
  selfIdentifier = null;
  statusEl.textContent = message;
  simpleEl.className = "simple empty-state";
  simpleEl.textContent = "После загрузки здесь появятся 4–6 наблюдений простым языком.";
  detailsEl.className = "details empty-state";
  detailsEl.textContent = "Подробные показатели появятся после анализа.";
  llmButton.hidden = true;
  llmRefreshButton.hidden = true;
  llmPreviewButton.hidden = true;
  exportMarkdownButton.hidden = true;
  exportHtmlButton.hidden = true;
  llmEl.hidden = true;
  deleteChatButton.hidden = true;
  renderSelfPicker([]);
  renderAnnotations([]);
  updateLlmButtons();
}

async function loadAnnotations() {
  if (!currentChatId) {
    currentAnnotations = [];
    renderAnnotations([]);
    return;
  }
  const response = await fetch(`/api/chats/${currentChatId}/annotations`);
  currentAnnotations = await response.json();
  renderAnnotations(currentAnnotations);
  if (currentMetrics) showMetrics(currentMetrics);
}

async function loadChats() {
  const response = await fetch("/api/chats");
  const chats = await response.json();
  if (!chats.length) {
    chatsEl.textContent = "Пока пусто";
    return;
  }
  chatsEl.innerHTML = chats.map((chat) => `
    <button data-id="${chat.id}" class="${String(chat.id) === String(currentChatId) ? "active" : ""}">
      <strong>${escapeHtml(chat.title)}</strong><br>
      <span class="muted">${chat.messages_count} сообщений · ${escapeHtml(chat.date_from.slice(0, 10))}–${escapeHtml(chat.date_to.slice(0, 10))}</span>
    </button>
  `).join("");
  deleteChatButton.hidden = !currentChatId;
}

async function loadSettings() {
  const response = await fetch("/api/settings");
  const data = await response.json();
  selfIdentifier = data.self_identifier;
  renderSelfPicker();
}

function weekdayName(index) {
  return ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][Number(index)] || index;
}

async function loadProfile() {
  const response = await fetch("/api/profile");
  const data = await response.json();
  if (!data.ready) {
    profileEl.classList.add("muted");
    profileEl.textContent = data.message;
    return;
  }
  const profile = data.profile;
  const hours = (profile.top_hours || []).map(([hour, count]) => `${hour}:00 (${count})`).join(", ") || "нет данных";
  const weekdays = (profile.top_weekdays || []).map(([day, count]) => `${weekdayName(day)} (${count})`).join(", ") || "нет данных";
  const words = (profile.frequent_words || []).slice(0, 10).map(([word, count]) => `<span title="${escapeHtml(count)} раз">${escapeHtml(word)}</span>`).join("") || "<em>нет данных</em>";
  const media = topEntries(profile.media || {}, 6).map(([type, count]) => `<span>${escapeHtml(type)} · ${escapeHtml(count)}</span>`).join("") || "<em>нет данных</em>";
  profileEl.classList.remove("muted");
  profileEl.innerHTML = `<div class="profile-grid">
    <section class="profile-card hero-card">
      <p class="eyebrow">${data.cached ? "из кэша" : "пересчитано"}</p>
      <h3>${escapeHtml(data.self_identifier)}</h3>
      <div class="profile-stats">
        ${profileStat("Сообщений", profile.messages_total)}
        ${profileStat("Чатов", profile.chats_count)}
        ${profileStat("Эмодзи на 100", profile.emoji_per_100_messages)}
      </div>
    </section>
    <section class="profile-card">
      <h3>Стиль сообщений</h3>
      ${rows([
        ["Средняя длина", `${profile.avg_length} симв.`],
        ["Медианная длина", `${profile.median_length} симв.`],
        ["Типичный ответ", profile.typical_response_minutes === null ? "н/д" : minutes(profile.typical_response_minutes)],
        ["Доля инициации", profile.initiation_share === null ? "н/д" : percent(profile.initiation_share)],
      ])}
    </section>
    <section class="profile-card">
      <h3>Активность</h3>
      ${rows([["Часы", hours], ["Дни", weekdays]])}
    </section>
    <section class="profile-card">
      <h3>Частые слова</h3>
      <div class="profile-tags">${words}</div>
    </section>
    <section class="profile-card">
      <h3>Медиа</h3>
      <div class="profile-tags media-tags">${media}</div>
    </section>
    <section class="profile-card wide-profile-card">
      <h3>Пометки</h3>
      <p>${escapeHtml((profile.notes || []).join(" ") || "Нет дополнительных пометок.")}</p>
    </section>
  </div>`;
}

async function loadLlmSettings() {
  const response = await fetch("/api/llm/settings");
  const data = await response.json();
  llmSettings = data;
  llmSettingsForm.elements.provider.value = data.provider;
  llmSettingsForm.elements.base_url.value = data.base_url;
  llmSettingsForm.elements.model.innerHTML = (data.allowed_models || []).map((model) => `<option value="${escapeHtml(model)}">${escapeHtml(model)}</option>`).join("");
  llmSettingsForm.elements.model.value = data.model;
  llmSettingsForm.elements.api_key.value = "";
  const reason = llmUnavailableReason();
  llmSettingsEl.innerHTML = rows([
    ["Provider", data.provider],
    ["Модель", data.model],
    ["Ключ", data.api_key_configured ? "задан" : "не задан"],
    ["Модель разрешена", data.model_allowed ? "да" : "нет"],
    ["Лимит сообщений", data.context_message_limit],
    ["Max tokens", data.max_tokens],
    ["Статус", reason || "готово"],
  ]);
  updateLlmButtons();
}

async function loadCacheStatus() {
  const response = await fetch("/api/cache");
  const data = await response.json();
  if (!response.ok) {
    cacheStatusEl.textContent = data.detail || "Не удалось загрузить статус кэша.";
    return;
  }
  cacheStatusEl.classList.remove("muted");
  cacheSettingsForm.elements.cache_ttl_seconds.value = data.ttl_seconds;
  cacheStatusEl.innerHTML = rows([
    ["Записей", data.entries],
    ["TTL", daysFromSeconds(data.ttl_seconds)],
    ["Последнее обновление", data.latest_computed_at ? new Date(data.latest_computed_at).toLocaleString() : "нет данных"],
  ]);
}

document.querySelector("#uploadForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!(await ensureEthicsNoticeAccepted())) {
    statusEl.textContent = "Загрузка отменена.";
    return;
  }
  statusEl.textContent = "Читаю архив...";
  const body = new FormData(event.target);
  const response = await fetch("/api/chats/import", { method: "POST", body });
  const data = await response.json();
  if (data.duplicate) {
    const action = await askDialog("Похожий чат уже есть", data.message, [
      { value: "merge", label: "Объединить" },
      { value: "separate", label: "Сохранить отдельно" },
      { value: "cancel", label: "Отменить" },
    ]);
    if (!action || action === "cancel") {
      statusEl.textContent = "Повторная загрузка отменена. Тихое дублирование не выполнено.";
      return;
    }
    const retry = await fetch(`/api/chats/import?duplicate_action=${action}`, { method: "POST", body });
    const retryData = await retry.json();
    if (!retry.ok) {
      statusEl.textContent = retryData.detail || "Не удалось сохранить отдельную версию";
      return;
    }
  currentChatId = retryData.chat_id;
    currentParticipants = retryData.participants || [];
    selfIdentifier = retryData.self_identifier;
    llmEl.hidden = true;
    statusEl.textContent = retryData.warning || (action === "merge" ? `Чат объединён. Добавлено: ${retryData.inserted ?? "н/д"}. Всего: ${retryData.messages_count ?? "н/д"}.` : "Чат сохранён как отдельная версия.");
    deleteChatButton.hidden = false;
    renderSelfPicker();
  showMetrics(retryData.metrics);
    await loadAnnotations();
    await loadChats();
    return;
  }
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось загрузить файл";
    return;
  }
  currentChatId = data.chat_id;
  currentParticipants = data.participants || [];
  selfIdentifier = data.self_identifier;
  llmEl.hidden = true;
  statusEl.textContent = data.warning;
  deleteChatButton.hidden = false;
  renderSelfPicker();
  showMetrics(data.metrics);
  await loadAnnotations();
  await loadChats();
});

chatsEl.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-id]");
  if (!button) return;
  currentChatId = button.dataset.id;
  llmEl.hidden = true;
  deleteChatButton.hidden = false;
  statusEl.textContent = "Метрики загружены из локального кэша или пересчитаны по сообщениям.";
  await loadChats();
  const response = await fetch(`/api/chats/${currentChatId}/analysis`);
  const data = await response.json();
  currentParticipants = data.participants || [];
  selfIdentifier = data.self_identifier;
  renderSelfPicker();
  showMetrics(data.metrics);
  await loadAnnotations();
});

deleteChatButton.addEventListener("click", async () => {
  if (!currentChatId) return;
  const confirmed = await askDialog("Удалить чат", "Удалить выбранный чат со всеми сообщениями, метриками, LLM-сводками, аннотациями и кэшем?", [
    { value: "delete", label: "Удалить", danger: true },
    { value: "cancel", label: "Отменить" },
  ]);
  if (confirmed !== "delete") return;
  const deletingChatId = currentChatId;
  const response = await fetch(`/api/chats/${deletingChatId}`, { method: "DELETE" });
  if (!response.ok) {
    const data = await response.json();
    statusEl.textContent = data.detail || "Не удалось удалить чат";
    return;
  }
  resetAnalysisState("Чат удалён вместе со связанными данными.");
  await loadChats();
  await loadProfile();
});

clearDataButton.addEventListener("click", async () => {
  const confirmed = await askDialog("Удалить все данные", "Будут удалены все чаты, сообщения, метрики, LLM-сводки, аннотации, кэш и настройки пользователя. Продолжить?", [
    { value: "delete", label: "Удалить всё", danger: true },
    { value: "cancel", label: "Отменить" },
  ]);
  if (confirmed !== "delete") return;
  const response = await fetch("/api/data", { method: "DELETE" });
  if (!response.ok) {
    const data = await response.json();
    statusEl.textContent = data.detail || "Не удалось удалить данные";
    return;
  }
  resetAnalysisState("Все локальные данные удалены.");
  chatsEl.textContent = "Пока пусто";
  profileEl.classList.add("muted");
  profileEl.textContent = "Выберите себя, чтобы построить портрет.";
  profileLlmEl.hidden = true;
  await loadSettings();
  await loadProfile();
  await loadCacheStatus();
});

clearCacheButton.addEventListener("click", async () => {
  const confirmed = await askDialog("Очистить кэш", "Удалить локальный кэш метрик, LLM-сводок и портрета? Чаты, сообщения и аннотации останутся.", [
    { value: "delete", label: "Очистить", danger: true },
    { value: "cancel", label: "Отменить" },
  ]);
  if (confirmed !== "delete") return;
  const response = await fetch("/api/cache", { method: "DELETE" });
  const data = await response.json();
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось очистить кэш";
    return;
  }
  statusEl.textContent = `Кэш очищен. Удалено записей: ${data.deleted}.`;
  await loadCacheStatus();
});

llmSettingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(llmSettingsForm).entries());
  const response = await fetch("/api/llm/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось сохранить LLM-настройки";
    return;
  }
  statusEl.textContent = "LLM-настройки сохранены. Кэш LLM очищен.";
  await loadLlmSettings();
});

cacheSettingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(cacheSettingsForm).entries());
  payload.cache_ttl_seconds = Number(payload.cache_ttl_seconds);
  const response = await fetch("/api/cache/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось сохранить TTL кэша";
    return;
  }
  statusEl.textContent = `TTL кэша сохранён: ${data.cache_ttl_seconds} сек.`;
  await loadCacheStatus();
});

annotationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!currentChatId) {
    statusEl.textContent = "Сначала выберите или загрузите чат.";
    return;
  }
  const payload = Object.fromEntries(new FormData(annotationForm).entries());
  const annotationId = payload.annotation_id;
  delete payload.annotation_id;
  const response = await fetch(annotationId ? `/api/chats/${currentChatId}/annotations/${annotationId}` : `/api/chats/${currentChatId}/annotations`, {
    method: annotationId ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось добавить аннотацию";
    return;
  }
  resetAnnotationForm();
  statusEl.textContent = annotationId ? "Аннотация обновлена." : "Аннотация добавлена.";
  await loadAnnotations();
});

annotationsEl.addEventListener("click", async (event) => {
  const editButton = event.target.closest("button[data-annotation-edit]");
  if (editButton) {
    const item = currentAnnotations.find((annotation) => String(annotation.id) === String(editButton.dataset.annotationEdit));
    if (item) editAnnotation(item);
    return;
  }
  const button = event.target.closest("button[data-annotation-delete]");
  if (!button || !currentChatId) return;
  await fetch(`/api/chats/${currentChatId}/annotations/${button.dataset.annotationDelete}`, { method: "DELETE" });
  statusEl.textContent = "Аннотация удалена.";
  await loadAnnotations();
});

annotationCancelButton.addEventListener("click", resetAnnotationForm);

selfPickerEl.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-self]");
  if (!button) return;
  const value = button.dataset.self;
  const response = await fetch("/api/settings/self", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ self_identifier: value }),
  });
  const data = await response.json();
  if (!response.ok) {
    statusEl.textContent = data.detail || "Не удалось сохранить настройку";
    return;
  }
  selfIdentifier = data.self_identifier;
  statusEl.textContent = `Сохранено: ваши сообщения будут определяться как ${selfIdentifier}.`;
  renderSelfPicker();
  await loadProfile();
});

profileButton.addEventListener("click", loadProfile);

tabButtons.forEach((button) => {
  button.addEventListener("click", () => activateTab(button.dataset.tab));
});

themeToggle.addEventListener("click", () => {
  const nextTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem(THEME_KEY, nextTheme);
  applyTheme(nextTheme);
});

profileLlmButton.addEventListener("click", async () => {
  const reason = llmUnavailableReason();
  if (reason) {
    profileLlmEl.hidden = false;
    profileLlmEl.textContent = reason;
    return;
  }
  profileLlmEl.hidden = false;
  profileLlmEl.textContent = "Готовлю LLM-интерпретацию цифрового портрета...";
  const response = await fetch("/api/profile/llm", { method: "POST" });
  const data = await response.json();
  profileLlmEl.textContent = response.ok ? `${data.cached ? "Из кэша.\n\n" : ""}${data.summary}` : data.detail;
});

async function runLlm(refresh = false) {
  const reason = llmUnavailableReason();
  if (reason) {
    llmEl.hidden = false;
    llmEl.textContent = reason;
    return;
  }
  llmEl.hidden = false;
  llmEl.textContent = "Отправляю анонимизированную облегчённую версию в LLM...";
  const params = new URLSearchParams();
  if (refresh) params.set("refresh", "true");
  if (includeAnnotationsEl.checked) params.set("include_annotations", "true");
  const query = params.toString() ? `?${params.toString()}` : "";
  const response = await fetch(`/api/chats/${currentChatId}/llm${query}`, { method: "POST" });
  const data = await response.json();
  const contextNote = data.context_truncated ? `Контекст был обрезан: использовано ${data.context_messages_used} из ${data.messages_total} сообщений.\n\n` : "";
  llmEl.textContent = response.ok ? `${data.cached ? "Из кэша.\n\n" : ""}${contextNote}${data.summary}` : data.detail;
}

async function previewLlmPayload() {
  if (!currentChatId) return;
  const params = new URLSearchParams();
  if (includeAnnotationsEl.checked) params.set("include_annotations", "true");
  if (includePreviewTextEl.checked) params.set("include_text", "true");
  const query = params.toString() ? `?${params.toString()}` : "";
  const response = await fetch(`/api/chats/${currentChatId}/llm/payload${query}`);
  const data = await response.json();
  llmEl.hidden = false;
  const textNote = data.text_included ? "Preview содержит текст сообщений.\n\n" : "Текст сообщений скрыт в preview. Для проверки полного payload включите “Текст в preview”.\n\n";
  llmEl.textContent = response.ok ? `${textNote}${data.context_truncated ? `Контекст будет обрезан: ${data.context_messages_used} из ${data.messages_total} сообщений.\n\n` : ""}${data.payload}` : data.detail;
}

llmButton.addEventListener("click", () => runLlm(false));
llmRefreshButton.addEventListener("click", () => runLlm(true));
llmPreviewButton.addEventListener("click", previewLlmPayload);
exportMarkdownButton.addEventListener("click", () => {
  if (!currentChatId) return;
  window.location.href = `/api/chats/${currentChatId}/export.md`;
});
exportHtmlButton.addEventListener("click", () => {
  if (!currentChatId) return;
  window.location.href = `/api/chats/${currentChatId}/export.html`;
});

loadSettings();
loadChats();
loadProfile();
loadLlmSettings();
loadCacheStatus();
