/** @odoo-module **/

/**
 * Bunna Bank branding for the charts on the public survey results page
 * (/survey/results/<survey>). Odoo draws them with Chart.js using a stock blue/orange
 * palette; this recolours every chart on the page with the Bunna palette.
 *
 * It works on the live Chart.js instances (Chart.getChart(canvas)), so it does not depend on
 * Odoo's internal chart code and also covers charts that are re-drawn when the user switches
 * between the chart and the table view.
 */

const BUNNA_PALETTE = [
    "#541718", // maroon
    "#C17540", // terracotta
    "#425727", // forest
    "#1D2B32", // slate
    "#726732", // bronze
    "#8A3A3B", // light maroon
    "#E0A577", // light terracotta
    "#7A9158", // light forest
    "#5B7280", // light slate
    "#B3A566", // light bronze
];

const ARC_TYPES = ["pie", "doughnut", "polarArea"];

function colorAt(index) {
    return BUNNA_PALETTE[index % BUNNA_PALETTE.length];
}

function recolorChart(chart) {
    const type = chart.config.type;
    let changed = false;
    chart.data.datasets.forEach((dataset, dsIndex) => {
        let background;
        let border;
        if (ARC_TYPES.includes(type)) {
            const count = (dataset.data || []).length;
            background = Array.from({ length: count }, (_, i) => colorAt(i));
            border = "#ffffff";
        } else if (type === "line") {
            background = colorAt(dsIndex) + "33";
            border = colorAt(dsIndex);
        } else {
            background = colorAt(dsIndex);
            border = colorAt(dsIndex);
        }
        if (JSON.stringify(dataset.backgroundColor) !== JSON.stringify(background)) {
            dataset.backgroundColor = background;
            dataset.borderColor = border;
            if (type === "line") {
                dataset.pointBackgroundColor = colorAt(dsIndex);
                dataset.pointBorderColor = colorAt(dsIndex);
            }
            changed = true;
        }
    });
    if (changed) {
        chart.update("none");
    }
}

function recolorAllCharts() {
    const Chart = window.Chart;
    if (!Chart || typeof Chart.getChart !== "function") {
        return;
    }
    for (const canvas of document.querySelectorAll("canvas")) {
        const chart = Chart.getChart(canvas);
        if (chart) {
            try {
                recolorChart(chart);
            } catch (e) {
                // never break the survey page because of a cosmetic tweak
                console.warn("Bunna chart branding skipped:", e);
            }
        }
    }
}

// Charts are created asynchronously after the page loads and re-created on view toggles,
// so check regularly (cheap: it does nothing when there is no canvas / nothing to change).
if (typeof window !== "undefined" && !window.__bunnaChartBranding) {
    window.__bunnaChartBranding = true;
    setInterval(recolorAllCharts, 400);
}
