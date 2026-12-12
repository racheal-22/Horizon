// =====================================================
// HORIZON - CENTRALIZED DASHBOARD JAVASCRIPT
// Page interactions initialize independently of charts.
// Chart rendering runs only when chart data and Chart.js exist.
// =====================================================

(function () {

    function onReady(callback) {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", callback, { once: true });
        } else {
            callback();
        }
    }


    // =====================================================
    // REMEDIAL SUPPORT TABLE FILTERS
    // INITIALIZE ONCE - OUTSIDE CHART LOOP
    // =====================================================

    function initRemedialTableFilters() {

        var table = document.getElementById("remedialStudentsTable");

        if (!table) return;

        var divisionFilter = document.getElementById("divisionFilter");
        var subjectFilter = document.getElementById("subjectFilter");

        if (!divisionFilter || !subjectFilter) return;

        var rows = table.querySelectorAll("tbody tr");


        // POPULATE DROPDOWN FILTERS

        function populateFilter(select, columnIndex) {

            var values = new Set();

            rows.forEach(function (row) {

                var cell = row.cells[columnIndex];

                if (cell) {

                    var value = cell.textContent.trim();

                    if (value) {
                        values.add(value);
                    }

                }

            });


            Array.from(values)
                .sort()
                .forEach(function (value) {

                    var option = document.createElement("option");

                    option.value = value;
                    option.textContent = value;

                    select.appendChild(option);

                });

        }


        // Division column = index 2
        populateFilter(divisionFilter, 2);

        // Subject column = index 3
        populateFilter(subjectFilter, 3);


        // FILTER TABLE

        function filterTable() {

            var selectedDivision = divisionFilter.value;
            var selectedSubject = subjectFilter.value;


            rows.forEach(function (row) {

                var division = row.cells[2].textContent.trim();
                var subject = row.cells[3].textContent.trim();


                var divisionMatch =
                    !selectedDivision ||
                    division === selectedDivision;


                var subjectMatch =
                    !selectedSubject ||
                    subject === selectedSubject;


                row.style.display =
                    divisionMatch && subjectMatch
                        ? ""
                        : "none";

            });

        }


        // EVENT LISTENERS

        divisionFilter.addEventListener(
            "change",
            filterTable
        );

        subjectFilter.addEventListener(
            "change",
            filterTable
        );

    }


    // =====================================================
    // STUDENT ACHIEVEMENTS TYPE FILTER
    // =====================================================

    function initAchievementTypeFilter() {

        const typeFilter = document.getElementById("achievementTypeFilter");

        if (!typeFilter) return;

        typeFilter.addEventListener("change", function () {

            const url = new URL(window.location.href);

            if (this.value) {
                url.searchParams.set("achievement_category", this.value);
            } else {
                url.searchParams.delete("achievement_category");
            }

            window.location.href = url.toString();

        });

    }


    // =====================================================
    // MOBILE SIDEBAR TOGGLE
    // =====================================================

    function initMobileSidebar() {

        const menuBtn = document.getElementById("pdMobileMenuBtn");
        const sidebarOverlay = document.getElementById("pdSidebarOverlay");

        if (!menuBtn || !sidebarOverlay) return;


        function openSidebar() {

            document.body.classList.add("pd-sidebar-open");

            menuBtn.setAttribute("aria-expanded", "true");

            document.body.style.overflow = "hidden";

        }


        function closeSidebar() {

            document.body.classList.remove("pd-sidebar-open");

            menuBtn.setAttribute("aria-expanded", "false");

            document.body.style.overflow = "";

        }


        // TOGGLE SIDEBAR

        menuBtn.addEventListener("click", function () {

            if (document.body.classList.contains("pd-sidebar-open")) {
                closeSidebar();
            } else {
                openSidebar();
            }

        });


        // CLOSE WHEN CLICKING OUTSIDE SIDEBAR

        sidebarOverlay.addEventListener("click", closeSidebar);


        // CLOSE WHEN PRESSING ESCAPE

        document.addEventListener("keydown", function (event) {

            if (event.key === "Escape") {
                closeSidebar();
            }

        });


        // CLOSE AFTER SELECTING NAVIGATION LINK

        document.querySelectorAll(".pd-sidebar a").forEach(function (link) {

            link.addEventListener("click", closeSidebar);

        });


        // CLOSE WHEN RETURNING TO DESKTOP WIDTH

        window.addEventListener("resize", function () {

            if (window.innerWidth > 760) {
                closeSidebar();
            }

        });

    }



    // =====================================================
    // CHART INITIALIZATION
    // =====================================================

    function initCharts() {

        var el = document.getElementById("pd-charts");

        if (!el || !window.Chart) return;




        // SOFT LIGHT COLOUR PALETTE

        var palette = [
            {
                fill: "#91B1E5",
                line: "#527DBB"
            },
            {
                fill: "#91CDB5",
                line: "#478F70"
            },
            {
                fill: "#C4A9DF",
                line: "#8266A8"
            },
            {
                fill: "#E5C181",
                line: "#B58738"
            },
            {
                fill: "#DDA2AC",
                line: "#B96B79"
            },
            {
                fill: "#91C5D5",
                line: "#508DA3"
            }
        ];


        // ==========================================
        // GLOBAL CHART TYPOGRAPHY
        // ==========================================

        Chart.defaults.font.family = "Nunito, system-ui, sans-serif";
        Chart.defaults.font.size = 12;
        Chart.defaults.color = "#52627D";


        // ==========================================
        // GLOBAL GRIDLINES
        // ==========================================

        Chart.defaults.borderColor = "#E5EAF2";


        // ==========================================
        // GLOBAL LEGEND
        // ==========================================

        Chart.defaults.plugins.legend.labels.color = "#43536F";

        Chart.defaults.plugins.legend.labels.font = {
            family: "Nunito",
            size: 12,
            weight: "600"
        };


        // ==========================================
        // GLOBAL TOOLTIP
        // ==========================================

        Chart.defaults.plugins.tooltip.backgroundColor = "#FFFFFF";
        Chart.defaults.plugins.tooltip.titleColor = "#263858";
        Chart.defaults.plugins.tooltip.bodyColor = "#52627D";
        Chart.defaults.plugins.tooltip.borderColor = "#DFE6F0";
        Chart.defaults.plugins.tooltip.borderWidth = 1;
        Chart.defaults.plugins.tooltip.padding = 12;
        Chart.defaults.plugins.tooltip.cornerRadius = 9;
        Chart.defaults.plugins.tooltip.displayColors = true;


        // ==========================================
        // GLOBAL AXIS LABELS
        // ==========================================

        Chart.defaults.scale.ticks.color = "#71809A";
        Chart.defaults.scale.grid.color = "#E9EDF4";


        // ==========================================
        // LOAD ALL SERVER CONFIGURED CHARTS
        // ==========================================

        var chartConfigs;

        try {
            chartConfigs = JSON.parse(el.textContent);
        } catch (error) {
            console.error("Unable to parse dashboard chart data:", error);
            return;
        }


        chartConfigs.forEach(function (c) {

            var cv = document.getElementById(c.id);

            if (!cv) return;

            var cfg = c.cfg;

            if (!cfg || !cfg.data) return;

            var type = cfg.type || "bar";

            var datasets = cfg.data.datasets || [];
            const isPassChart = type === "doughnut" && c.id === "c2" &&
                c.title === "Students Who Passed and Those Below the Pass Mark";


            // ==========================================
            // APPLY DEFAULT COLOURS
            // ==========================================

            datasets.forEach(function (ds, index) {

                if (c.useDatasetColors) return;

                var color = palette[index % palette.length];

                if (
                    type === "pie" ||
                    type === "doughnut" ||
                    type === "polarArea"
                ) {

                    ds.backgroundColor = palette.map(function (p) {
                        return p.fill;
                    });

                    ds.borderColor = "#FFFFFF";
                    // A white stroke on either arc can cover a thin below-pass slice.
                    ds.borderWidth = isPassChart ? 0 : 3;
                    ds.hoverBorderColor = "#FFFFFF";
                    if (isPassChart) {
                        ds.hoverBorderWidth = 0;
                        ds.spacing = 0;
                    }

                } else if (type === "line") {

                    ds.borderColor = color.line;
                    ds.backgroundColor = color.fill;

                    ds.pointBackgroundColor = color.line;
                    ds.pointBorderColor = "#FFFFFF";
                    ds.pointBorderWidth = 2;

                    ds.pointRadius = 4;
                    ds.pointHoverRadius = 6;

                    ds.tension = 0.35;

                } else {

                    ds.backgroundColor = color.fill;
                    ds.borderColor = color.line;
                    ds.borderWidth = 1;

                    ds.hoverBackgroundColor = color.line;

                }

            });


            // ==========================================
            // CONDITIONAL COLOURS
            // HIGHEST-PERFORMING DIVISIONS
            // REMEDIAL SUPPORT
            // ==========================================

            if (
                (
                    c.title === "Highest-Performing Divisions" ||
                    c.title === "Subjects Where Students Need the Most Support"
                ) &&
                type === "bar"
            ) {

                datasets.forEach(function (ds) {

                    var values = ds.data.map(Number);

                    var min = Math.min.apply(null, values);
                    var max = Math.max.apply(null, values);

                    var range = max - min;


                    var normalColors = values.map(function (value) {

                        var score = range === 0
                            ? 1
                            : (value - min) / range;

                        if (score >= 0.75) return "#32CD32";
                        if (score >= 0.50) return "#00FF00";
                        if (score >= 0.25) return "#98FB98";
                        if (score > 0) return "#F2C5C8";

                        return "#DDA2AC";

                    });


                    var hoverColors = values.map(function (value) {

                        var score = range === 0
                            ? 1
                            : (value - min) / range;

                        if (score >= 0.75) return "#32CD32";
                        if (score >= 0.50) return "#00FF00";
                        if (score >= 0.25) return "#98FB98";
                        if (score > 0) return "#E8AEB4";

                        return "#CE8994";

                    });


                    ds.backgroundColor = normalColors;
                    ds.hoverBackgroundColor = hoverColors;

                    ds.borderColor = normalColors;
                    ds.hoverBorderColor = hoverColors;

                    ds.borderWidth = 1;
                    ds.hoverBorderWidth = 2;

                });

            }


            // ==========================================
            // MERGE EXISTING OPTIONS
            // ==========================================

            cfg.options = Object.assign(
                {},
                cfg.options || {},
                {
                    responsive: true,
                    maintainAspectRatio: false
                }
            );


            cfg.options.plugins = cfg.options.plugins || {};

            cfg.options.plugins.tooltip =
                cfg.options.plugins.tooltip || {};


            // ==========================================
            // SUBJECT PERFORMANCE ACROSS DIVISIONS
            // DIVISION-SPECIFIC COLOURS
            // ==========================================

            if (c.title === "Subject Performance Across Divisions") {

                var divisionColors = [
                    "#7FA6E0", // Division A
                    "#72BFA3", // Division B
                    "#B39DDB", // Division C
                    "#E6B66D", // Division D
                    "#D995A5", // Division E
                    "#80C4D6", // Division F
                    "#91B5E8", // Division G
                    "#82C9B0"  // Division H
                ];


                cfg.data.datasets.forEach(function (dataset, index) {

                    var color = divisionColors[index % divisionColors.length];

                    dataset.backgroundColor = color;
                    dataset.borderColor = color;
                    dataset.borderWidth = 1;

                });


                // ==========================================
                // CUSTOM TOOLTIP
                // SHOW ALL DIVISIONS FOR HOVERED SUBJECT
                // DESCENDING ORDER
                // ==========================================

                cfg.options.plugins.tooltip = {

                    enabled: true,

                    mode: "index",

                    intersect: false,

                    displayColors: true,

                    backgroundColor: "#FFFFFF",
                    titleColor: "#263858",
                    bodyColor: "#52627D",
                    borderColor: "#DFE6F0",
                    borderWidth: 1,

                    padding: 12,
                    cornerRadius: 9,

                    callbacks: {

                        // Subject name
                        title: function (items) {

                            if (!items.length) return "";

                            return cfg.data.labels[items[0].dataIndex];

                        },


                        // All divisions sorted by marks
                        label: function () {

                            return "";

                        },


                        beforeBody: function (items) {

                            if (!items.length) return [];

                            var subjectIndex = items[0].dataIndex;

                            var divisions = cfg.data.datasets.map(function (dataset, index) {

                                return {

                                    division: dataset.label,

                                    marks: Number(dataset.data[subjectIndex]),

                                    color: divisionColors[index % divisionColors.length]

                                };

                            });


                            // Sort highest to lowest
                            divisions.sort(function (a, b) {

                                return b.marks - a.marks;

                            });


                            // Return all divisions
                            return divisions.map(function (division) {

                                return division.division + ": " +
                                    division.marks.toFixed(1) + "%";

                            });

                        }

                    }

                };

            }


            // ==========================================
            // REMEDIAL SUPPORT TOOLTIP
            // ==========================================

            if (c.title === "Subjects Where Students Need the Most Support") {

                cfg.options.plugins.tooltip.callbacks =
                    cfg.options.plugins.tooltip.callbacks || {};

                cfg.options.plugins.tooltip.callbacks.label = function (context) {

                    return "No. of Students: " + context.parsed.y;

                };

            }


            // ==========================================
            // STANDARDIZE AXIS COLOURS
            // ==========================================

            if (cfg.options.scales) {

                Object.keys(cfg.options.scales).forEach(function (axis) {

                    var scale = cfg.options.scales[axis];

                    scale.grid = Object.assign(
                        {
                            color: "#E9EDF4",
                            drawBorder: false
                        },
                        scale.grid || {}
                    );


                    scale.ticks = Object.assign(
                        {
                            color: "#71809A"
                        },
                        scale.ticks || {}
                    );

                });

            }


            // ==========================================
            // REDUCE X-AXIS LABELS
            // ONLY AVERAGE % BY EXAMINATION
            // ==========================================

            if (c.id === "c3" && cfg.options.scales) {

                var xAxis = cfg.options.scales.x;

                if (xAxis) {

                    xAxis.ticks = Object.assign(
                        {},
                        xAxis.ticks || {},
                        {
                            font: {
                                size: 7
                            }
                        }
                    );

                }

            }


            // ==========================================
            // MOBILE CHART TYPOGRAPHY
            // ==========================================

            if (
                window.matchMedia &&
                window.matchMedia("(max-width: 600px)").matches
            ) {

                if (
                    cfg.options.plugins.legend &&
                    cfg.options.plugins.legend.labels
                ) {

                    cfg.options.plugins.legend.labels.font =
                        Object.assign(
                            {},
                            cfg.options.plugins.legend.labels.font || {},
                            {
                                size: 10
                            }
                        );

                }


                if (cfg.options.scales) {

                    Object.keys(cfg.options.scales).forEach(function (axis) {

                        var mobileScale = cfg.options.scales[axis];

                        mobileScale.ticks = Object.assign(
                            {},
                            mobileScale.ticks || {},
                            {
                                font: Object.assign(
                                    {},
                                    mobileScale.ticks &&
                                    mobileScale.ticks.font || {},
                                    {
                                        size: 9
                                    }
                                )
                            }
                        );

                    });

                }

            }


            // ==========================================
            // RENDER CHART
            // ==========================================

            if (c.countTotals) {
                const { plugins, scales } = cfg.options;
                if (cfg.type === "doughnut" && plugins.legend?.display !== false) {
                    plugins.legend ||= {};
                    plugins.legend.labels ||= {};
                    plugins.legend.labels.generateLabels = chart => HorizonCount.doughnutLabels(chart, c.countTotals[0]);
                } else if (!c.countTooltip && cfg.type === "bar" && cfg.data.datasets.length === 1) {
                    const axis = scales?.[cfg.options.indexAxis || "x"];
                    if (axis) {
                        axis.ticks ||= {};
                        axis.ticks.callback = function (index) {
                            const count = cfg.data.datasets[0].data[index];
                            return `${this.getLabelForValue(index)}: ${HorizonCount.withShare(count, c.countTotals[0][index])}`;
                        };
                    }
                }

                const callbacks = plugins.tooltip.callbacks ||= {};
                if (isPassChart) {
                    plugins.tooltip.displayColors = false;
                    callbacks.title = ([point]) => point?.label ?? "";
                    callbacks.label = ({ raw, datasetIndex, dataIndex }) => {
                        const display = HorizonCount.withShare(raw, c.countTotals[datasetIndex]?.[dataIndex]);
                        return Number.isSafeInteger(raw)
                            ? raw.toLocaleString("en-US") + display.slice(String(raw).length)
                            : display;
                    };
                } else if (c.countTooltip) {
                    callbacks.title = ([point]) => `${c.countTooltip.title}: ${point.label}`;
                    callbacks.label = point => {
                        const total = c.countTotals[point.datasetIndex]?.[point.dataIndex];
                        return `${c.countTooltip.value}: ${HorizonCount.withShare(point.raw, total)}`;
                    };
                } else {
                    const label = callbacks.label || Chart.overrides[cfg.type]?.plugins?.tooltip?.callbacks?.label
                        || Chart.defaults.plugins.tooltip.callbacks.label;
                    callbacks.label = function (context) {
                        const original = label.call(this, context);
                        const total = c.countTotals[context.datasetIndex]?.[context.dataIndex];
                        const display = HorizonCount.withShare(context.raw, total);
                        if (display === String(context.raw) || typeof original !== "string") return original;
                        const suffix = display.slice(String(context.raw).length);
                        return original.endsWith(context.formattedValue) || original.endsWith(String(context.raw))
                            ? original + suffix : original;
                    };
                }
            }

            if (isPassChart) {
                cfg.plugins ||= [];
                cfg.plugins.push({
                    id: "belowPassMinimumArc",
                    afterDatasetUpdate(chart, { index, meta, mode }) {
                        if (index !== 0 || !chart.getDataVisibility(0) || !chart.getDataVisibility(1)) return;
                        const [pass, below] = meta.data;
                        if (!pass || !below) return;

                        // Use Chart.js's final geometry so this also works during animations.
                        const first = pass.getProps(["startAngle", "circumference"], true);
                        const last = below.getProps(["endAngle", "circumference", "innerRadius"], true);
                        if (!(first.circumference > 0 && last.circumference > 0 && last.innerRadius > 0)) return;
                        const minimumAngle = Math.min(3 / last.innerRadius, (last.endAngle - first.startAngle) / 2);
                        if (last.circumference >= minimumAngle) return;

                        // Move the shared boundary only. The counts, full sweep and radii stay the same.
                        const boundary = last.endAngle - minimumAngle;
                        meta.controller.updateElement(pass, 0, {
                            endAngle: boundary,
                            circumference: boundary - first.startAngle,
                        }, mode);
                        meta.controller.updateElement(below, 1, {
                            startAngle: boundary,
                            circumference: minimumAngle,
                        }, mode);
                    },
                });
            }

            new Chart(cv, cfg);

        });

    }


    // =====================================================
    // INITIALIZE PAGE FEATURES ON EVERY DASHBOARD PAGE
    // INCLUDING PAGES WITHOUT CHARTS
    // =====================================================

    onReady(initMobileSidebar);

    onReady(initAchievementTypeFilter);

    onReady(initRemedialTableFilters);

    onReady(initCharts);

})();




function principalStripPopulation(group) {
    return group.bands.reduce((total, band) => total + band.students.length, 0);
}

function principalStripTrace(group, groupIndex, label, subject = "") {
    const colors = { "High Outlier": "#16A36A", "Low Outlier": "#D94F59", Normal: "#6b9df2" };
    const trace = {
        type: "scatter",
        mode: "markers",
        name: label,
        x: [],
        y: [],
        customdata: [],
        marker: { color: [], size: 6, opacity: 0.9, line: { color: "#FFFFFF", width: 0.5 } },
        showlegend: false,
        hovertemplate:
            "<b>%{customdata[6]}</b>" +
            "<br>Percentage range: %{customdata[0]}" +
            "<br>Students in range: %{customdata[7]}" +
            "<br>Range average: %{customdata[2]:.1f}%" +
            "<br><br><i>Click to view student details</i>" +
            "<extra></extra>"
    };

    const population = principalStripPopulation(group);
    group.bands.forEach(function (band, bandIndex) {
        const details = [
            band.range, band.students.length, band.range_average,
            groupIndex, bandIndex, subject, label,
            HorizonCount.withShare(band.students.length, population)
        ];

        band.students.forEach(function (student, index) {
            // Spread tied scores horizontally while preserving their actual y-value.
            const offset = ((index * 0.61803398875 + 0.5) % 1 - 0.5) * 0.6;
            trace.x.push(groupIndex + 1 + offset);
            trace.y.push(student.percentage);
            trace.marker.color.push(colors[student.category]);
            trace.customdata.push(details);
        });
    });

    return trace;
}

/* =====================================================
   SUBJECT STRENGTH - INTERACTIVE STRIP PLOT
   Percentage bands + IQR-based point colours
   ===================================================== */

(function () {
    function initSubjectStripPlot() {
        const chartElement = document.getElementById("subjectStripPlotChart");
        const filter = document.getElementById("subjectStripPlotFilter");
        const dataElement = document.getElementById("subject-strip-data");

        if (!chartElement || !filter || !dataElement || !window.Plotly) return;

        let allData;

        try {
            allData = JSON.parse(dataElement.textContent);
        } catch (error) {
            console.error("Unable to parse subject strip plot data:", error);
            return;
        }

        function showStudentPopup(band, divisionName, population) {
            const { range: percentageRange, range_average: rangeAverage, students } = band;
            const count = students.length;

            let modal = document.getElementById("studentPointModal");

            if (!modal) {
                modal = document.createElement("div");
                modal.id = "studentPointModal";
                modal.className = "pd-student-modal";

                modal.innerHTML = `
                    <div class="pd-student-modal-card">
                        <div class="pd-student-modal-header">
                            <div>
                                <h3>Student Performance Details</h3>
                                <p class="pd-student-modal-subtitle"></p>
                            </div>

                            <button type="button"
                                    class="pd-student-modal-close"
                                    aria-label="Close popup">&times;</button>
                        </div>

                        <div class="pd-student-modal-summary"></div>

                        <div class="pd-student-modal-table-wrap">
                            <table class="pd-student-modal-table">
                                <thead>
                                    <tr>
                                        <th>Student Name</th>
                                        <th>Division</th>
                                        <th>Percentage</th>
                                    </tr>
                                </thead>
                                <tbody></tbody>
                            </table>
                        </div>
                    </div>
                `;

                document.body.appendChild(modal);

                modal.querySelector(".pd-student-modal-close")
                    .addEventListener("click", function () {
                        modal.classList.remove("is-open");
                    });

                modal.addEventListener("click", function (event) {
                    if (event.target === modal) {
                        modal.classList.remove("is-open");
                    }
                });

                document.addEventListener("keydown", function (event) {
                    if (event.key === "Escape") {
                        modal.classList.remove("is-open");
                    }
                });
            }

            modal.querySelector(".pd-student-modal-subtitle").textContent =
                divisionName + " | " + percentageRange;

            modal.querySelector(".pd-student-modal-summary").textContent =
                HorizonCount.withShare(count, population) + " students in " + percentageRange +
                " | Range Average: " + rangeAverage.toFixed(1) + "%";

            const tbody = modal.querySelector("tbody");
            tbody.replaceChildren();

            const sortedStudents = [...students].sort((a, b) => b.percentage - a.percentage);

            sortedStudents.forEach(function (student) {

                const tr = document.createElement("tr");

                const nameCell = document.createElement("td");
                nameCell.textContent = student.name;

                const divisionCell = document.createElement("td");
                divisionCell.textContent = divisionName;

                const percentageCell = document.createElement("td");
                const percentageValue = document.createElement("span");

                percentageValue.textContent =
                    student.percentage.toFixed(1) + "%";

                // Preserve individual IQR colours.
                if (student.category === "Low Outlier") {
                    percentageValue.classList.add("pd-category-low");
                } else if (student.category === "High Outlier") {
                    percentageValue.classList.add("pd-category-high");
                }

                percentageCell.appendChild(percentageValue);

                tr.append(
                    nameCell,
                    divisionCell,
                    percentageCell
                );

                tbody.appendChild(tr);

            });

            modal.classList.add("is-open");
        }

        function renderStripPlot(subject) {
            const divisions = allData[subject] || [];
            const traces = divisions.map((division, index) =>
                principalStripTrace(division, index, "Division " + division.division, subject)
            );

            const layout = {
                autosize: true,
                height: 430,
                margin: {
                    l: 55,
                    r: 25,
                    t: 25,
                    b: 65
                },
                paper_bgcolor: "#FFFFFF",
                plot_bgcolor: "#FFFFFF",
                hovermode: "closest",

                xaxis: {
                    title: "Division",
                    type: "linear",
                    tickmode: "array",
                    tickvals: divisions.map((division, index) => index + 1),
                    ticktext: divisions.map(
                        division => "Division " + division.division
                    ),
                    range: [0.5, divisions.length + 0.5],
                    showgrid: false,
                    zeroline: false
                },

                yaxis: {
                    title: "Student Average (%)",
                    range: [0, 100],
                    dtick: 10,
                    gridcolor: "#E9EDF4",
                    zeroline: false
                },

                font: {
                    family: "Nunito, sans-serif",
                    size: 12,
                    color: "#52627D"
                },

                hoverlabel: {
                    bgcolor: "#FFFFFF",
                    bordercolor: "#DCE4F0",
                    font: {
                        family: "Nunito, sans-serif",
                        size: 12,
                        color: "#263858"
                    },
                    align: "left",
                    namelength: -1
                },

                showlegend: false
            };

            Plotly.react(
                chartElement,
                traces,
                layout,
                {
                    responsive: true,
                    displayModeBar: false
                }
            ).then(function () {
                if (!chartElement._studentPopupHandlerAdded) {
                    chartElement.on("plotly_click", function (eventData) {
                        if (!eventData.points || !eventData.points.length) {
                            return;
                        }

                        const clickedPoint = eventData.points[0];

                        if (!clickedPoint.customdata) return;

                        const [, , , divisionIndex, bandIndex, clickedSubject] = clickedPoint.customdata;
                        const division = allData[clickedSubject][divisionIndex];
                        showStudentPopup(division.bands[bandIndex], "Division " + division.division, principalStripPopulation(division));
                    });

                    chartElement._studentPopupHandlerAdded = true;
                }
            }).catch(function (error) {
                console.error("Subject strip plot rendering error:", error);
            });
        }

        filter.addEventListener("change", function () {
            renderStripPlot(this.value);
        });

        renderStripPlot(filter.value);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initSubjectStripPlot);
    } else {
        initSubjectStripPlot();
    }
})();






/* =====================================================
   SCHOOL ANALYSIS - INTERACTIVE CLASS-WISE STRIP PLOT
   Percentage ranges + IQR-based point colours
   ===================================================== */

(function () {

    function initSchoolClassStripPlot() {

        const chartElement = document.getElementById(
            "schoolClassStripPlot"
        );

        const dataElement = document.getElementById(
            "class-strip-data"
        );

        if (!chartElement || !dataElement || !window.Plotly) {
            return;
        }

        let classData;

        try {
            classData = JSON.parse(dataElement.textContent);
        } catch (error) {
            console.error(
                "Unable to parse school strip plot data:",
                error
            );
            return;
        }

        if (!classData || !classData.length) return;


        function showStudentPopup(band, className, population) {
            const { range: percentageRange, range_average: rangeAverage, students } = band;
            const count = students.length;

            let modal = document.getElementById(
                "schoolClassStudentModal"
            );


            // Create popup only once
            if (!modal) {

                modal = document.createElement("div");

                modal.id = "schoolClassStudentModal";
                modal.className = "pd-student-modal";

                modal.innerHTML = `
                    <div class="pd-student-modal-card">

                        <div class="pd-student-modal-header">

                            <div>
                                <h3>Student Performance Details</h3>
                                <p class="pd-student-modal-subtitle"></p>
                            </div>

                            <button type="button"
                                    class="pd-student-modal-close"
                                    aria-label="Close popup">
                                &times;
                            </button>

                        </div>

                        <div class="pd-student-modal-summary"></div>

                        <div class="pd-student-modal-table-wrap">

                            <table class="pd-student-modal-table">

                                <thead>
                                    <tr>
                                        <th>Student Name</th>
                                        <th>Class</th>

                                        <th>
                                            <div class="pd-division-header">
                                                <span>Division</span>

                                                <select id="schoolPopupDivisionFilter"
                                                        class="pd-division-select"
                                                        aria-label="Filter by division">
                                                    <option value="">All</option>
                                                </select>
                                            </div>
                                        </th>

                                        <th>Percentage</th>
                                    </tr>
                                </thead>

                                <tbody></tbody>

                            </table>

                        </div>

                    </div>
                `;

                document.body.appendChild(modal);


                // Close button
                modal.querySelector(
                    ".pd-student-modal-close"
                ).addEventListener("click", function () {

                    modal.classList.remove("is-open");

                });


                // Close on outside click
                modal.addEventListener("click", function (event) {

                    if (event.target === modal) {
                        modal.classList.remove("is-open");
                    }

                });


                // Close on Escape
                document.addEventListener("keydown", function (event) {

                    if (event.key === "Escape") {
                        modal.classList.remove("is-open");
                    }

                });

            }


            // ==========================================
            // POPUP HEADER
            // ==========================================

            modal.querySelector(
                ".pd-student-modal-subtitle"
            ).textContent =
                "Class " + className +
                " | " + percentageRange;


            modal.querySelector(
                ".pd-student-modal-summary"
            ).textContent =
                HorizonCount.withShare(count, population) + " students in " +
                percentageRange +
                " | Group Average: " +
                rangeAverage.toFixed(1) + "%";


            // ==========================================
            // DIVISION FILTER
            // ==========================================

            const divisionFilter = modal.querySelector(
                "#schoolPopupDivisionFilter"
            );

            const divisions = Array.from(
                new Set(
                    students.map(function (student) {
                        return String(
                            student.division || "N/A"
                        ).trim();
                    })
                )
            ).sort(function (a, b) {

                return a.localeCompare(b, undefined, {
                    numeric: true
                });

            });


            // Reset dropdown
            divisionFilter.replaceChildren();


            // All option
            const allOption = document.createElement("option");

            allOption.value = "";
            allOption.textContent = "All";

            divisionFilter.appendChild(allOption);


            // Add divisions
            divisions.forEach(function (division) {

                const option = document.createElement("option");

                option.value = division;
                option.textContent = division;

                divisionFilter.appendChild(option);

            });


            // ==========================================
            // RENDER STUDENT TABLE
            // ==========================================

            const tbody = modal.querySelector("tbody");

            function renderStudentRows() {

                const selectedDivision = divisionFilter.value;

                const filteredStudents = students.filter(
                    function (student) {

                        return (
                            !selectedDivision ||
                            String(student.division || "N/A").trim()
                                === selectedDivision
                        );

                    })

                    .sort(function (a, b) {

                        return Number(b.percentage) - Number(a.percentage);

                    });


                tbody.replaceChildren();


                filteredStudents.forEach(function (student) {

                    const tr = document.createElement("tr");


                    // Student name
                    const nameCell = document.createElement("td");

                    nameCell.textContent = student.name;


                    // Class
                    const classCell = document.createElement("td");

                    classCell.textContent = student.class;


                    // Division
                    const divisionCell = document.createElement("td");

                    divisionCell.textContent =
                        student.division || "N/A";


                    // Percentage
                    const percentageCell = document.createElement("td");

                    const percentage = document.createElement("span");

                    percentage.textContent =
                        Number(student.percentage).toFixed(1) + "%";


                    // Individual student IQR colour
                    // No category wording is displayed.

                    if (student.category === "High Outlier") {

                        percentage.classList.add(
                            "pd-category-high"
                        );

                    } else if (student.category === "Low Outlier") {

                        percentage.classList.add(
                            "pd-category-low"
                        );

                    }


                    percentageCell.appendChild(percentage);


                    tr.append(
                        nameCell,
                        classCell,
                        divisionCell,
                        percentageCell
                    );

                    tbody.appendChild(tr);

                });


                // Update count after division filtering
                modal.querySelector(
                    ".pd-student-modal-summary"
                ).textContent =
                    "Showing " + HorizonCount.withShare(filteredStudents.length, divisionFilter.value ? count : null) +
                    " of " + HorizonCount.withShare(count, population) + " students | " +
                    percentageRange +
                    " | Group Average: " +
                    rangeAverage.toFixed(1) + "%";

            }


            divisionFilter.onchange = renderStudentRows;

            renderStudentRows();

            modal.classList.add("is-open");

        }


        // ==========================================
        // RENDER CLASS-WISE STRIP PLOT
        // ==========================================

        function renderStripPlot() {

            const traces = classData.map((group, index) =>
                principalStripTrace(group, index, "Class " + group.class_name)
            );

            // ==========================================
            // CHART LAYOUT
            // ==========================================

            const layout = {

                autosize: true,

                height: 430,

                margin: {
                    l: 55,
                    r: 25,
                    t: 25,
                    b: 65
                },

                paper_bgcolor: "#FFFFFF",

                plot_bgcolor: "#FFFFFF",

                hovermode: "closest",

                xaxis: {

                    title: "Class",

                    type: "linear",

                    tickmode: "array",

                    tickvals: classData.map(function (cls, index) {
                        return index + 1;
                    }),

                    ticktext: classData.map(function (cls) {
                        return "Class " + cls.class_name;
                    }),

                    range: [
                        0.5,
                        classData.length + 0.5
                    ],

                    showgrid: false,

                    zeroline: false

                },

                yaxis: {

                    title: "Student Average (%)",

                    range: [0, 100],

                    dtick: 10,

                    gridcolor: "#E9EDF4",

                    zeroline: false

                },

                font: {

                    family: "Nunito, system-ui, sans-serif",

                    size: 12,

                    color: "#52627D"

                },

                showlegend: false,

                hoverlabel: {

                    bgcolor: "#FFFFFF",

                    bordercolor: "#DFE6F0",

                    font: {
                        family: "Nunito, sans-serif",
                        size: 12,
                        color: "#263858"
                    },

                    align: "left",

                    namelength: -1

                }

            };


            // ==========================================
            // RENDER CHART
            // ==========================================

            Plotly.react(

                chartElement,

                traces,

                layout,

                {
                    responsive: true,
                    displayModeBar: false
                }

            ).then(function () {

                // Attach click handler only once
                if (!chartElement._schoolPopupHandlerAdded) {

                    chartElement.on(
                        "plotly_click",
                        function (eventData) {

                            if (
                                !eventData.points ||
                                !eventData.points.length
                            ) {
                                return;
                            }

                            const clickedPoint = eventData.points[0];


                            if (!clickedPoint.customdata) return;

                            const [, , , classIndex, bandIndex] = clickedPoint.customdata;
                            const group = classData[classIndex];
                            showStudentPopup(group.bands[bandIndex], group.class_name, principalStripPopulation(group));

                        }
                    );

                    chartElement._schoolPopupHandlerAdded = true;

                }

            }).catch(function (error) {

                console.error(
                    "School strip plot rendering error:",
                    error
                );

            });

        }


        renderStripPlot();

    }


    if (document.readyState === "loading") {

        document.addEventListener(
            "DOMContentLoaded",
            initSchoolClassStripPlot
        );

    } else {

        initSchoolClassStripPlot();

    }

    })();

    /* ==========================================
    SCHOOL ANALYSIS - KPI CHART NAVIGATION
    ========================================== */

    (function () {

        function initSchoolKpiNavigation() {

            const kpiContainer = document.querySelector(
                ".pd-school-analysis-kpis"
            );

            if (!kpiContainer) return;

            const navigation = {

                "no. of achievements across all categories":
                    "achievementsByCategoryChart",

                "no of students requiring remedial":
                    "classWiseRemedialChart"

            };

            kpiContainer.querySelectorAll(".pd-kpi").forEach(function (kpi) {

                const label = kpi.querySelector(".pd-kl");

                if (!label) return;

                const key = label.textContent
                    .trim()
                    .replace(/\s+/g, " ")
                    .toLowerCase();

                const targetId = navigation[key];

                if (!targetId) return;

                kpi.classList.add("pd-kpi-chart-link");

                kpi.setAttribute("role", "button");
                kpi.setAttribute("tabindex", "0");

                function scrollToChart() {

                    const target = document.getElementById(targetId);

                    if (!target) return;

                    target.scrollIntoView({
                        behavior: "smooth",
                        block: "start"
                    });

                }

                kpi.addEventListener("click", scrollToChart);

                kpi.addEventListener("keydown", function (event) {

                    if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        scrollToChart();
                    }

                });

            });

        }

        if (document.readyState === "loading") {
            document.addEventListener(
                "DOMContentLoaded",
                initSchoolKpiNavigation
            );
        } else {
            initSchoolKpiNavigation();
        }

        // =====================================================
        // STUDENT ACHIEVEMENTS - CLASS-DEPENDENT DIVISION FILTER
        // PRESERVE DIVISION WHEN TYPE FILTER CHANGES
        // =====================================================

        function initAchievementDivisionFilter() {

            const divisionFilter = document.getElementById(
                "achievementDivisionFilter"
            );

            const table = divisionFilter?.closest("table");

            if (!divisionFilter || !table) return;

            const classFilter = document.querySelector(
                '.pd-filters select[name="cls"]'
            );

            const rows = Array.from(
                table.querySelectorAll("tbody tr")
            );

            if (!rows.length) return;

            const url = new URL(window.location.href);

            const selectedClass = classFilter ? classFilter.value : "";

            const selectedDivision =
                url.searchParams.get("achievement_division") || "";

            // Get divisions available after the selected
            // class and achievement type filters.
            const availableDivisions = new Set();

            rows.forEach(function (row) {

                const rowClass = row.cells[1]?.textContent.trim();
                const rowDivision = row.cells[2]?.textContent.trim();

                if (
                    (!selectedClass || rowClass === selectedClass) &&
                    rowDivision
                ) {
                    availableDivisions.add(rowDivision);
                }

            });

            // Populate dropdown.
            divisionFilter.replaceChildren();

            const allOption = document.createElement("option");
            allOption.value = "";
            allOption.textContent = "All";

            divisionFilter.appendChild(allOption);

            Array.from(availableDivisions)
                .sort(function (a, b) {
                    return a.localeCompare(b, undefined, {
                        numeric: true
                    });
                })
                .forEach(function (division) {

                    const option = document.createElement("option");

                    option.value = division;
                    option.textContent = division;

                    divisionFilter.appendChild(option);

                });

            // Restore previously selected division.
            if (availableDivisions.has(selectedDivision)) {
                divisionFilter.value = selectedDivision;
            } else {
                divisionFilter.value = "";
            }

            // Apply division filter.
            function filterAchievementRows() {

                const division = divisionFilter.value;

                rows.forEach(function (row) {

                    const rowDivision = row.cells[2]?.textContent.trim();

                    row.style.display =
                        !division || rowDivision === division
                            ? ""
                            : "none";

                });

            }

            filterAchievementRows();

            // Save selection in URL.
            divisionFilter.addEventListener("change", function () {

                const currentURL = new URL(window.location.href);

                if (this.value) {
                    currentURL.searchParams.set(
                        "achievement_division",
                        this.value
                    );
                } else {
                    currentURL.searchParams.delete(
                        "achievement_division"
                    );
                }

                window.location.href = currentURL.toString();

            });

        }

        document.addEventListener(
            "DOMContentLoaded",
            initAchievementDivisionFilter
        );




})();
