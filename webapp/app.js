const DEFAULT_PRODUCTS = [
  { id: "go-shtli", name: "Go'shtli somsa", category: "meat", label: "KO‘P TANLANADI", price: 18000, description: "Yupqa xamir, shirali go'sht va piyoz.", image: "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85" },
  { id: "tandir", name: "Tandir somsa", category: "meat", label: "TANDIRDAN", price: 24000, description: "Tandirda qizarib pishgan, to‘yimli somsa.", image: "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85" },
  { id: "tovuqli", name: "Tovuqli somsa", category: "chicken", label: "YENGIL", price: 17000, description: "Tovuq go'shti, piyoz va mayin ziravorlar.", image: "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85" },
  { id: "qovoqli", name: "Qovoqli somsa", category: "vegetarian", label: "SABZAVOTLI", price: 14000, description: "Qovoq va piyozli xushbo'y to'ldirma.", image: "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85" },
  { id: "kartoshkali", name: "Kartoshkali somsa", category: "vegetarian", label: "SABZAVOTLI", price: 13000, description: "Kartoshka, piyoz va uy ziravorlari.", image: "https://images.unsplash.com/photo-1601050690597-df0568f70950?auto=format&fit=crop&w=700&q=85" },
  { id: "kokatli", name: "Ko'katli somsa", category: "vegetarian", label: "KO‘KATLAR BILAN", price: 15000, description: "Yangi ko'katlar solingan yengil somsa.", image: "https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85" },
];
let PRODUCTS = DEFAULT_PRODUCTS;


const localeConfig = window.APP_LOCALES;
const localeOptions = new Map(localeConfig.locales.map((locale) => [locale.id, locale]));
const supportedLocales = new Set(localeOptions.keys());
const localeStorageKey = "somsa-locale";
const customerStorageKey = "somsa-customer-profile";

function initialLocale() {
  try {
    const saved = localStorage.getItem(localeStorageKey);
    if (supportedLocales.has(saved)) return saved;
  } catch { /* storage may be unavailable */ }
  return "uz-Cyrl";
}

let currentLocale = initialLocale();
const currentLocaleInfo = () => localeOptions.get(currentLocale) || localeOptions.get("uz");
const currentStrings = () => localeConfig.strings[currentLocale] || localeConfig.strings.uz;
const t = (key, values = {}) => {
  const text = currentStrings()[key] ?? localeConfig.strings.uz[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ""));
};
const profileChoiceCopy = {
  "uz-Cyrl": { question: "Ботдаги маълумотлардан фойдаланилсинми?", yes: "Ҳа, ботдаги маълумотлар", custom: "Бошқа исм ёки телефон" },
  uz: { question: "Botdagi ma’lumotlardan foydalanilsinmi?", yes: "Ha, botdagi ma’lumotlar", custom: "Boshqa ism yoki telefon" },
  ru: { question: "Использовать данные из бота?", yes: "Да, данные из бота", custom: "Другое имя или телефон" },
  en: { question: "Use the details saved in the bot?", yes: "Yes, use bot details", custom: "Enter another name or phone" },
  zh: { question: "使用机器人中保存的信息吗？", yes: "是，使用机器人信息", custom: "输入其他姓名或电话" },
};
function applyProfileChoiceCopy() {
  const copy = profileChoiceCopy[currentLocale] || profileChoiceCopy.uz;
  document.querySelectorAll("[data-profile-text]").forEach((element) => {
    element.textContent = copy[element.dataset.profileText] || "";
  });
}
const productText = (product, field) => {
  const original = DEFAULT_PRODUCTS.find((item) => item.id === product.id);
  const useTranslations = original && product[field] === original[field];
  return useTranslations
    ? localeConfig.products[product.id]?.[field]?.[currentLocale]
      ?? localeConfig.products[product.id]?.[field]?.uz
      ?? product[field]
    : product[field];
};
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[character]));
const money = (amount) => `${new Intl.NumberFormat(currentLocaleInfo().number).format(amount)} ${currentLocaleInfo().currency}`;
const $ = (selector, root = document) => root.querySelector(selector);
const tg = window.Telegram?.WebApp;
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const grid = $("#product-grid");
const cartBar = $("#cart-bar");
const overlay = $("#overlay");
const sheet = $("#sheet");
const form = $("#checkout-form");
const profileChoice = $("#profile-choice");
const profileFields = $("#customer-fields");
const savedProfileSummary = $("#saved-profile-summary");
const cart = loadCart();
const themeToggle = $("#theme-toggle");
const languageTrigger = $("#language-trigger");
const languageMenu = $("#language-menu");
let toastTimer;
let clickEnabled = false;
let telegramPaymentEnabled = false;
let lastOrderResult = null;
let checkoutIdempotencyKey = null;
let checkoutFingerprint = "";
try {
  checkoutIdempotencyKey = sessionStorage.getItem("somsa-checkout-key");
  checkoutFingerprint = sessionStorage.getItem("somsa-checkout-fingerprint") || "";
} catch { /* storage may be unavailable */ }

/* ---------- Icon morphing: every icon is two strokes, so one melts into another ---------- */
const ICONS = {
  plus:  [[12, 5, 12, 19], [5, 12, 19, 12]],
  minus: [[9, 12, 15, 12], [5, 12, 19, 12]],
  check: [[5, 12.5, 10, 17.5], [10, 17.5, 19.5, 7]],
  x:     [[6, 6, 18, 18], [18, 6, 6, 18]],
};
const MORPH_MS = 90;

function idempotencyKeyFor(payload) {
  const fingerprint = JSON.stringify(payload);
  if (!checkoutIdempotencyKey || checkoutFingerprint !== fingerprint) {
    checkoutIdempotencyKey = crypto.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    checkoutFingerprint = fingerprint;
    try {
      sessionStorage.setItem("somsa-checkout-key", checkoutIdempotencyKey);
      sessionStorage.setItem("somsa-checkout-fingerprint", checkoutFingerprint);
    } catch { /* storage may be unavailable */ }
  }
  return checkoutIdempotencyKey;
}

function drawIcon(svg, coords) {
  svg.querySelectorAll("path").forEach((path, i) => {
    const [x1, y1, x2, y2] = coords[i];
    path.setAttribute("d", `M${x1} ${y1}L${x2} ${y2}`);
  });
  svg._coords = coords;
}

function setIcon(svg, name, animate = true) {
  const target = ICONS[name];
  if (!svg || !target) return;
  svg.dataset.icon = name;
  const from = svg._coords;
  cancelAnimationFrame(svg._raf);
  if (!from || !animate || reduceMotion) return drawIcon(svg, target);
  const start = performance.now();
  const step = (now) => {
    const t = Math.min((now - start) / MORPH_MS, 1);
    const e = 1 - (1 - t) ** 3;
    drawIcon(svg, target.map((seg, i) => seg.map((v, k) => from[i][k] + (v - from[i][k]) * e)));
    if (t < 1) svg._raf = requestAnimationFrame(step);
  };
  svg._raf = requestAnimationFrame(step);
}

function initIcons(root = document) {
  root.querySelectorAll("svg.ico[data-icon]").forEach((svg) => setIcon(svg, svg.dataset.icon, false));
}

function applyLocale() {
  document.documentElement.lang = currentLocaleInfo().lang;
  const titles = {
    "uz-Cyrl": "Ur Somsa | Тандирдан янги", uz: "Ur Somsa | Tandirdan yangi",
    ru: "Ur Somsa | Свежая самса", en: "Ur Somsa | Fresh from the tandoor", zh: "Ur Somsa | 坦都尔新鲜出炉",
  };
  document.title = titles[currentLocale] || titles.uz;
  document.querySelectorAll("[data-i18n]").forEach((element) => {
    element.textContent = t(element.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-html]").forEach((element) => {
    element.innerHTML = t(element.dataset.i18nHtml);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((element) => {
    element.placeholder = t(element.dataset.i18nPlaceholder);
  });
  document.querySelectorAll("[data-i18n-aria]").forEach((element) => {
    element.setAttribute("aria-label", t(element.dataset.i18nAria));
  });
  applyProfileChoiceCopy();
  const localeInfo = currentLocaleInfo();
  $("#language-code").textContent = localeInfo.code;
  $("#language-name").textContent = localeInfo.name;
  languageMenu.querySelectorAll("[data-locale]").forEach((button) => {
    const selected = button.dataset.locale === currentLocale;
    button.setAttribute("aria-checked", String(selected));
    button.classList.toggle("selected", selected);
  });
  const category = $(".category.active")?.dataset.category || "all";
  renderProducts();
  applyCategory(category);
  renderCart();
  $("#submit-label").textContent = form.payment_method.value === "click"
    ? t("clickSubmit")
    : form.payment_method.value === "telegram" ? t("telegramPayment") : t("placeOrder");
  if (lastOrderResult && !$("#view-done").hidden) showDone(lastOrderResult);
  applyTheme();
  requestAnimationFrame(moveThumb);
}

function setLanguageMenu(open) {
  languageMenu.hidden = !open;
  languageTrigger.setAttribute("aria-expanded", String(open));
  if (open) languageMenu.querySelector(`[data-locale="${currentLocale}"]`)?.focus();
}

languageTrigger.addEventListener("click", () => setLanguageMenu(languageMenu.hidden));
languageMenu.addEventListener("click", (event) => {
  const option = event.target.closest("[data-locale]");
  if (!option) return;
  currentLocale = option.dataset.locale;
  try { localStorage.setItem(localeStorageKey, currentLocale); } catch { /* storage may be unavailable */ }
  setLanguageMenu(false);
  applyLocale();
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".language-picker")) setLanguageMenu(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !languageMenu.hidden) {
    setLanguageMenu(false);
    languageTrigger.focus();
  }
});

themeToggle.addEventListener("click", () => {
  const nextTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  try { localStorage.setItem("somsa-theme", nextTheme); } catch { /* storage may be unavailable */ }
  applyTheme();
});

const iconSvg = (name) => `<svg class="ico" data-icon="${name}" viewBox="0 0 24 24" aria-hidden="true"><path/><path/></svg>`;

/* ---------- Cart state ---------- */
function loadCart() {
  try {
    const saved = JSON.parse(localStorage.getItem("ur-somsa-cart") || "{}");
    return Object.fromEntries(Object.entries(saved).filter(([, quantity]) => Number.isInteger(quantity) && quantity > 0 && quantity <= 20));
  } catch {
    return {};
  }
}

function saveCart() {
  try { localStorage.setItem("ur-somsa-cart", JSON.stringify(cart)); } catch { /* storage may be unavailable */ }
}

async function loadProductCatalog() {
  try {
    const response = await fetch("/api/products", { cache: "no-store" });
    const result = await response.json();
    if (response.ok && Array.isArray(result.products)) {
      const defaults = new Map(DEFAULT_PRODUCTS.map((product) => [product.id, product]));
      const products = result.products.filter((product) =>
        product && /^[a-zA-Z0-9_-]{1,64}$/.test(product.id)
        && typeof product.name === "string" && Number.isSafeInteger(product.price) && product.price > 0,
      ).map((product) => {
        const fallback = defaults.get(product.id);
        const image = typeof product.image === "string" ? product.image : "";
        return {
          ...product,
          category: fallback?.category || "other",
          label: fallback?.label || "YANGI",
          image: image.startsWith("/api/products/") || image.startsWith("https://")
            ? image : fallback?.image || "",
        };
      });
      if (products.length) PRODUCTS = products;
    }
  } catch { /* use the bundled catalog when the API is unavailable */ }
  const availableIds = new Set(PRODUCTS.map((product) => product.id));
  let cartChanged = false;
  Object.keys(cart).forEach((id) => {
    if (!availableIds.has(id)) { delete cart[id]; cartChanged = true; }
  });
  if (cartChanged) saveCart();
}

function restoreCustomerProfile() {
  try {
    const profile = JSON.parse(localStorage.getItem(customerStorageKey) || "{}");
    if (!profile || typeof profile !== "object" || Array.isArray(profile)) return;
    form.elements.namedItem("name").value = typeof profile.name === "string" ? profile.name.slice(0, 80) : "";
    form.elements.namedItem("phone").value = typeof profile.phone === "string" ? profile.phone.slice(0, 20) : "";
    form.elements.namedItem("address").value = typeof profile.address === "string" ? profile.address.slice(0, 250) : "";
  } catch { /* saved profile may be unavailable or invalid */ }
}

function saveCustomerProfile() {
  const profile = {
    name: form.elements.namedItem("name").value.trim(),
    phone: form.elements.namedItem("phone").value.trim(),
    address: form.elements.namedItem("address").value.trim(),
  };
  try { localStorage.setItem(customerStorageKey, JSON.stringify(profile)); } catch { /* storage may be unavailable */ }
}

function setProfileFieldsVisible(visible) {
  profileFields.hidden = !visible;
  profileFields.querySelectorAll('input[name="name"], input[name="phone"]').forEach((field) => {
    field.required = visible;
  });
}

function applyCustomerProfile(profile) {
  if (!profile || typeof profile.name !== "string" || typeof profile.phone !== "string") return;
  $("#customer-name").value = profile.name;
  $("#customer-phone").value = profile.phone;
  savedProfileSummary.textContent = `${t("yourName")}: ${profile.name} · ${t("yourPhone")}: ${profile.phone}`;
  profileChoice.hidden = false;
  setProfileFieldsVisible(false);
}

restoreCustomerProfile();

const totalCount = () => Object.values(cart).reduce((sum, quantity) => sum + quantity, 0);
const totalPrice = () => PRODUCTS.reduce((sum, product) => sum + product.price * (cart[product.id] || 0), 0);
const haptic = (kind = "light") => tg?.HapticFeedback?.impactOccurred?.(kind);

function setQuantity(id, quantity) {
  const next = Math.max(0, Math.min(20, quantity));
  if (next === (cart[id] || 0)) return;
  if (next) cart[id] = next; else delete cart[id];
  saveCart();
  renderControl(id);
  renderCart();
  haptic();
}

/* ---------- Products (rendered ONCE; the cart only patches small bits of DOM) ---------- */
function renderProducts() {
  grid.innerHTML = PRODUCTS.map((product, index) => `
    <article class="product-card" data-product="${escapeHtml(product.id)}" data-category="${escapeHtml(product.category)}" style="animation-delay:${index * 45}ms">
      <div class="product-photo"><img src="${escapeHtml(product.image)}" alt="${escapeHtml(productText(product, "name"))}" loading="lazy" decoding="async" onerror="this.hidden=true"><span class="product-category">${escapeHtml(productText(product, "label"))}</span></div>
      <div class="product-info"><div class="product-title-row"><h3 class="product-title">${escapeHtml(productText(product, "name"))}</h3><span class="product-price">${money(product.price)}</span></div>
      <p class="product-description">${escapeHtml(productText(product, "description"))}</p>
      <div class="qty glass" data-qty-for="${product.id}">
        <button class="qty-step" type="button" data-dec="${product.id}" aria-label="${t("decrease")}">${iconSvg("minus")}</button>
        <button class="qty-main" type="button" data-add="${product.id}">${iconSvg("plus")}<span class="qty-label"></span></button>
        <button class="qty-step" type="button" data-inc="${product.id}" aria-label="${t("increase")}">${iconSvg("plus")}</button>
      </div></div>
    </article>`).join("");
  initIcons(grid);
  PRODUCTS.forEach((product) => renderControl(product.id, false));
}

function renderControl(id, animate = true) {
  const control = $(`[data-qty-for="${id}"]`);
  if (!control) return;
  const quantity = cart[id] || 0;
  control.classList.toggle("in-cart", quantity > 0);
  $(".qty-label", control).textContent = quantity ? t("inCart", { count: quantity }) : t("addToCart");
  $(`[data-dec="${id}"]`, control).setAttribute("aria-label", `${productText(PRODUCTS.find((product) => product.id === id), "name")}: ${t("decrease")}`);
  $(`[data-inc="${id}"]`, control).setAttribute("aria-label", `${productText(PRODUCTS.find((product) => product.id === id), "name")}: ${t("increase")}`);
  setIcon($(".qty-main svg", control), quantity ? "check" : "plus", animate);
  // steppers are only focusable while visible
  control.querySelectorAll(".qty-step").forEach((button) => { button.tabIndex = quantity ? 0 : -1; });
}

function renderCart() {
  const count = totalCount();
  const countEl = $("#cart-count");
  const changed = countEl.textContent !== String(count);
  cartBar.hidden = count === 0 || !overlay.hidden;
  countEl.textContent = count;
  if (changed) { countEl.classList.remove("bump"); void countEl.offsetWidth; countEl.classList.add("bump"); }
  const total = money(totalPrice());
  $("#cart-total").textContent = total;
  $("#checkout-total").textContent = total;
  $("#submit-total").textContent = total;
  renderSheetLines();
}

function renderSheetLines() {
  const box = $("#checkout-items");
  const ids = PRODUCTS.filter((product) => cart[product.id]).map((product) => product.id);
  box.querySelectorAll("[data-line]").forEach((line) => { if (!ids.includes(line.dataset.line) && !line.classList.contains("removing")) removeLine(line); });
  ids.forEach((id) => {
    const product = PRODUCTS.find((item) => item.id === id);
    let line = $(`[data-line="${id}"]`, box);
    if (!line) {
      line = document.createElement("div");
      line.className = "checkout-line";
      line.dataset.line = id;
      line.innerHTML = `<div class="line-name"><span class="line-product-name"></span><small>${money(product.price)}</small></div>
        <div class="stepper glass"><button type="button" data-dec="${id}" aria-label="Kamaytirish">${iconSvg("minus")}</button><output></output><button type="button" data-inc="${id}" aria-label="Ko‘paytirish">${iconSvg("plus")}</button></div>
        <strong class="line-total"></strong>`;
      box.appendChild(line);
      initIcons(line);
    }
    $(".line-product-name", line).textContent = productText(product, "name");
    $("[data-dec]", line).setAttribute("aria-label", t("decrease"));
    $("[data-inc]", line).setAttribute("aria-label", t("increase"));
    $("output", line).textContent = cart[id];
    $(".line-total", line).textContent = money(product.price * cart[id]);
  });
}

function removeLine(line) {
  line.classList.add("removing");
  setTimeout(() => line.remove(), reduceMotion ? 0 : 220);
}

/* one delegated handler for every +/- button, on cards and in the sheet */
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-add],[data-inc],[data-dec]");
  if (!button) return;
  event.preventDefault();
  const { add, inc, dec } = button.dataset;
  if (add) setQuantity(add, (cart[add] || 0) + 1);
  if (inc) setQuantity(inc, (cart[inc] || 0) + 1);
  if (dec) {
    setQuantity(dec, (cart[dec] || 0) - 1);
    if (!totalCount() && !overlay.hidden) closeSheet();
  }
});

/* light follows the finger on glass buttons */
document.addEventListener("pointerdown", (event) => {
  const el = event.target.closest(".glass-btn");
  if (!el) return;
  const rect = el.getBoundingClientRect();
  el.style.setProperty("--px", `${event.clientX - rect.left}px`);
  el.style.setProperty("--py", `${event.clientY - rect.top}px`);
}, { passive: true });

/* ---------- Category tabs with sliding glass thumb ---------- */
const tabs = $("#categories");
const thumb = $("#category-thumb");

function moveThumb() {
  const active = $(".category.active", tabs);
  thumb.style.width = `${active.offsetWidth}px`;
  thumb.style.transform = `translateX(${active.offsetLeft}px)`;
}

function applyCategory(category) {
  let visible = 0;
  grid.querySelectorAll(".product-card").forEach((card) => {
    const show = category === "all" || card.dataset.category === category;
    if (show && card.hidden) { card.hidden = false; card.classList.remove("entering"); void card.offsetWidth; card.classList.add("entering"); }
    if (!show) card.hidden = true;
    if (show) visible += 1;
  });
  $("#menu-count").textContent = t("samsaCount", { count: visible });
}

tabs.addEventListener("click", (event) => {
  const button = event.target.closest("[data-category]");
  if (!button) return;
  tabs.querySelectorAll(".category").forEach((item) => item.classList.toggle("active", item === button));
  moveThumb();
  applyCategory(button.dataset.category);
  haptic("light");
});
window.addEventListener("resize", moveThumb);

/* ---------- Toast ---------- */
function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("visible"), 2600);
}

/* ---------- Sheet (open/close never touches page scroll) ---------- */
function openSheet() {
  if (!totalCount()) return;
  showView("checkout");
  renderCart();
  overlay.classList.remove("closing");
  overlay.hidden = false;
  cartBar.hidden = true;
  sheet.scrollTop = 0;
  haptic();
}

function closeSheet() {
  if (overlay.hidden) return;
  overlay.classList.add("closing");
  setTimeout(() => { overlay.hidden = true; overlay.classList.remove("closing"); renderCart(); }, reduceMotion ? 0 : 180);
}

function showView(name) {
  $("#view-checkout").hidden = name !== "checkout";
  $("#view-done").hidden = name !== "done";
}

cartBar.addEventListener("click", openSheet);
$("#close-checkout").addEventListener("click", closeSheet);
$("#done-close").addEventListener("click", closeSheet);
overlay.addEventListener("click", (event) => { if (event.target === overlay) closeSheet(); });

/* ---------- Choice cards (fulfilment + payment) ---------- */
form.addEventListener("change", (event) => {
  const input = event.target;
  if (input.type !== "radio") return;
  form.querySelectorAll(`input[name="${input.name}"]`).forEach((radio) => radio.closest(".choice").classList.toggle("selected", radio.checked));
  if (input.name === "fulfillment") {
    const delivery = input.value === "delivery";
    $("#address-wrap").hidden = !delivery;
    $("#customer-address").required = delivery;
    $("#house-number").required = delivery;
  }
  if (input.name === "payment_method") {
    $("#submit-label").textContent = input.value === "click" ? t("clickSubmit") : input.value === "telegram" ? t("telegramSubmit") : t("placeOrder");
  }
  haptic("light");
});

const initialDelivery = form.fulfillment.value === "delivery";
$("#address-wrap").hidden = !initialDelivery;
$("#customer-address").required = initialDelivery;
$("#house-number").required = initialDelivery;

$("#request-location").addEventListener("click", () => {
  const status = $("#location-status");
  const mapLink = $("#location-map");
  $("#location-lat").value = "";
  $("#location-lng").value = "";
  mapLink.hidden = true;
  if (!navigator.geolocation) { status.textContent = t("locationUnsupported"); return; }
  status.textContent = t("locationFinding");
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => {
      $("#location-lat").value = String(coords.latitude);
      $("#location-lng").value = String(coords.longitude);
      mapLink.href = `https://www.google.com/maps/search/?api=1&query=${coords.latitude},${coords.longitude}`;
      mapLink.hidden = false;
      status.textContent = t("locationSaved");
    },
    () => { status.textContent = t("locationFailed"); },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
  );
});

form.addEventListener("input", (event) => {
  event.target.classList.remove("invalid");
  saveCustomerProfile();
});
profileChoice.addEventListener("change", (event) => {
  const input = event.target;
  if (input.name !== "profile_choice") return;
  setProfileFieldsVisible(input.value === "custom");
  profileChoice.querySelectorAll(".choice").forEach((label) => {
    label.classList.toggle("selected", label.contains(input) && input.checked);
  });
});

async function loadConfig() {
  let profile = null;
  try {
    const response = await fetch("/api/config", {
      cache: "no-store",
      headers: tg?.initData ? { "X-Telegram-Init-Data": tg.initData } : {},
    });
    const config = await response.json();
    clickEnabled = Boolean(config.click_enabled);
    telegramPaymentEnabled = Boolean(config.telegram_payment_enabled);
    profile = config.profile;
  } catch { clickEnabled = false; }
  applyCustomerProfile(profile);
  const choice = $("#click-choice");
  choice.classList.toggle("unavailable", !clickEnabled);
  $("input", choice).disabled = !clickEnabled;
  if (!clickEnabled) $("#click-hint").textContent = t("comingSoon");
  const telegramChoice = $("#telegram-choice");
  telegramChoice.hidden = !telegramPaymentEnabled;
  $("input", telegramChoice).disabled = !telegramPaymentEnabled;
}

function validate() {
  let first = null;
  form.querySelectorAll("input[required]:not([type=radio]), textarea[required]").forEach((field) => {
    const bad = !field.value.trim() || (field.type === "tel" && !/^[+0-9()\- ]{9,20}$/.test(field.value.trim()));
    field.classList.toggle("invalid", bad);
    if (bad && !first) first = field;
  });
  if (first) {
    first.focus({ preventScroll: false });
    showToast(first.type === "tel" ? t("badPhone") : first.id === "house-number" ? t("houseNumberRequired") : t("noName"));
  }
  return !first;
}

/* ---------- Submit ---------- */
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!totalCount() || !validate()) return;
  const data = new FormData(form);
  const streetAddress = data.get("address").trim();
  const houseNumber = data.get("house_number").trim();
  const deliveryAddress = `${streetAddress}, ${t("housePrefix")} ${houseNumber}`;
  if (data.get("fulfillment") === "delivery" && deliveryAddress.length > 250) {
    showToast(t("addressTooLong"));
    return;
  }
  const payload = {
    items: PRODUCTS.filter((product) => cart[product.id]).map((product) => ({ id: product.id, quantity: cart[product.id] })),
    name: data.get("name").trim(),
    phone: data.get("phone").trim(),
    use_saved_profile: profileChoice.hidden || data.get("profile_choice") === "saved",
    fulfillment: data.get("fulfillment"),
    payment_method: data.get("payment_method"),
    address: data.get("fulfillment") === "delivery" ? streetAddress : "",
    house_number: data.get("fulfillment") === "delivery" ? houseNumber : "",
    lat: data.get("lat") ? Number(data.get("lat")) : null,
    lng: data.get("lng") ? Number(data.get("lng")) : null,
    note: data.get("note").trim(),
  };
  payload.idempotency_key = idempotencyKeyFor(payload);
  if (payload.fulfillment === "delivery" && (payload.lat === null || payload.lng === null)) {
    showToast(t("locationRequired"));
    return;
  }
  if (!tg?.initData) { showToast(t("telegramOnly")); return; }
  const submit = $(".submit-order", form);
  submit.disabled = true;
  $("#submit-label").textContent = t("sending");
  try {
    const response = await fetch("/api/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": tg.initData },
      body: JSON.stringify(payload),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || !result.ok) throw new Error(result.error || t("sendFailed"));
    Object.keys(cart).forEach((id) => { delete cart[id]; renderControl(id); });
    checkoutIdempotencyKey = null;
    checkoutFingerprint = "";
    try {
      sessionStorage.removeItem("somsa-checkout-key");
      sessionStorage.removeItem("somsa-checkout-fingerprint");
    } catch { /* storage may be unavailable */ }
    saveCart();
    showDone(result);
    renderCart();
    tg.HapticFeedback?.notificationOccurred?.("success");
  } catch (error) {
    tg.HapticFeedback?.notificationOccurred?.("error");
    showToast(error.message || t("sendFailed"));
  } finally {
    submit.disabled = false;
    $("#submit-label").textContent = form.payment_method.value === "click" ? t("clickSubmit") : form.payment_method.value === "telegram" ? t("telegramSubmit") : t("placeOrder");
  }
});

function showDone(result) {
  lastOrderResult = result;
  const click = result.payment?.method === "click";
  const telegramPayment = result.payment?.method === "telegram";
  $("#done-title").textContent = click ? t("clickTitle") : t("orderAccepted");
  $("#done-text").textContent = click
    ? t("clickStart", { id: result.order_id })
    : telegramPayment
      ? `${t("acceptedNumber", { id: result.order_id, total: money(result.total) })} ${t(result.payment.invoice_sent ? "telegramInvoiceSent" : "telegramInvoiceMissing")}`
      : t("acceptedNumber", { id: result.order_id, total: money(result.total) });
  const card = $("#pay-card");
  card.hidden = !click;
  if (click) {
    $("#pay-number").textContent = result.payment.number;
    $("#pay-holder").textContent = result.payment.holder || "";
    $("#pay-holder").hidden = !result.payment.holder;
    $("#pay-amount").textContent = money(result.total);
    $("#pay-ref").textContent = `#${result.order_id}`;
  }
  const badge = $("#view-done svg.ico");
  setIcon(badge, "plus", false);
  showView("done");
  sheet.scrollTop = 0;
  requestAnimationFrame(() => setIcon(badge, "check"));
}

$("#pay-number").addEventListener("click", async () => {
  const number = $("#pay-number").textContent.replace(/\s/g, "");
  try { await navigator.clipboard.writeText(number); showToast(t("cardCopied")); }
  catch { showToast(t("copyCardManual")); }
});

/* ---------- Telegram theme: follow day / night mode live ---------- */
const systemScheme = window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme() {
  let savedTheme = "";
  try { savedTheme = localStorage.getItem("somsa-theme") || ""; } catch { /* storage may be unavailable */ }
  const scheme = savedTheme || tg?.colorScheme || (systemScheme.matches ? "dark" : "light");
  document.documentElement.dataset.theme = scheme;
  const bg = scheme === "dark" ? "#161a17" : "#f6f3eb";
  themeToggle.setAttribute("aria-pressed", String(scheme === "dark"));
  themeToggle.setAttribute("aria-label", t(scheme === "dark" ? "switchToLight" : "switchToDark"));
  $('meta[name="theme-color"]').content = bg;
  try { tg?.setHeaderColor?.(bg); tg?.setBackgroundColor?.(bg); tg?.setBottomBarColor?.(bg); } catch { /* older clients */ }
}

initIcons($("#close-checkout"));
applyLocale();
tg?.onEvent?.("themeChanged", applyTheme);
systemScheme.addEventListener?.("change", applyTheme);
tg?.ready();
tg?.expand();
try { tg?.disableVerticalSwipes?.(); } catch { /* Bot API < 7.7 */ }

requestAnimationFrame(() => document.fonts?.ready?.then(moveThumb));
loadProductCatalog().finally(applyLocale);
loadConfig();
