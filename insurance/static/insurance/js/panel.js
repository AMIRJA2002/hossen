(function () {
  "use strict";
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  // منوی موبایل
  $$("[data-toggle-nav]").forEach((btn) =>
    btn.addEventListener("click", () => document.body.classList.toggle("nav-open"))
  );

  // بستن پیام‌ها
  $$(".alert__close").forEach((btn) => btn.addEventListener("click", () => btn.closest(".alert").remove()));

  // تب‌ها
  $$("[data-tabs]").forEach((group) => {
    const tabs = $$(".tab", group);
    const scope = group.closest("[data-tabs-scope]") || document;
    tabs.forEach((tab) =>
      tab.addEventListener("click", () => {
        tabs.forEach((t) => t.classList.toggle("is-active", t === tab));
        $$(".tab-panel", scope).forEach((p) => p.classList.toggle("is-active", p.id === tab.dataset.target));
        history.replaceState(null, "", "#" + tab.dataset.target);
      })
    );
    const hash = location.hash.slice(1);
    const initial = tabs.find((t) => t.dataset.target === hash);
    if (initial) initial.click();
  });

  // ورودی فایل به‌شکل dropzone
  $$(".drop").forEach((zone) => {
    const input = zone.querySelector("input[type=file]");
    const name = zone.querySelector(".drop__name");
    const update = () => {
      const file = input.files && input.files[0];
      zone.classList.toggle("has-file", !!file);
      if (name) name.textContent = file ? `${file.name} — ${(file.size / 1024).toFixed(0)} KB` : "";
    };
    input.addEventListener("change", update);
    ["dragenter", "dragover"].forEach((e) => zone.addEventListener(e, () => zone.classList.add("is-drag")));
    ["dragleave", "drop"].forEach((e) => zone.addEventListener(e, () => zone.classList.remove("is-drag")));
    update();
  });

  // تایید قبل از عملیات حساس
  $$("form[data-confirm]").forEach((form) =>
    form.addEventListener("submit", (e) => {
      if (!confirm(form.dataset.confirm)) e.preventDefault();
    })
  );

  // دیالوگ‌ها
  $$("[data-open-dialog]").forEach((btn) =>
    btn.addEventListener("click", () => document.getElementById(btn.dataset.openDialog).showModal())
  );
  $$("[data-close-dialog]").forEach((btn) => btn.addEventListener("click", () => btn.closest("dialog").close()));

  // افزودن ردیف به formset گیرندگان
  $$("[data-formset-add]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const prefix = btn.dataset.formsetAdd;
      const total = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
      const tpl = document.getElementById(`${prefix}-empty`);
      const html = tpl.innerHTML.replace(/__prefix__/g, total.value);
      document.getElementById(`${prefix}-rows`).insertAdjacentHTML("beforeend", html);
      total.value = Number(total.value) + 1;
    })
  );

  // درج متغیر در قالب پیام
  $$("[data-insert]").forEach((chip) =>
    chip.addEventListener("click", () => {
      const ta = document.getElementById(chip.dataset.target);
      const token = `{${chip.dataset.insert}}`;
      const s = ta.selectionStart, e = ta.selectionEnd;
      ta.value = ta.value.slice(0, s) + token + ta.value.slice(e);
      ta.focus();
      ta.selectionStart = ta.selectionEnd = s + token.length;
    })
  );
})();
