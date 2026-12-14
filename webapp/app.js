const DEFAULT_PRODUCTS = [
  { id: "go-shtli", name: "Go‘shtli somsa", category: "meat", label: "GO‘SHTLI", price: 18000, description: "Mol go‘shti va piyozli klassik somsa. Tandirda pishgan.", image: "/assets/somsa.svg" },
  { id: "tandir", name: "Tandir somsa", category: "meat", label: "KO‘P TANLANADI", price: 22000, description: "Qo‘y go‘shti va dumba bilan, qatlama tandir somsa.", image: "/assets/somsa.svg" },
  { id: "tovuqli", name: "Tovuqli somsa", category: "meat", label: "GO‘SHTLI", price: 16000, description: "Tovuq go‘shti, piyoz va ziravorlar bilan yengil somsa.", image: "/assets/somsa.svg" },
  { id: "qovoqli", name: "Qovoqli somsa", category: "veg", label: "SABZAVOTLI", price: 14000, description: "Shirin qovoq va piyozli, yumshoq somsa.", image: "/assets/somsa.svg" },
  { id: "kartoshkali", name: "Kartoshkali somsa", category: "veg", label: "SABZAVOTLI", price: 12000, description: "Kartoshka, piyoz va qora murch bilan.", image: "/assets/somsa.svg" },
  { id: "kokatli", name: "Ko‘katli somsa", category: "veg", label: "SABZAVOTLI", price: 12000, description: "Yangi ko‘katlar va piyozli yengil somsa.", image: "/assets/somsa.svg" },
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
  let text = currentStrings()[key] ?? localeConfig.strings.uz[key] ?? key;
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
const grid = document.querySelector("#product-grid");
const cartBar = document.querySelector("#cart-bar");
const overlay = document.querySelector("#overlay");
const form = document.querySelector("#checkout-form");
const profileChoice = document.querySelector("#profile-choice");
const profileFields = document.querySelector("#customer-fields");
const savedProfileSummary = document.querySelector("#saved-profile-summary");
const telegramPaymentChoice = document.querySelector("#telegram-choice");
const themeToggle = document.querySelector("#theme-toggle");
const languageTrigger = document.querySelector("#language-trigger");
const languageMenu = document.querySelector("#language-menu");
const cart = loadCart();
const telegramWebApp = window.Telegram?.WebApp;
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let toastTimer;
let closeTimer;
let checkoutIdempotencyKey = null;
let checkoutFingerprint = "";
try {
  checkoutIdempotencyKey = sessionStorage.getItem("somsa-checkout-key");
  checkoutFingerprint = sessionStorage.getItem("somsa-checkout-fingerprint") || "";
} catch { /* storage may be unavailable */ }

const ICONS = {
  plus: [[12, 5, 12, 19], [5, 12, 19, 12]],
  minus: [[9, 12, 15, 12], [5, 12, 19, 12]],
  check: [[5, 12.5, 10, 17.5], [10, 17.5, 19.5, 7]],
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

function drawIcon(svg, coordinates) {
  svg.querySelectorAll("path").forEach((path, index) => {
    const [x1, y1, x2, y2] = coordinates[index];
    path.setAttribute("d", `M${x1} ${y1}L${x2} ${y2}`);
  });
  svg._coordinates = coordinates;
}

function setIcon(svg, name, animate = true) {
  const target = ICONS[name];
  if (!svg || !target) return;
  const from = svg._coordinates;
  cancelAnimationFrame(svg._animationFrame);
  if (!from || !animate || reduceMotion) return drawIcon(svg, target);
  const start = performance.now();
  const step = (now) => {
    const progress = Math.min((now - start) / MORPH_MS, 1);
    const eased = 1 - (1 - progress) ** 3;
    drawIcon(svg, target.map((segment, index) => segment.map(
      (value, point) => from[index][point] + (value - from[index][point]) * eased,
    )));
    if (progress < 1) svg._animationFrame = requestAnimationFrame(step);
  };
  svg._animationFrame = requestAnimationFrame(step);
}

const iconSvg = (name) => `<svg class="ico" data-icon="${name}" viewBox="0 0 24 24" aria-hidden="true"><path/><path/></svg>`;

function initIcons(root = document) {
  root.querySelectorAll("svg.ico[data-icon]").forEach((svg) => setIcon(svg, svg.dataset.icon, false));
}

function applyLocale() {
  document.documentElement.lang = currentLocaleInfo().lang;
  const titles = {
    "uz-Cyrl": "Somsa | Иссиқ сомса", uz: "Somsa | Issiq somsa",
    ru: "Somsa | Горячая самса", en: "Somsa | Hot somsa", zh: "Somsa | 热萨木萨",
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
  document.querySelector("#language-code").textContent = localeInfo.code;
  document.querySelector("#language-name").textContent = localeInfo.name;
  languageMenu.querySelectorAll("[data-locale]").forEach((button) => {
    const selected = button.dataset.locale === currentLocale;
    button.setAttribute("aria-checked", String(selected));
    button.classList.toggle("selected", selected);
  });
  const activeCategory = document.querySelector(".category.active")?.dataset.category || "all";
  renderProducts(activeCategory);
  renderCart();
  applyColorScheme();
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
  applyColorScheme();
});

function loadCart() {
  try {
    const saved = JSON.parse(localStorage.getItem("somsa-cart") || "{}");
    return Object.fromEntries(Object.entries(saved).filter(([, quantity]) => Number.isInteger(quantity) && quantity > 0 && quantity <= 20));
  } catch {
    return {};
  }
}

function saveCart() {
  try { localStorage.setItem("somsa-cart", JSON.stringify(cart)); } catch { /* storage may be unavailable */ }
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

function applyCustomerProfile(profile) {
  if (!profile || typeof profile.name !== "string" || typeof profile.phone !== "string") return;
  document.querySelector("#customer-name").value = profile.name;
  document.querySelector("#customer-phone").value = profile.phone;
  savedProfileSummary.textContent = `${t("yourName")}: ${profile.name} · ${t("yourPhone")}: ${profile.phone}`;
  profileChoice.hidden = false;
  setProfileFieldsVisible(false);
}

function setProfileFieldsVisible(visible) {
  profileFields.hidden = !visible;
  profileFields.querySelectorAll('input[name="name"], input[name="phone"]').forEach((field) => {
    field.required = visible;
  });
}

restoreCustomerProfile();
form.addEventListener("input", saveCustomerProfile);
profileChoice.addEventListener("change", (event) => {
  const input = event.target;
  if (input.name !== "profile_choice") return;
  setProfileFieldsVisible(input.value === "custom");
  profileChoice.querySelectorAll(".fulfillment-option").forEach((label) => {
    label.classList.toggle("selected", label.contains(input) && input.checked);
  });
});

function totalCount() {
  return Object.values(cart).reduce((sum, quantity) => sum + quantity, 0);
}

function totalPrice() {
  return PRODUCTS.reduce((sum, product) => sum + product.price * (cart[product.id] || 0), 0);
}

function renderProducts(category = document.querySelector(".category.active")?.dataset.category || "all") {
  grid.innerHTML = PRODUCTS.map((product, index) => `
    <article class="product-card" data-category="${escapeHtml(product.category)}" style="animation-delay:${index * 45}ms">
      <div class="product-photo"><img src="${escapeHtml(product.image)}" alt="${escapeHtml(productText(product, "name"))}" loading="lazy" decoding="async"><span class="product-category">${escapeHtml(productText(product, "label"))}</span></div>
      <div class="product-info"><div class="product-title-row"><h3 class="product-title">${escapeHtml(productText(product, "name"))}</h3><span class="product-price">${money(product.price)}</span></div>
      <p class="product-description">${escapeHtml(productText(product, "description"))}</p>
      <button class="product-action" type="button" data-add="${escapeHtml(product.id)}" aria-pressed="false">${iconSvg("plus")}<span class="action-label"></span></button></div>
    </article>`).join("");
  initIcons(grid);
  PRODUCTS.forEach((product) => renderControl(product.id, false));

  let visible = 0;
  grid.querySelectorAll(".product-card").forEach((card) => {
    const show = category === "all" || card.dataset.category === category;
    if (show && card.hidden) {
      card.hidden = false;
      card.classList.remove("entering");
      void card.offsetWidth;
      card.classList.add("entering");
    } else if (!show) {
      card.hidden = true;
    }
    if (show) visible += 1;
  });
  document.querySelector(".menu-count").textContent = t("drinksCount", { count: visible });
}

function renderCart() {
  const count = totalCount();
  cartBar.hidden = count === 0 || !overlay.hidden;
  document.querySelector("#cart-count").textContent = count;
  document.querySelector("#cart-total").textContent = money(totalPrice());
  document.querySelector("#checkout-total").textContent = money(totalPrice());
  document.querySelector("#submit-total").textContent = money(totalPrice());
  renderSheetLines();
}

function renderSheetLines() {
  const box = document.querySelector("#checkout-items");
  const ids = PRODUCTS.filter((product) => cart[product.id]).map((product) => product.id);
  box.querySelectorAll("[data-line]").forEach((line) => {
    if (!ids.includes(line.dataset.line)) line.remove();
  });
  ids.forEach((id) => {
    const product = PRODUCTS.find((item) => item.id === id);
    let line = box.querySelector(`[data-line="${id}"]`);
    if (!line) {
      line = document.createElement("div");
      line.className = "checkout-line";
      line.dataset.line = id;
      line.innerHTML = `<div class="line-name"><span class="line-product-name"></span><small>${money(product.price)}</small></div>
        <div class="stepper"><button type="button" data-dec="${id}" aria-label="${t("decrease")}">${iconSvg("minus")}</button><output></output><button type="button" data-inc="${id}" aria-label="${t("increase")}">${iconSvg("plus")}</button></div>
        <strong class="line-total"></strong>`;
      box.appendChild(line);
      initIcons(line);
    }
    line.querySelector(".line-product-name").textContent = productText(product, "name");
    line.querySelector("[data-dec]").setAttribute("aria-label", t("decrease"));
    line.querySelector("[data-inc]").setAttribute("aria-label", t("increase"));
    line.querySelector("output").textContent = cart[id];
    line.querySelector(".line-total").textContent = money(product.price * cart[id]);
  });
}

function renderControl(id, animate = true) {
  const button = grid.querySelector(`[data-add="${id}"]`);
  if (!button) return;
  const quantity = cart[id] || 0;
  button.classList.toggle("in-cart", quantity > 0);
  button.setAttribute("aria-pressed", String(quantity > 0));
  button.querySelector(".action-label").textContent = quantity ? t("inCart", { count: quantity }) : t("addToCart");
  setIcon(button.querySelector("svg.ico"), quantity ? "check" : "plus", animate);
}

function setQuantity(id, quantity) {
  const next = Math.max(0, Math.min(20, quantity));
  if (next === (cart[id] || 0)) return;
  if (next) cart[id] = next; else delete cart[id];
  saveCart();
  renderControl(id);
  renderCart();
  telegramWebApp?.HapticFeedback?.impactOccurred?.("light");
}

function showToast(message) {
  const toast = document.querySelector("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("visible"), 2400);
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-add],[data-inc],[data-dec]");
  if (!button) return;
  event.preventDefault();
  const { add, inc, dec } = button.dataset;
  if (add) setQuantity(add, (cart[add] || 0) + 1);
  if (inc) setQuantity(inc, (cart[inc] || 0) + 1);
  if (dec) {
    setQuantity(dec, (cart[dec] || 0) - 1);
    if (!totalCount() && !overlay.hidden) closeCheckout();
  }
});

document.querySelector(".categories").addEventListener("click", (event) => {
  const button = event.target.closest("[data-category]");
  if (!button) return;
  document.querySelectorAll(".category").forEach((item) => item.classList.toggle("active", item === button));
  renderProducts(button.dataset.category);
  telegramWebApp?.HapticFeedback?.impactOccurred?.("light");
});

function openCheckout() {
  if (!totalCount()) return;
  clearTimeout(closeTimer);
  overlay.classList.remove("closing");
  overlay.hidden = false;
  renderCart();
  document.body.style.overflow = "hidden";
  telegramWebApp?.HapticFeedback?.impactOccurred?.("light");
}

function closeCheckout() {
  if (overlay.hidden || overlay.classList.contains("closing")) return;
  overlay.classList.add("closing");
  closeTimer = setTimeout(() => {
    overlay.hidden = true;
    overlay.classList.remove("closing");
    document.body.style.overflow = "";
    renderCart();
  }, reduceMotion ? 0 : 180);
}

cartBar.addEventListener("click", openCheckout);
document.querySelector("#close-checkout").addEventListener("click", closeCheckout);
overlay.addEventListener("click", (event) => { if (event.target === overlay) closeCheckout(); });

document.querySelectorAll('input[name="fulfillment"]').forEach((input) => {
  input.addEventListener("change", () => {
    const delivery = input.value === "delivery" && input.checked;
    document.querySelector("#address-wrap").hidden = !delivery;
    document.querySelector("#customer-address").required = delivery;
    document.querySelector("#house-number").required = delivery;
    document.querySelectorAll(".fulfillment-option").forEach((label) => label.classList.toggle("selected", label.contains(input) && input.checked));
  });
});

const initialDelivery = form.fulfillment.value === "delivery";
document.querySelector("#address-wrap").hidden = !initialDelivery;
document.querySelector("#customer-address").required = initialDelivery;
document.querySelector("#house-number").required = initialDelivery;

function validateCheckout() {
  const name = document.querySelector("#customer-name");
  const phone = document.querySelector("#customer-phone");
  const address = document.querySelector("#customer-address");
  const houseNumber = document.querySelector("#house-number");
  name.setCustomValidity(name.value.trim() ? "" : t("noName"));
  phone.setCustomValidity(!phone.value.trim() ? t("noName") : /^[+0-9()\- ]{9,20}$/.test(phone.value.trim()) ? "" : t("badPhone"));
  if (address.required) address.setCustomValidity(address.value.trim() ? "" : t("noName"));
  if (houseNumber.required) houseNumber.setCustomValidity(houseNumber.value.trim() ? "" : t("houseNumberRequired"));
  const valid = form.reportValidity();
  name.setCustomValidity("");
  phone.setCustomValidity("");
  address.setCustomValidity("");
  houseNumber.setCustomValidity("");
  return valid;
}

document.querySelector("#request-location").addEventListener("click", () => {
  const status = document.querySelector("#location-status");
  const mapLink = document.querySelector("#location-map");
  document.querySelector("#location-lat").value = "";
  document.querySelector("#location-lng").value = "";
  mapLink.hidden = true;
  if (!navigator.geolocation) {
    status.textContent = t("locationUnsupported");
    return;
  }
  status.textContent = t("locationFinding");
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => {
      document.querySelector("#location-lat").value = String(coords.latitude);
      document.querySelector("#location-lng").value = String(coords.longitude);
      mapLink.href = `https://www.google.com/maps/search/?api=1&query=${coords.latitude},${coords.longitude}`;
      mapLink.hidden = false;
      status.textContent = t("locationSaved");
    },
    () => { status.textContent = t("locationFailed"); },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
  );
});

async function loadPaymentConfig() {
  try {
    const response = await fetch("/api/config", {
      cache: "no-store",
      headers: telegramWebApp?.initData ? { "X-Telegram-Init-Data": telegramWebApp.initData } : {},
    });
    const config = await response.json();
    const enabled = response.ok && Boolean(config.telegram_payment_enabled);
    telegramPaymentChoice.hidden = !enabled;
    telegramPaymentChoice.classList.toggle("unavailable", !enabled);
    telegramPaymentChoice.querySelector("input").disabled = !enabled;
    applyCustomerProfile(config.profile);
  } catch {
    telegramPaymentChoice.hidden = true;
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!validateCheckout() || !totalCount()) return;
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
    use_saved_profile: !profileChoice.hidden && data.get("profile_choice") === "saved",
    fulfillment: data.get("fulfillment"),
    payment_method: data.get("payment_method"),
    address: data.get("fulfillment") === "delivery" ? streetAddress : "",
    house_number: data.get("fulfillment") === "delivery" ? houseNumber : "",
    lat: data.get("lat") ? Number(data.get("lat")) : null,
    lng: data.get("lng") ? Number(data.get("lng")) : null,
    note: data.get("note").trim(),
  };
  payload.idempotency_key = idempotencyKeyFor(payload);
  const telegram = window.Telegram?.WebApp;
  if (!telegram?.initData) {
    showToast(t("telegramOnly"));
    return;
  }
  if (payload.fulfillment === "delivery" && (payload.lat === null || payload.lng === null)) {
    showToast(t("locationRequired"));
    return;
  }
  if (new Blob([JSON.stringify(payload)]).size > 4000) {
    showToast(t("orderTooLarge"));
    return;
  }
  const submit = form.querySelector(".submit-order");
  submit.disabled = true;
  submit.querySelector("span").textContent = t("sending");

  try {
    const response = await fetch("/api/orders", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": telegram.initData,
      },
      body: JSON.stringify(payload),
    });
    const result = await response.json();

    if (!response.ok || !result.ok) {
      throw new Error(result.error || t("sendFailed"));
    }

    Object.keys(cart).forEach((id) => delete cart[id]);
    checkoutIdempotencyKey = null;
    checkoutFingerprint = "";
    try {
      sessionStorage.removeItem("somsa-checkout-key");
      sessionStorage.removeItem("somsa-checkout-fingerprint");
    } catch { /* storage may be unavailable */ }
    saveCart();
    PRODUCTS.forEach((product) => renderControl(product.id));
    renderCart();
    closeCheckout();
    telegram.HapticFeedback?.notificationOccurred("success");
    const paymentMessage = result.payment?.method === "telegram"
      ? (result.payment.invoice_sent ? t("invoiceSent") : t("invoiceMissing"))
      : "";
    telegram.showAlert?.(
      t("orderNumber", { id: result.order_id, total: money(result.total) }) + paymentMessage,
      () => telegram.close?.(),
    );
    if (!telegram.showAlert) {
      showToast(t("orderNumber", { id: result.order_id, total: money(result.total) }) + paymentMessage);
      telegram.close?.();
    }
  } catch (error) {
    telegram.HapticFeedback?.notificationOccurred("error");
    showToast(error.message || t("submitFailed"));
  } finally {
    submit.disabled = false;
    submit.querySelector("span").textContent = t("placeOrder");
  }
});

const systemColorScheme = window.matchMedia("(prefers-color-scheme: dark)");

function applyColorScheme() {
  let savedTheme = "";
  try { savedTheme = localStorage.getItem("somsa-theme") || ""; } catch { /* storage may be unavailable */ }
  const scheme = savedTheme || telegramWebApp?.colorScheme || (systemColorScheme.matches ? "dark" : "light");
  document.documentElement.dataset.theme = scheme;
  const background = scheme === "dark" ? "#191c19" : "#f6f3eb";
  themeToggle.setAttribute("aria-pressed", String(scheme === "dark"));
  themeToggle.setAttribute("aria-label", t(scheme === "dark" ? "switchToLight" : "switchToDark"));
  document.querySelector('meta[name="theme-color"]').content = background;
  try {
    telegramWebApp?.setHeaderColor?.(background);
    telegramWebApp?.setBackgroundColor?.(background);
    telegramWebApp?.setBottomBarColor?.(background);
  } catch { /* older Telegram clients */ }
}

loadProductCatalog().finally(applyLocale);
telegramWebApp?.onEvent?.("themeChanged", applyColorScheme);
systemColorScheme.addEventListener?.("change", applyColorScheme);
telegramWebApp?.ready();
telegramWebApp?.expand();
loadPaymentConfig();