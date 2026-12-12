const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

function dashboard(nodes, data = {}) {
    const charts = [];
    const listeners = [];
    function Chart(element, config) {
        charts.push(config);
        this.data = config.data;
        this.update = () => {};
    }
    const label = ({ label, formattedValue }) => label + ": " + formattedValue;
    Chart.defaults = {
        font: {}, scale: { ticks: {}, grid: {} },
        plugins: { legend: { labels: {} }, tooltip: { callbacks: { label } } },
    };
    Chart.overrides = { doughnut: { plugins: {
        tooltip: { callbacks: { label } },
        legend: { labels: { generateLabels: chart => chart.data.labels.map((text, index) => ({ text, index })) } },
    } } };
    const context = vm.createContext({
        Chart, URLSearchParams, AbortController, dashboardData: data,
        document: {
            readyState: "loading",
            getElementById: id => nodes[id] || null,
            querySelector: () => null, querySelectorAll: () => [],
            addEventListener: (_, callback) => listeners.push(callback),
            head: { appendChild() {} }, createElement: () => ({}),
        },
    });
    context.window = context;
    const run = name => vm.runInContext(
        readFileSync(join(__dirname, "../../static/js", name + ".js"), "utf8"), context
    );
    run("count-display");
    return { context, run, charts, listeners };
}

test("Principal and Teacher chart code preserves count datasets and updates tooltips", () => {
    const config = {
        id: "pass", cfg: { type: "doughnut", data: { labels: ["Pass"], datasets: [{ data: [40] }] } },
        countTotals: [[200]],
    };
    const page = dashboard({ "pd-charts": { textContent: JSON.stringify([config]) }, pass: {} });
    page.run("principal");
    page.listeners.find(callback => callback.name === "initCharts")();
    const chart = page.charts[0];
    assert.equal(chart.data.datasets[0].data[0], 40);
    assert.equal(chart.options.plugins.legend.labels.generateLabels(chart)[0].text, "Pass: 40 (20%)");
    assert.equal(chart.options.plugins.tooltip.callbacks.label({
        raw: 40, formattedValue: "40", label: "Pass", datasetIndex: 0, dataIndex: 0,
    }), "Pass: 40 (20%)");
    assert.equal(page.context.HorizonCount.withShare(1, 32), "1 (3.13%)");
    assert.equal(page.context.HorizonCount.withShare(40, 0), "40");
    const group = { bands: [
        { range: "50-59", students: [{ percentage: 50 }] },
        { range: "60-69", students: [{ percentage: 62 }] },
    ] };
    assert.equal(page.context.principalStripTrace(group, 0, "Class 5").customdata[0][7], "1 (50%)");
});

test("Parent Overview and Extra Help use the selected child's eligible counts", () => {
    const tab = { classList: { remove() {}, add() {} } };
    const data = {
        library_data: { is_reader: true, active_books: 2, total_books: 8 },
        subject_wise_marks: [
            { subject_name: "Science", percentage: 30, total_marks: 100 },
            { subject_name: "Math", percentage: 80, total_marks: 100 },
        ],
    };
    const page = dashboard({ "tab-content": tab }, data);
    page.run("parent");
    page.listeners[0]();
    assert.ok(tab.innerHTML.includes("2 (25%)"));
    assert.match(tab.innerHTML, /title="1 subjects below the pass mark">1<\/div>/);
    assert.match(tab.innerHTML, /title="0 of 0 tracked subjects">0<\/div>/);
    vm.runInContext('HorizonsDash.showTab("extra-help")', page.context);
    assert.ok(tab.innerHTML.includes("1 (50%)"));
    data.subject_wise_marks.push({ subject_name: "No marks", percentage: 0, total_marks: 0 });
    vm.runInContext('HorizonsDash.showTab("overview")', page.context);
    assert.ok(!tab.innerHTML.includes("2 (66.67%)"));
});

test("Superadmin score-band hover and AJAX popup use the selected group", () => {
    let change;
    const filter = { value: "all", addEventListener(_, callback) { change = callback; } };
    const payload = { stripPlot: [{ school_name: "School", bands: [
        { school_id: 5, range: "50-59", scores_by_group: { all: { normal: [50] }, primary: { normal: [50] } } },
        { scores_by_group: { all: { normal: [63, 64, 65] }, primary: { normal: [63] } } },
    ] }] };
    const modalSubtitle = {};
    const modalControl = () => ({ addEventListener() {} });
    const page = dashboard({
        saOverview: { dataset: { year: "2025-26", bandUrl: "/band/" } },
        academicsStripPlotChart: {}, stripGroupFilter: filter,
        stripGroupEmpty: {}, saChartData: { textContent: JSON.stringify(payload) },
        modalTitle: {}, modalSubtitle, modalStudentTbody: {},
        modalClassFilter: modalControl(), modalDivisionFilter: modalControl(),
        closeStudentModal: modalControl(),
        studentModalOverlay: { ...modalControl(), classList: { add() {} }, setAttribute() {} },
    });
    let requested;
    page.context.fetch = url => {
        requested = url;
        return Promise.resolve({ ok: true, json: async () => ({ students: [] }) });
    };
    page.run("superadmin");
    vm.runInContext("initCharts()", page.context);
    const chart = page.charts[0];
    const tooltip = () => chart.options.plugins.tooltip.callbacks.label({
        raw: chart.data.datasets[0].data[0],
    })[0];
    assert.equal(tooltip(), "No. of Students: 1 (25%)");
    filter.value = "primary";
    change();
    assert.equal(tooltip(), "No. of Students: 1 (50%)");
    chart.options.onClick(null, [{ index: 0 }]);
    assert.ok(modalSubtitle.textContent.startsWith("1 (50%) Students"));
    assert.equal(requested, "/band/?year=2025-26&school=5&band=50-59&group=primary");
});

test("Admin achievement tooltips use the award records for each school", () => {
    const payload = { achievementChart: { categories: ["Music", "Sport"], datasets: [
        { school_name: "North", achievement_year: "2026-2027", data: [2, 6] },
        { school_name: "South", achievement_year: "2025-2026", data: [2, 2] },
        { school_name: "West", data: [0, 0] },
    ] } };
    const page = dashboard({
        saOverview: { dataset: { year: "2026-2027" } }, schoolAchievementsClusterChart: {},
        ...Object.fromEntries(["modalClassFilter", "modalDivisionFilter", "closeStudentModal", "studentModalOverlay"]
            .map(id => [id, { addEventListener() {} }])),
        saChartData: { textContent: JSON.stringify(payload) },
    });
    page.run("superadmin");
    vm.runInContext("initCharts()", page.context);
    const chart = page.charts[0];
    const label = chart.options.plugins.tooltip.callbacks.label;
    assert.equal(label({ dataset: chart.data.datasets[0], raw: 2 }), " North: 2 (25%) achievements");
    assert.equal(label({ dataset: chart.data.datasets[1], raw: 2 }), " South (2025-2026): 2 (50%) achievements");
    assert.equal(label({ dataset: chart.data.datasets[2], raw: 0 }), " West: 0 achievements");
});

test("Principal achievement bars keep category and division ticks and reveal counts on hover", () => {
    for (const [label, title, value] of [["Robotics", "Category", "Value"], ["A", "Division", "Achievements"]]) {
        const config = {
            id: "awards", cfg: {
                type: "bar",
                data: { labels: [label], datasets: [{ data: [18] }] },
                options: { scales: { x: {}, y: {} } },
            },
            countTotals: [[98]], countTooltip: { title, value },
        };
        const page = dashboard({ "pd-charts": { textContent: JSON.stringify([config]) }, awards: {} });
        page.run("principal");
        page.listeners.find(callback => callback.name === "initCharts")();
        const chart = page.charts[0];
        const point = { label, raw: 18, datasetIndex: 0, dataIndex: 0 };
        const tooltip = chart.options.plugins.tooltip.callbacks;
        assert.equal(chart.data.labels[0], label);
        assert.equal(chart.options.scales.x.ticks.callback, undefined);
        assert.equal(tooltip.title([point]), title + ": " + label);
        assert.equal(tooltip.label(point), value + ": 18 (18.37%)");
    }
});

test("Parent achievement categories are discovered from filtered records", () => {
    const tab = { classList: { remove() {}, add() {} } };
    const page = dashboard({ "tab-content": tab }, { achievements: [
        { category: "Robotics & Design", title: "Award" },
        { category: "Robotics & Design", title: "Award" },
        { category: "Music", title: "Award" },
    ] });
    page.run("parent");
    page.listeners[0]();
    vm.runInContext('HorizonsDash.showTab("achievements")', page.context);
    assert.ok(tab.innerHTML.includes("Robotics &amp; Design &middot; 2 (66.67%)"));
    assert.ok(tab.innerHTML.includes("Music &middot; 1 (33.33%)"));
});

test("School pass doughnut widens only a subpixel-scale arc and preserves the original counts", () => {
    const title = "Students Who Passed and Those Below the Pass Mark";
    for (const [values, expected] of [
        [[2465, 3], ["2,465 (99.88%)", "3 (0.12%)"]],
        [[2465, 30], ["2,465 (98.8%)", "30 (1.2%)"]],
        [[2468, 0], ["2,468 (100%)", "0 (0%)"]],
    ]) {
        const labels = ["Pass", "Below pass"];
        const config = {
            id: "c2", title,
            cfg: { type: "doughnut", data: { labels, datasets: [{ data: values }] } },
            countTotals: [values.map(() => values[0] + values[1])],
        };
        const control = { ...config, id: "other", title: "Other doughnut" };
        const page = dashboard({ "pd-charts": { textContent: JSON.stringify([config, control]) }, c2: {}, other: {} });
        page.run("principal");
        page.listeners.find(callback => callback.name === "initCharts")();
        const [chart, other] = page.charts;
        const dataset = chart.data.datasets[0];
        assert.deepEqual(Array.from(dataset.data), values);
        assert.deepEqual(Array.from(dataset.backgroundColor.slice(0, 2)),
            Array.from(other.data.datasets[0].backgroundColor.slice(0, 2)));
        assert.equal(dataset.borderWidth, 0);
        assert.equal(dataset.hoverBorderWidth, 0);
        assert.equal(dataset.spacing, 0);
        assert.equal(other.data.datasets[0].borderWidth, 3);
        assert.equal(other.plugins, undefined);
        const start = -Math.PI / 2;
        const end = start + 2 * Math.PI;
        const trueAngle = 2 * Math.PI * values[1] / (values[0] + values[1]);
        const originalBoundary = end - trueAngle;
        const arc = (startAngle, endAngle) => ({
            startAngle, endAngle, circumference: endAngle - startAngle, innerRadius: 62, outerRadius: 100,
            getProps() { return this; },
        });
        const first = arc(start, originalBoundary);
        const last = arc(originalBoundary, end);
        const controller = { updateElement: (element, index, changes) => Object.assign(element, changes) };
        const chartAPI = { getDataVisibility: () => true };
        chart.plugins[0].afterDatasetUpdate(chartAPI, { index: 0, meta: { data: [first, last], controller } });
        assert.equal(first.startAngle, start);
        assert.equal(last.endAngle, end);
        assert.equal(first.endAngle, last.startAngle);
        assert.equal(last.innerRadius, first.innerRadius);
        assert.equal(last.outerRadius, first.outerRadius);
        assert.ok(Math.abs(first.circumference + last.circumference - 2 * Math.PI) < 1e-9);
        if (values[1] === 3) {
            assert.equal(last.circumference, 3 / last.innerRadius);
        } else {
            assert.ok(Math.abs(last.circumference - trueAngle) < 1e-9);
        }
        const { callbacks, displayColors } = chart.options.plugins.tooltip;
        assert.equal(displayColors, false);
        assert.deepEqual(Object.keys(callbacks).sort(), ["label", "title"]);
        values.forEach((raw, i) => {
            const point = { raw, label: labels[i], datasetIndex: 0, dataIndex: i };
            assert.equal(callbacks.title([point]), labels[i]);
            assert.equal(callbacks.label(point), expected[i]);
        });
        const legend = chart.options.plugins.legend.labels.generateLabels(chart);
        assert.equal(legend[0].text, "Pass: " + expected[0].replace(",", ""));
        assert.equal(legend[1].text, "Below pass: " + expected[1]);
    }
});
