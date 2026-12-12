const overview = document.getElementById("saOverview");

async function loadOverview() {
  if (document.getElementById("saChartData")) return;

  const params = new URLSearchParams({ content: "overview", year: overview.dataset.year });
  const response = await fetch(`?${params}`, { cache: "no-store" });
  if (!response.ok || response.redirected) throw new Error("Dashboard request failed");
  overview.innerHTML = await response.text();
}

function loadChartLibrary() {
  return new Promise((resolve) => {
    const script = document.createElement("script");
    script.src = overview.dataset.chartUrl;
    script.onload = resolve;
    script.onerror = resolve;
    document.head.appendChild(script);
  });
}

function initCharts() {
  const rawEl = document.getElementById("saChartData");
  if (!rawEl || !window.Chart) return;

  const payload = JSON.parse(rawEl.textContent || "{}");

  // =========================================================
  // 1. SCHOOL OVERALL AVERAGE BAR CHART
  // =========================================================
  const barCtx = document.getElementById("schoolAvgBarChart");
  if (barCtx && payload.barChart) {
    const softBarColors = [
      "#7aa7f7",
      "#6bc49d",
      "#a594d4",
      "#ebb07d",
      "#6ec5d1",
      "#f094a8",
    ];

    new Chart(barCtx, {
      type: "bar",
      data: {
        labels: payload.barChart.labels,
        datasets: [
          {
            label: "Overall Avg %",
            data: payload.barChart.values,
            backgroundColor: payload.barChart.labels.map(
              (_, idx) => softBarColors[idx % softBarColors.length]
            ),
            borderRadius: 8,
            maxBarThickness: 48,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          y: {
            beginAtZero: true,
            max: 100,
            grid: { color: "#eef2f7" },
            title: { display: true, text: "Overall Average (%)" },
          },
          x: {
            grid: { display: false },
          },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => ` Overall Avg: ${ctx.parsed.y}%`,
            },
          },
        },
      },
    });
  }

  const stripCanvas = document.getElementById("academicsStripPlotChart");
  const groupFilter = document.getElementById("stripGroupFilter");
  const emptyStrip = document.getElementById("stripGroupEmpty");
  const schools = payload.stripPlot || [];
  if (stripCanvas && groupFilter && emptyStrip) {
    const colorByStatus = {
      low: "#dc2626",
      normal: "#6b9df2",
      high: "#16a34a",
    };

    function pointsForGroup(group) {
      return schools.flatMap((school, schoolIndex) => {
        const population = school.bands.reduce((total, band) =>
          total + Object.values(band.scores_by_group[group] || {}).reduce((size, scores) => size + scores.length, 0), 0);
        return school.bands.flatMap((band) => {
          const scoresByStatus = band.scores_by_group[group];
          if (!scoresByStatus) return [];

          const scores = Object.values(scoresByStatus).flat();
          const total = scores.reduce((sum, score) => sum + score, 0);
          const meta = {
            school_id: band.school_id,
            school_name: band.school_name,
            range: band.range,
            group,
            count: scores.length,
            population,
            range_avg: Math.round((total / scores.length) * 100) / 100,
          };
          let pointIndex = 0;
          return Object.entries(scoresByStatus).flatMap(([status, values]) =>
            values.map((score) => {
              // Spread tied scores across their school without changing their y-value.
              const jitter = ((pointIndex++ * 0.61803398875 + 0.5) % 1 - 0.5) * 0.6;
              return { x: schoolIndex + jitter, y: score, meta, school, color: colorByStatus[status] };
            })
          );
        });
      });
    }

    let scatterData = pointsForGroup(groupFilter.value);
    emptyStrip.hidden = scatterData.length > 0;
    const stripChart = new Chart(stripCanvas, {
      type: "scatter",
      data: {
        datasets: [
          {
            label: "Student Scores",
            data: scatterData,
            backgroundColor: scatterData.map((point) => point.color),
            borderColor: "#ffffff",
            borderWidth: 0.5,
            pointRadius: 2.5,
            pointHoverRadius: 5,
            pointHitRadius: 5,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: "nearest", intersect: true },
        onHover: (event, elements) => {
          event.native.target.style.cursor = elements.length ? "pointer" : "default";
        },
        onClick: (_, elements) => {
          if (!elements.length) return;
          const clicked = scatterData[elements[0].index];
          if (clicked && clicked.meta) openStudentPopup(clicked.meta);
        },
        scales: {
          x: {
            type: "linear",
            min: -0.5,
            max: Math.max(schools.length, 1) - 0.5,
            afterBuildTicks: (axis) => {
              axis.ticks = schools.map((_, index) => ({ value: index }));
            },
            ticks: { callback: (index) => schools[index].school_name },
            grid: { display: false },
            title: { display: true, text: "School" },
          },
          y: {
            beginAtZero: true,
            max: 100,
            grid: { color: "#eef2f7" },
            title: { display: true, text: "Academic Average (%)" },
          },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: "#1e293b",
            padding: 12,
            cornerRadius: 8,
            callbacks: {
              title: (items) => {
                const raw = items[0].raw;
                return `${raw.meta.school_name} • Band ${raw.meta.range}%`;
              },
              label: (ctx) => {
                const p = ctx.raw.meta;
                const { median, q1, q3 } = ctx.raw.school;
                return [
                  `No. of Students: ${HorizonCount.withShare(p.count, p.population)}`,
                  `Band Avg: ${p.range_avg}%`,
                  // `School Median: ${median}% (IQR: ${q1}%–${q3}%)`,
                  `Click to view students`,
                ];
              },
            },
          },
        },
      },
    });

    groupFilter.addEventListener("change", () => {
      scatterData = pointsForGroup(groupFilter.value);
      emptyStrip.hidden = scatterData.length > 0;
      const dataset = stripChart.data.datasets[0];
      dataset.data = scatterData;
      dataset.backgroundColor = scatterData.map((point) => point.color);
      stripChart.update("none");
    });
  }

  // =========================================================
  // 3. POPUP MODAL WITH INLINE CLASS & DIVISION FILTERS
  // =========================================================
  const overlay = document.getElementById("studentModalOverlay");
  const closeBtn = document.getElementById("closeStudentModal");
  const modalTitle = document.getElementById("modalTitle");
  const modalSubtitle = document.getElementById("modalSubtitle");
  const classFilter = document.getElementById("modalClassFilter");
  const divisionFilter = document.getElementById("modalDivisionFilter");
  const tbody = document.getElementById("modalStudentTbody");

  let activeStudents = [];
  let bandRequest;

  async function openStudentPopup(bandPoint) {
    bandRequest?.abort();
    const request = new AbortController();
    bandRequest = request;
    activeStudents = [];
    modalTitle.textContent = `Percentage Range: ${bandPoint.range}%`;
    modalSubtitle.textContent = `${HorizonCount.withShare(bandPoint.count, bandPoint.population)} Students  Band Average: ${bandPoint.range_avg}%`;
    classFilter.disabled = divisionFilter.disabled = true;
    tbody.innerHTML = '<tr><td colspan="5">Loading students?</td></tr>';
    overlay.classList.add("open");
    overlay.setAttribute("aria-hidden", "false");

    const params = new URLSearchParams({
      year: overview.dataset.year,
      school: bandPoint.school_id,
      band: bandPoint.range,
      group: bandPoint.group,
    });
    try {
      const response = await fetch(`${overview.dataset.bandUrl}?${params}`, {
        cache: "no-store",
        signal: request.signal,
      });
      if (!response.ok || response.redirected) throw new Error("Student request failed");
      const data = await response.json();
      if (request.signal.aborted) return;
      activeStudents = data.students;
    } catch {
      if (!request.signal.aborted) {
        tbody.innerHTML = '<tr><td colspan="5">Unable to load students. Reopen the band to retry.</td></tr>';
      }
      return;
    }

    classFilter.disabled = divisionFilter.disabled = false;
    // Populate Class dropdown from students in this band
    const uniqueClasses = [...new Set(activeStudents.map((s) => s.class_name))].sort(
      (a, b) => a.localeCompare(b, undefined, { numeric: true })
    );
    classFilter.innerHTML = `<option value="">All</option>`;
    uniqueClasses.forEach((cls) => {
      const opt = document.createElement("option");
      opt.value = cls;
      opt.textContent = cls;
      classFilter.appendChild(opt);
    });

    divisionFilter.value = "";
    populateDivisionFilter("");
    renderModalRows();
  }

  function populateDivisionFilter(selectedClass) {
    const filteredForDiv = selectedClass
      ? activeStudents.filter((s) => s.class_name === selectedClass)
      : activeStudents;

    const uniqueDivs = [...new Set(filteredForDiv.map((s) => s.division))].sort();
    const prevDiv = divisionFilter.value;

    divisionFilter.innerHTML = `<option value="">All</option>`;
    uniqueDivs.forEach((div) => {
      const opt = document.createElement("option");
      opt.value = div;
      opt.textContent = div;
      divisionFilter.appendChild(opt);
    });

    if (uniqueDivs.includes(prevDiv)) {
      divisionFilter.value = prevDiv;
    } else {
      divisionFilter.value = "";
    }
  }

  function renderModalRows() {
    const selClass = classFilter.value;
    const selDiv = divisionFilter.value;

    const filtered = activeStudents.filter((s) => {
      if (selClass && s.class_name !== selClass) return false;
      if (selDiv && s.division !== selDiv) return false;
      return true;
    });

    tbody.innerHTML = "";

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="sa-empty-row">No students match the selected Class & Division.</td></tr>`;
      return;
    }

    filtered.forEach((stu, index) => {
      const tr = document.createElement("tr");

      let pctClass = "pct-normal";
      if (stu.outlier_type === "high") pctClass = "pct-high-outlier";
      else if (stu.outlier_type === "low") pctClass = "pct-low-outlier";

      tr.innerHTML = `
        <td>${index + 1}</td>
        <td><strong>${escapeHtml(stu.name)}</strong> <span style="font-size:11.5px; color:#6b7a90;">(${escapeHtml(stu.school_name)})</span></td>
        <td>${escapeHtml(stu.class_name)}</td>
        <td>${escapeHtml(stu.division)}</td>
        <td class="text-right ${pctClass}">${stu.percentage.toFixed(2)}%</td>
      `;
      tbody.appendChild(tr);
    });
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text ?? "";
    return div.innerHTML;
  }

  classFilter.addEventListener("change", () => {
    populateDivisionFilter(classFilter.value);
    renderModalRows();
  });

  divisionFilter.addEventListener("change", renderModalRows);

  function closeModal() {
    bandRequest?.abort();
    overlay.classList.remove("open");
    overlay.setAttribute("aria-hidden", "true");
  }

  closeBtn.addEventListener("click", closeModal);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && overlay.classList.contains("open")) {
      closeModal();
    }
  });

  // =========================================================
  // 3. STUDENT ACHIEVEMENTS CLUSTERED COLUMN CHART (FULL WIDTH)
  // =========================================================
  const achCtx = document.getElementById("schoolAchievementsClusterChart");
  if (achCtx && payload.achievementChart) {
    const ach = payload.achievementChart;
    const categories = ach.categories || [];
    const rawDatasets = ach.datasets || [];

    const clusterColors = [
      { bg: "#6b9df2", hover: "#4f86eb" },
      { bg: "#52b788", hover: "#3ca374" },
      { bg: "#9582cc", hover: "#7c67ba" },
      { bg: "#e09a5c", hover: "#cf8342" },
    ];

    const datasets = rawDatasets.map((dsItem, idx) => {
      const color = clusterColors[idx % clusterColors.length];
      return {
        label: dsItem.school_name,
        data: dsItem.data,
        achievementYear: dsItem.achievement_year,
        achievementTotal: dsItem.data.reduce((total, count) => total + count, 0),
        backgroundColor: color.bg,
        hoverBackgroundColor: color.hover,
        borderRadius: 6,
        borderSkipped: false,
        barPercentage: 0.78,
        categoryPercentage: 0.68,
        maxBarThickness: 38,
      };
    });

    new Chart(achCtx, {
      type: "bar",
      data: {
        labels: categories,
        datasets: datasets,
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: "index",
          intersect: false,
        },
        scales: {
          x: {
            grid: { display: false },
            title: {
              display: true,
              text: "Achievement Category",
              color: "#64748b",
              font: { size: 12, weight: "600" },
            },
            ticks: {
              color: "#334155",
              font: { size: 12, weight: "500" },
            },
          },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f7" },
            title: {
              display: true,
              text: "Number of Achievements",
              color: "#64748b",
              font: { size: 12, weight: "600" },
            },
            ticks: {
              precision: 0,
              color: "#64748b",
            },
          },
        },
        plugins: {
          legend: {
            display: true,
            position: "top",
            align: "end",
            labels: {
              usePointStyle: true,
              pointStyle: "circle",
              boxWidth: 8,
              boxHeight: 8,
              padding: 18,
              color: "#334155",
              font: { size: 12, weight: "600" },
            },
          },
          tooltip: {
            backgroundColor: "#1e293b",
            padding: 12,
            cornerRadius: 8,
            callbacks: {
              title: (items) => `Category: ${items[0].label}`,
              label: (ctx) => {
                const { label, achievementYear, achievementTotal } = ctx.dataset;
                const year = achievementYear && achievementYear !== overview.dataset.year
                  ? ` (${achievementYear})` : "";
                return ` ${label}${year}: ${HorizonCount.withShare(ctx.raw, achievementTotal)} achievements`;
              },
            },
          },
        },
      },
    });
  }
}

const chartLibrary = loadChartLibrary();
loadOverview().then(async () => {
  await chartLibrary;
  initCharts();
}).catch(() => {
  const status = overview.querySelector('[role="status"]');
  if (status) status.textContent = "Unable to load analytics. Reload the page to retry.";
});
