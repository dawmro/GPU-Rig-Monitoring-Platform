/* ============================================================
 * chart-base.js
 *
 * Shared Chart.js configuration and lifecycle utilities.
 * ============================================================ */

(function () {
    'use strict';

    var STYLE = {
        gridColor: 'rgba(255,255,255,0.05)',
        tickColor: '#9ca3af',
        titleColor: '#6b7280',

        borderWidth: 2,
        barBorderWidth: 0,

        pointRadius: 0,
        pointHitRadius: 10,

        tension: 0,
        maxTicksLimit: 12
    };

    // ----------------------------------------------------------
    // Axes
    // ----------------------------------------------------------

    function xAxisOptions() {
        return {
            type: 'category',

            grid: {
                color: STYLE.gridColor
            },

            ticks: {
                color: STYLE.tickColor,
                maxTicksLimit: STYLE.maxTicksLimit,
                autoSkip: true,
                maxRotation: 0,
                minRotation: 0
            }
        };
    }

    function yAxisOptions(unit, options) {
        options = options || {};

        var axis = {
            type: 'linear',

            position: options.position || 'left',

            beginAtZero: options.beginAtZero !== false,

            grid: {
                color: STYLE.gridColor,
                drawOnChartArea: options.drawOnChartArea !== false
            },

            ticks: {
                color: options.tickColor || STYLE.tickColor
            },

            title: {
                display: Boolean(unit),
                text: unit || '',
                color: options.tickColor || STYLE.titleColor,
                font: {
                    size: 11,
                    weight: 'normal'
                }
            }
        };

        if (options.min !== undefined) {
            axis.min = options.min;
        }

        if (options.max !== undefined) {
            axis.max = options.max;
        }

        return axis;
    }

    function interactionOptions() {
        return {
            mode: 'index',
            intersect: false
        };
    }

    // ----------------------------------------------------------
    // Legend
    // ----------------------------------------------------------

    function legendOptions(options) {
        options = options || {};

        var labels = {
            color: STYLE.tickColor,
            boxWidth: 12,
            boxHeight: 8,
            padding: options.padding || 10,
            usePointStyle: true,

            font: {
                size: options.fontSize || 11
            }
        };

        if (options.generateLabels) {
            labels.generateLabels = options.generateLabels;
        }

        return {
            display: true,
            labels: labels
        };
    }

    function generateLabels(config) {
        config = config || {};

        return function (chart) {
            var labels = Chart.defaults.plugins.legend.labels
                .generateLabels(chart);

            return labels.map(function (item) {
                if (!item.text) {
                    return item;
                }

                var text = item.text;

                if (config.uuidTruncLength) {
                    var separator = text.indexOf(' ');

                    if (separator > 0) {
                        var uuid = text.substring(0, separator);
                        var model = text.substring(separator + 1);

                        if (uuid.length > config.uuidTruncLength) {
                            item.text =
                                uuid.substring(0, config.uuidTruncLength) +
                                '… ' + model;
                        }
                    }
                } else if (config.maxLength &&
                           text.length > config.maxLength) {

                    item.text =
                        text.substring(0, config.maxLength) + '…';
                }

                return item;
            });
        };
    }

    // ----------------------------------------------------------
    // API URL
    // ----------------------------------------------------------

    function buildChartUrl(uuid, range, params) {
        params = params || {};

        var query = new URLSearchParams();

        query.set('range', String(range));

        if (params.metric) {
            query.set('metric', params.metric);
        }

        if (params.extra) {
            Object.keys(params.extra).forEach(function (key) {
                query.set(key, String(params.extra[key]));
            });
        }

        return '/api/v1/rigs/' +
            encodeURIComponent(uuid) +
            '/chart-data/?' +
            query.toString();
    }

    // ----------------------------------------------------------
    // Tooltip formatting
    // ----------------------------------------------------------

    function formatNumber(value, digits) {
        if (typeof value !== 'number' || !Number.isFinite(value)) {
            return '—';
        }

        return value.toFixed(digits === undefined ? 2 : digits);
    }

    function tooltipSingle(unit) {
        return {
            mode: 'index',
            intersect: false,

            callbacks: {
                label: function (ctx) {
                    return ctx.dataset.label + ': ' +
                        formatNumber(ctx.parsed.y, 2) +
                        (Number.isFinite(ctx.parsed.y) ? unit : '');
                }
            }
        };
    }

    function tooltipJob() {
        return {
            mode: 'index',
            intersect: false,

            callbacks: {
                label: function (ctx) {
                    var value = ctx.parsed.y;

                    if (value === 1) {
                        return gettext('Active job');
                    }

                    if (value === 0) {
                        return gettext('No active job');
                    }

                    return '—';
                }
            }
        };
    }

    function tooltipMulti(formatFn) {
        return {
            mode: 'index',
            intersect: false,

            callbacks: {
                label: function (ctx) {
                    var value = ctx.parsed.y;

                    if (typeof value !== 'number' ||
                        !Number.isFinite(value)) {
                        return ctx.dataset.label + ': —';
                    }

                    if (formatFn) {
                        return formatFn(value, ctx.dataset.label);
                    }

                    return ctx.dataset.label + ': ' +
                        formatNumber(value, 2);
                }
            }
        };
    }

    // ----------------------------------------------------------
    // Chart datasets
    // ----------------------------------------------------------

    function lineDataset(
        label,
        data,
        borderColor,
        backgroundColor,
        chartType,
        overrides
    ) {
        chartType = chartType || 'line';

        var dataset = {
            label: label,
            data: data,

            borderColor: borderColor,
            backgroundColor: backgroundColor,

            borderWidth: chartType === 'bar'
                ? STYLE.barBorderWidth
                : STYLE.borderWidth,

            fill: false,

            tension: STYLE.tension,

            pointRadius: STYLE.pointRadius,
            pointHitRadius: STYLE.pointHitRadius,

            spanGaps: false
        };

        return Object.assign(dataset, overrides || {});
    }

    // ----------------------------------------------------------
    // Chart options
    // ----------------------------------------------------------

    function baseOptions(options) {
        options = options || {};

        var defaultScales = {
            x: xAxisOptions(),
            y: yAxisOptions(options.unit || '')
        };

        // Custom axes are merged BEFORE Chart.js initialization.
        var scales = Object.assign(
            {},
            defaultScales,
            options.scales || {}
        );

        return {
            responsive: true,
            maintainAspectRatio: false,

            // Historical charts can contain many data points.
            // Avoid unnecessary entrance animations.
            animation: false,

            interaction: interactionOptions(),

            plugins: {
                legend: options.legend || {
                    display: false
                },

                tooltip: options.tooltip || {
                    enabled: true,
                    mode: 'index',
                    intersect: false
                }
            },

            scales: scales
        };
    }

    // ----------------------------------------------------------
    // Chart lifecycle
    // ----------------------------------------------------------

    function safeDestroy(canvasId, instances) {
        var chart = instances[canvasId];

        if (!chart) {
            return;
        }

        chart.destroy();

        delete instances[canvasId];
    }

    function setStatus(canvasId, type, message) {
        var canvas = document.getElementById(canvasId);

        if (!canvas) {
            return;
        }

        var card = canvas.closest('[data-chart-card]');

        if (!card) {
            return;
        }

        var element = card.querySelector('[data-chart-status]');

        if (!element) {
            return;
        }

        if (!message) {
            element.classList.add('hidden');
            element.textContent = '';
            element.removeAttribute('data-state');
            return;
        }

        element.dataset.state = type || 'info';
        element.textContent = message;

        element.classList.remove('hidden');
    }

    // ----------------------------------------------------------
    // Public API
    // ----------------------------------------------------------

    window.GRM = window.GRM || {};

    window.GRM.ChartBase = {
        STYLE: STYLE,

        xAxisOptions: xAxisOptions,
        yAxisOptions: yAxisOptions,
        interactionOptions: interactionOptions,

        legendOptions: legendOptions,
        generateLabels: generateLabels,

        buildChartUrl: buildChartUrl,

        tooltipSingle: tooltipSingle,
        tooltipJob: tooltipJob,
        tooltipMulti: tooltipMulti,

        formatNumber: formatNumber,

        lineDataset: lineDataset,
        baseOptions: baseOptions,

        safeDestroy: safeDestroy,
        setStatus: setStatus
    };

})();
