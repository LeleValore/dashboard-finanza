// Propone prezzo, stop fuori dal rumore dell'orizzonte e obiettivo al rapporto minimo.
(function () {
  const button = document.getElementById("suggest");
  if (!button) return;
  const form = document.getElementById("trade-form");
  const note = document.getElementById("suggest-note");
  const periods = { giorno: "un giorno", settimana: "una settimana", mese: "un mese" };

  button.addEventListener("click", async function () {
    const ticker = form.ticker.value.trim();
    if (!ticker) { note.textContent = "Scrivi prima il titolo."; return; }
    const params = new URLSearchParams({ ticker: ticker, horizon: form.horizon.value });
    const response = await fetch("/suggerimento?" + params);
    const data = await response.json();
    if (!data.price) { note.textContent = "Non ho i prezzi di " + ticker + "."; return; }
    form.entry.value = data.price.toFixed(2);
    form.stop.value = data.stop.toFixed(2);
    form.target.value = data.target.toFixed(2);
    note.textContent = "Ultima chiusura " + data.price.toFixed(2) + ". Stop a " + (data.distance * 100).toFixed(1) +
      "%, il movimento tipico di " + periods[data.period] + ". Puoi cambiarli.";
  });
})();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(function () {});
}

// La risposta del tutor può richiedere qualche secondo: lo dice e impedisce il doppio invio.
(function () {
  const form = document.getElementById("chat-form");
  if (!form) return;
  form.addEventListener("submit", function () {
    const button = document.getElementById("chat-send");
    button.disabled = true;
    button.textContent = "Il tutor sta pensando...";
  });
})();
