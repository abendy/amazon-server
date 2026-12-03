// Crosshair and tooltip for every chart. Charts in one group share a time axis, so hovering
// one moves the crosshair in all of them. Text goes in with textContent, never innerHTML.
(function () {
  const tooltip = document.getElementById("tooltip");
  const charts = [];
  document.querySelectorAll(".hover-data").forEach((node) => {
    const svg = node.previousElementSibling;
    const data = JSON.parse(node.textContent);
    charts.push({ svg, data, cross: svg.querySelector(".crosshair") });
  });

  function nearest(rows, x) {
    let best = 0;
    for (let i = 1; i < rows.length; i++) {
      if (Math.abs(rows[i][0] - x) < Math.abs(rows[best][0] - x)) best = i;
    }
    return best;
  }

  function show(chart, index, event) {
    const [, when, values] = chart.data.rows[index];
    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "when";
    head.textContent = when;
    tooltip.appendChild(head);
    values.forEach(([name, color, value]) => {
      const row = document.createElement("div");
      row.className = "row";
      const key = document.createElement("span");
      key.className = "key";
      if (color) key.style.setProperty("--key", `var(${color})`);
      else key.style.visibility = "hidden";
      const strong = document.createElement("strong");
      strong.textContent = value === null ? "no data" : value;
      const label = document.createElement("span");
      label.textContent = name;
      row.append(key, strong, label);
      tooltip.appendChild(row);
    });
    tooltip.hidden = false;
    const pad = 14;
    const box = tooltip.getBoundingClientRect();
    let left = event.clientX + pad;
    if (left + box.width > window.innerWidth - 8) left = event.clientX - box.width - pad;
    tooltip.style.left = `${Math.max(8, left)}px`;
    tooltip.style.top = `${Math.max(8, event.clientY - box.height - pad)}px`;
  }

  function moveCross(chart, index) {
    const row = chart.data.rows[index];
    if (!row) return;
    chart.cross.setAttribute("x1", row[0]);
    chart.cross.setAttribute("x2", row[0]);
    chart.cross.setAttribute("visibility", "visible");
  }

  function hideAll() {
    tooltip.hidden = true;
    charts.forEach((c) => c.cross.setAttribute("visibility", "hidden"));
  }

  charts.forEach((chart) => {
    if (!chart.data.rows.length) return;
    chart.svg.addEventListener("pointermove", (event) => {
      const rect = chart.svg.getBoundingClientRect();
      const x = ((event.clientX - rect.left) / rect.width) * chart.data.width;
      const index = nearest(chart.data.rows, x);
      const moment = chart.data.rows[index][1];
      charts.forEach((other) => {
        if (other === chart) return moveCross(other, index);
        if (chart.data.group && other.data.group === chart.data.group) {
          const match = other.data.rows.findIndex((r) => r[1] === moment);
          if (match >= 0) moveCross(other, match);
        }
      });
      show(chart, index, event);
    });
    chart.svg.addEventListener("pointerleave", hideAll);
  });
})();
