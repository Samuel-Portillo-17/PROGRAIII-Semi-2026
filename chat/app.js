const form = document.getElementById("formConverter");
const selectOrigen = document.getElementById("selectOrigen");
const selectDestino = document.getElementById("selectDestino");
const btnSwap = document.getElementById("btnSwap");
const inputValor = document.getElementById("inputValor");
const unitBadge = document.getElementById("unitBadge");
const btnConvertir = document.getElementById("btnConvertir");
const btnText = document.getElementById("btnText");
const btnSpinner = document.getElementById("btnSpinner");

const resultPanel = document.getElementById("resultPanel");
const resultMethodLabel = document.getElementById("resultMethodLabel");
const resultValue = document.getElementById("resultValue");
const resultUnit = document.getElementById("resultUnit");
const cmpInput = document.getElementById("cmpInput");
const cmpFormula = document.getElementById("cmpFormula");
const errorBadge = document.getElementById("errorBadge");

const errorPanel = document.getElementById("errorPanel");
const errorMsg = document.getElementById("errorMsg");

const historialCard = document.getElementById("historialCard");
const historialBody = document.getElementById("historialBody");
const btnLimpiar = document.getElementById("btnLimpiar");

const SYMBOLS = { C: "°C", F: "°F", K: "K" };
const historial = [];

function updateUnitBadge() {
  unitBadge.textContent = SYMBOLS[selectOrigen.value] || "°C";
}

selectOrigen.addEventListener("change", updateUnitBadge);

btnSwap.addEventListener("click", () => {
  const temp = selectOrigen.value;
  selectOrigen.value = selectDestino.value;
  selectDestino.value = temp;
  updateUnitBadge();
});

function setLoading(isLoading) {
  btnConvertir.disabled = isLoading;
  btnText.classList.toggle("d-none", isLoading);
  btnSpinner.classList.toggle("d-none", !isLoading);
}

function showError(msg) {
  resultPanel.classList.add("d-none");
  errorMsg.textContent = msg;
  errorPanel.classList.remove("d-none");
}

function renderHistorial() {
  if (historial.length === 0) {
    historialCard.classList.add("d-none");
    return;
  }

  historialCard.classList.remove("d-none");
  historialBody.innerHTML = historial
    .map(
      (item) => `
      <tr>
        <td>${item.entrada}</td>
        <td><span class="badge bg-primary-subtle text-primary">${item.ruta}</span></td>
        <td class="fw-semibold text-primary">${item.resultado}</td>
        <td>${item.exacto}</td>
      </tr>`
    )
    .join("");
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  errorPanel.classList.add("d-none");

  const rawValue = inputValor.value.trim();
  const valor = Number(rawValue);
  const origen = selectOrigen.value;
  const destino = selectDestino.value;

  if (rawValue === "" || Number.isNaN(valor)) {
    inputValor.classList.add("is-invalid");
    return;
  }
  inputValor.classList.remove("is-invalid");

  setLoading(true);

  try {
    const res = await fetch("/api/convertir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ valor, origen, destino }),
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Error en la conversión");
    }

    const resVal = Number(data.resultado);
    const exactVal = Number(data.formula_referencia);
    const diff = Math.abs(resVal - exactVal);
    const origSym = SYMBOLS[origen];
    const destSym = SYMBOLS[destino];

    let badgeClass = "badge-perfect";
    if (diff >= 0.5) badgeClass = "badge-warn";
    else if (diff >= 0.05) badgeClass = "badge-good";

    const diffLabel = data.usado_modelo
      ? `Diferencia vs fórmula: Δ ${diff.toFixed(4)} ${destSym}`
      : "Cálculo directo por fórmula";

    resultMethodLabel.textContent = data.usado_modelo
      ? "Resultado del modelo IA"
      : "Resultado calculado";
    resultValue.textContent = resVal.toFixed(2);
    resultUnit.textContent = destSym;
    cmpInput.textContent = `${valor} ${origSym}`;
    cmpFormula.textContent = `${exactVal.toFixed(2)} ${destSym}`;
    errorBadge.className = `badge ${badgeClass}`;
    errorBadge.textContent = diffLabel;

    resultPanel.classList.remove("d-none");

    historial.unshift({
      entrada: `${valor} ${origSym}`,
      ruta: `${origSym} → ${destSym}`,
      resultado: `${resVal.toFixed(2)} ${destSym}`,
      exacto: `${exactVal.toFixed(2)} ${destSym}`,
    });
    renderHistorial();
  } catch (err) {
    showError(err.message || "No se pudo conectar con el servidor");
  } finally {
    setLoading(false);
  }
});

btnLimpiar.addEventListener("click", () => {
  historial.length = 0;
  renderHistorial();
});

updateUnitBadge();