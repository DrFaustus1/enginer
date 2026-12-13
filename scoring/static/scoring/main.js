const questionnaire = document.querySelector("#questionnaire");
if (questionnaire) {
  const debtList = document.querySelector("#debts");
  const count = document.querySelector("#id_debts-TOTAL_FORMS");
  const initial = document.querySelector("#id_debts-INITIAL_FORMS");
  const template = document.querySelector("#empty-debt");
  const preview = document.querySelector("#load-preview");
  const number = (input) => Number(input.value.trim().replace(",", "."));
  const format = (value) => new Intl.NumberFormat("ru", {maximumFractionDigits: 2}).format(value);

  function update() {
    let payment = number(questionnaire.querySelector("#id_payment"));
    const income = number(questionnaire.querySelector("#id_income"));
    for (const row of debtList.querySelectorAll(".debt")) {
      const deleted = row.querySelector('[name$="-DELETE"]').checked;
      row.hidden = deleted;
      if (!deleted && !row.querySelector('[name$="-closed"]').checked) {
        payment += number(row.querySelector('[name$="-payment"]'));
      }
    }
    const total = Number.isFinite(payment) ? format(payment) : "—";
    const load = income > 0 && Number.isFinite(payment) ? format(100 * payment / income) + " %" : "—";
    preview.textContent = "Общий платёж: " + total + " тыс. руб. · Нагрузка: " + load;
  }

  document.querySelector("#add-debt").addEventListener("click", () => {
    if (Number(count.value) >= 100) {
      preview.textContent = "Достигнут предел строк. Сохраните изменения перед добавлением.";
      return;
    }
    debtList.insertAdjacentHTML("beforeend", template.innerHTML.replaceAll("__prefix__", count.value));
    count.value = Number(count.value) + 1;
    debtList.lastElementChild.querySelector('input:not([type="hidden"])').focus();
    update();
  });
  debtList.addEventListener("click", (event) => {
    if (!event.target.matches(".remove-debt")) return;
    const row = event.target.closest(".debt");
    row.querySelector('[name$="-DELETE"]').checked = true;
    for (const field of row.querySelectorAll("[required]")) field.required = false;
    while (Number(count.value) > Number(initial.value)) {
      const last = debtList.lastElementChild;
      if (!last.querySelector('[name$="-DELETE"]').checked) break;
      last.remove();
      count.value = Number(count.value) - 1;
    }
    update();
  });
  questionnaire.addEventListener("input", update);
  update();
}

document.querySelector("#print")?.addEventListener("click", () => window.print());
const ruleFilter = document.querySelector("#rule-filter");
if (ruleFilter) {
  const outputFilter = document.querySelector("#output-filter");
  const rows = Array.from(document.querySelectorAll("#rule-rows tr[data-output]"));
  function updateRules() {
    const query = ruleFilter.value.trim().toLocaleLowerCase("ru");
    let matches = 0;
    for (const row of rows) {
      const output = row.querySelector("select")?.value ?? row.dataset.output;
      const text = Array.from(row.cells).slice(0, -1).map((cell) => cell.textContent).join(" ");
      const visible = text.toLocaleLowerCase("ru").includes(query) && (!outputFilter.value || outputFilter.value === output);
      row.hidden = !visible;
      if (visible) matches++;
    }
    document.querySelector("#rules-empty").hidden = matches > 0;
  }
  ruleFilter.addEventListener("input", updateRules);
  outputFilter.addEventListener("change", updateRules);
  document.querySelector("#rule-rows").addEventListener("change", updateRules);
  updateRules();
}
const modelEditor = document.querySelector("#model-editor");
if (modelEditor) {
  const activation = document.querySelector("#activation button");
  const markDirty = (event) => {
    if (!event.target.name) return;
    activation.disabled = true;
    activation.title = "Сначала сохраните или проверьте изменения";
  };
  modelEditor.addEventListener("input", markDirty);
  modelEditor.addEventListener("change", markDirty);
}
