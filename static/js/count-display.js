/* Presentation only. The caller supplies the component's eligible population. */
window.HorizonCount = Object.freeze({
    doughnutLabels(chart, totals) {
        const dataset = chart.data.datasets[0];
        return Chart.overrides.doughnut.plugins.legend.labels.generateLabels(chart).map(label => ({
            ...label,
            text: `${label.text}: ${HorizonCount.withShare(dataset.data[label.index], totals[label.index])}`,
        }));
    },

    withShare(count, total) {
        if (!Number.isSafeInteger(count) || !Number.isSafeInteger(total) || count < 0 || total <= 0 || count > total) {
            return String(count ?? "");
        }
        const denominator = BigInt(total);
        const hundredths = (BigInt(count) * 20000n + denominator) / (2n * denominator);
        const percent = Number(hundredths) / 100;
        return `${count} (${percent}%)`;
    },
});
