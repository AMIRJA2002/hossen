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

  // دیالوگی که با باز شدن صفحه نمایش داده می‌شود (مثل تایید موارد فرعی)
  $$("dialog[data-autoopen]").forEach((d) => d.showModal());

  // ریز جزئیات: با hover یا فوکوس باز می‌شود و کنار دکمه قرار می‌گیرد
  $$(".pop").forEach((pop) => {
    const btn = pop.querySelector(".pop__btn");
    const body = pop.querySelector(".pop__body");
    let timer;
    const place = () => {
      const r = btn.getBoundingClientRect();
      const w = body.offsetWidth, h = body.offsetHeight;
      let left = r.left + r.width - w;
      if (left < 8) left = 8;
      let top = r.bottom + 6;
      if (top + h > innerHeight - 8) top = Math.max(8, r.top - h - 6);
      body.style.left = left + "px";
      body.style.top = top + "px";
    };
    const open = () => { clearTimeout(timer); pop.classList.add("is-open"); place(); };
    const close = () => { timer = setTimeout(() => pop.classList.remove("is-open"), 120); };
    [btn, body].forEach((el) => {
      el.addEventListener("mouseenter", open);
      el.addEventListener("mouseleave", close);
    });
    btn.addEventListener("focus", open);
    btn.addEventListener("blur", close);
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      if (pop.classList.contains("is-open")) pop.classList.remove("is-open");
      else open();
    });
  });
  addEventListener("scroll", () => $$(".pop.is-open").forEach((p) => p.classList.remove("is-open")), true);

  // سوییچ «از بیمه استفاده کرده» بدون بارگذاری مجدد صفحه
  $$("form[data-used-switch]").forEach((form) => {
    const input = form.querySelector("input[type=checkbox]");
    const label = form.querySelector(".switch");
    input.addEventListener("change", async () => {
      const used = input.checked;
      const msg = used
        ? "ثبت شود که این شخص از بیمه استفاده کرده؟ تا زمان تسویه حساب، هر لیست کاهشی شامل او رد می‌شود."
        : "علامت استفاده از بیمه برداشته شود؟";
      if (!confirm(msg)) { input.checked = !used; return; }
      label.classList.add("is-busy");
      const data = new FormData(form);
      data.set("used", used ? "1" : "0");
      try {
        const resp = await fetch(form.action, { method: "POST", body: data, headers: { "X-Requested-With": "fetch" } });
        if (!resp.ok) throw new Error(String(resp.status));
        const card = form.closest(".emp-card");
        if (card) card.classList.toggle("is-used", used);
      } catch (err) {
        input.checked = !used;
        alert("ذخیره نشد؛ دوباره تلاش کنید.");
      } finally {
        label.classList.remove("is-busy");
      }
    });
  });

  // انتخاب لیست‌ها با جستجو
  $$("[data-picker]").forEach((picker) => {
    const search = picker.querySelector(".picker__search input");
    const items = $$(".picker__item", picker);
    const count = picker.querySelector("[data-picker-count]");
    const refresh = () => {
      if (count) count.textContent = items.filter((i) => i.querySelector("input").checked).length;
    };
    if (search) {
      search.addEventListener("input", () => {
        const q = search.value.trim().toLowerCase();
        items.forEach((i) => i.classList.toggle("is-hidden", !!q && !i.dataset.search.toLowerCase().includes(q)));
      });
    }
    items.forEach((i) => i.querySelector("input").addEventListener("change", refresh));
    refresh();
  });
})();
