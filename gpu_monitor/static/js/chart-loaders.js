/* ============================================================
 * chart-loaders.js
 *
 * Shared API loading and specialized chart builders.
 * ============================================================ */

(function () {
    'use strict';

    var Base = window.GRM.ChartBase;
    var Colors = window.GRM.ChartColors;

    // ----------------------------------------------------------
    // API response validation
    // ----------------------------------------------------------

    function validateChartData(payload) {
        if (!payload ||
            !Array.isArray(payload.labels) ||
            !Array.isArray(payload.datasets)) {

            throw new Error(gettext('Invalid chart API response.'));
        }

        var datasets = payload.datasets.map(function (dataset, index) {
            if (!dataset || !Array.isArray(dataset.data)) {
                throw new Error(
                    gettext('Invalid dataset at index %s').replace('%s', index)
                );
            }

            if (dataset.data.length !== payload.labels.length) {
                throw new Error(
                    gettext('Dataset length does not match chart labels.')
                );
            }

            dataset.data.forEach(function (value) {
                if (value !== null &&
                    (typeof value !== 'number' ||
                     !Number.isFinite(value))) {

                    throw new Error(
                        gettext('Chart dataset contains an invalid value.')
                    );
                }
            });

            return {
                label: dataset.label || gettext('Unnamed series'),
                data: dataset.data
            };
        });

        return {
            labels: payload.labels,
            datasets: datasets
        };
    }

    // ----------------------------------------------------------
    // Shared fetch helper
    // ----------------------------------------------------------

    function fetchChartData(url, options) {
        options = options || {};

        return fetch(url, {
            method: 'GET',

            credentials: 'same-origin',

            headers: {
                Accept: 'application/json'
            },

            signal: options.signal

        }).then(function (response) {

            return response.text().then(function (body) {
                var payload;

                try {
                    payload = body ? JSON.parse(body) : {};
                } catch (error) {
                    throw new Error(
                        gettext('The chart API returned invalid JSON.')
                    );
                }

                if (!response.ok) {
                    var message =
                        payload.detail ||
                        payload.message ||
                        response.statusText;

                    throw new Error(
                        'HTTP ' + response.status + ': ' + message
                    );
                }

                return validateChartData(payload);
            });
        });
    }

    // ----------------------------------------------------------
    // Shared dataset helpers
    // ----------------------------------------------------------

    function metricToLabel(metric) {
        return metric
            .replace(/_/g, ' ')
            .replace(/\b\w/g, function (char) {
                return char.toUpperCase();
            });
    }

    function hasData(datasets) {
        return datasets.some(function (dataset) {
            return dataset.data.some(function (value) {
                return typeof value === 'number' &&
                    Number.isFinite(value);
            });
        });
    }

    function assertSameLabels(responses) {
        var reference = JSON.stringify(responses[0].labels);

        responses.slice(1).forEach(function (response) {
            if (JSON.stringify(response.labels) !== reference) {
                throw new Error(
                    gettext('Chart datasets use different time ranges.')
                );
            }
        });
    }

    function buildMultiDatasets(data, palette, overrides) {
        return data.datasets.map(function (dataset, index) {
            var color = Colors.colorAt(palette, index);

            return Base.lineDataset(
                dataset.label,
                dataset.data,
                color.border,
                color.bg,
                'line',
                overrides ? overrides(dataset, index) : {}
            );
        });
    }

    // ----------------------------------------------------------
    // Shared loading and rendering pipeline
    // ----------------------------------------------------------

    function loadAndRender(
        canvasId,
        urls,
        buildDatasets,
        options
    ) {
        options = options || {};

        var canvas = document.getElementById(canvasId);

        if (!canvas) {
            return Promise.resolve({
                status: 'skipped'
            });
        }

        var isCurrent = function () {
            return (
                !options.signal ||
                !options.signal.aborted
            ) && (
                !options.isCurrent ||
                options.isCurrent()
            );
        };

        // All requests belonging to this chart must use exactly the same
        // time-window anchor, even if the server processes them across
        // a minute, 15-minute or hourly bucket boundary.
        var windowEnd = new Date().toISOString();

        var requests = urls.map(function (url) {
            var requestUrl = new URL(url, window.location.origin);

            requestUrl.searchParams.set('end', windowEnd);

            return fetchChartData(requestUrl.toString(), {
                signal: options.signal
            });
        });

        return Promise.all(requests)

            .then(function (responses) {

                if (!isCurrent()) {
                    return {
                        status: 'aborted'
                    };
                }

                assertSameLabels(responses);

                var datasets = buildDatasets(responses);

                if (!Array.isArray(datasets) ||
                    datasets.length === 0 ||
                    !hasData(datasets)) {

                    Base.safeDestroy(
                        canvasId,
                        window.GRM.ChartRuntime.instances
                    );

                    Base.setStatus(
                        canvasId,
                        'empty',
                        gettext('No data available for this period.')
                    );

                    return {
                        status: 'empty'
                    };
                }

                var chartConfig = {
                    type: options.type || 'line',

                    data: {
                        labels: responses[0].labels,
                        datasets: datasets
                    },

                    options: Base.baseOptions(
                        options.chartOptions || {}
                    )
                };

                // Replace any existing instance safely.
                Base.safeDestroy(
                    canvasId,
                    window.GRM.ChartRuntime.instances
                );

                var chart = new Chart(canvas, chartConfig);

                window.GRM.ChartRuntime.instances[canvasId] = chart;

                Base.setStatus(canvasId, null, null);

                return {
                    status: 'success',
                    chart: chart
                };
            })

            .catch(function (error) {

                if (!isCurrent() ||
                    error.name === 'AbortError') {

                    return {
                        status: 'aborted'
                    };
                }

                console.error(
                    gettext('Chart loading failed:'),
                    canvasId,
                    error
                );

                Base.safeDestroy(
                    canvasId,
                    window.GRM.ChartRuntime.instances
                );

                Base.setStatus(
                    canvasId,
                    'error',
                    gettext('Unable to load chart data. Reload the chart to retry.')
                );

                return {
                    status: 'error',
                    error: error
                };
            });
    }

    // ----------------------------------------------------------
    // Single metric chart
    // ----------------------------------------------------------

    function loadChart(
        canvasId,
        metric,
        uuid,
        range,
        unit,
        borderColor,
        bgColor,
        chartType,
        options
    ) {
        chartType = chartType || 'line';

        var url = Base.buildChartUrl(uuid, range, {
            metric: metric
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                var data = responses[0];

                if (!data.datasets[0]) {
                    return [];
                }

                var dataset = Base.lineDataset(
                    metricToLabel(metric),
                    data.datasets[0].data,
                    borderColor,
                    bgColor,
                    chartType
                );

                if (metric === 'has_active_job') {
                    dataset.stepped = 'before';
                }

                return [dataset];
            },

            Object.assign({}, options || {}, {
                type: chartType,

                chartOptions: {
                    unit: unit,

                    tooltip: metric === 'has_active_job'
                        ? Base.tooltipJob()
                        : Base.tooltipSingle(unit)
                }
            })
        );
    }

    // ----------------------------------------------------------
    // CPU load average
    // ----------------------------------------------------------

    function loadChartLoadAvg(canvasId, uuid, range, options) {
        var url = Base.buildChartUrl(uuid, range, {
            metric: 'cpu_load_avg'
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                return buildMultiDatasets(
                    responses[0],
                    Colors.LOADAVG
                );
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: gettext('Load'),

                    legend: Base.legendOptions(),

                    tooltip: Base.tooltipMulti(function (value, label) {
                        return label + ': ' +
                            Base.formatNumber(value, 2);
                    })
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Memory and swap chart
    // ----------------------------------------------------------

    function loadChartMemSwap(canvasId, uuid, range, options) {
        var url = Base.buildChartUrl(uuid, range, {
            metric: 'mem_used_bytes',
            extra: {
                multi_mem: true
            }
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                return buildMultiDatasets(
                    responses[0],
                    Colors.MEM,

                    function (dataset, index) {
                        return {
                            fill: index === 0
                        };
                    }
                );
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: 'GB',

                    legend: Base.legendOptions(),

                    tooltip: Base.tooltipMulti(function (value, label) {
                        return label + ': ' +
                            Base.formatNumber(value, 2) + ' GB';
                    })
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Multi-interface network chart
    // ----------------------------------------------------------

    function datasetMap(datasets) {
        var result = Object.create(null);

        datasets.forEach(function (dataset) {
            result[dataset.label] = dataset;
        });

        return result;
    }

    function loadChartNetworkCombined(
        canvasId,
        uuid,
        range,
        options
    ) {
        var extra = {
            multi_iface: true
        };

        var urls = [
            Base.buildChartUrl(uuid, range, {
                metric: 'net_rx_bytes_delta',
                extra: extra
            }),

            Base.buildChartUrl(uuid, range, {
                metric: 'net_tx_bytes_delta',
                extra: extra
            }),

            Base.buildChartUrl(uuid, range, {
                metric: 'net_rx_errors',
                extra: extra
            })
        ];

        return loadAndRender(
            canvasId,
            urls,

            function (responses) {
                var rx = datasetMap(responses[0].datasets);
                var tx = datasetMap(responses[1].datasets);
                var errors = datasetMap(responses[2].datasets);

                var interfaces = [];

                [rx, tx, errors].forEach(function (map) {
                    Object.keys(map).forEach(function (name) {
                        if (interfaces.indexOf(name) === -1) {
                            interfaces.push(name);
                        }
                    });
                });

                interfaces.sort();

                var datasets = [];

                interfaces.forEach(function (name) {
                    if (rx[name]) {
                        datasets.push(
                            Base.lineDataset(
                                interpolate(gettext('%(name)s RX'), {name: name}, true),
                                rx[name].data,
                                Colors.NETWORK[0].border,
                                Colors.NETWORK[0].bg,
                                'line',
                                {
                                    yAxisID: 'y'
                                }
                            )
                        );
                    }

                    if (tx[name]) {
                        datasets.push(
                            Base.lineDataset(
                                interpolate(gettext('%(name)s TX'), {name: name}, true),
                                tx[name].data,
                                Colors.NETWORK[1].border,
                                Colors.NETWORK[1].bg,
                                'line',
                                {
                                    yAxisID: 'y',
                                    borderDash: [6, 3]
                                }
                            )
                        );
                    }

                    if (errors[name]) {
                        datasets.push(
                            Base.lineDataset(
                                interpolate(gettext('%(name)s Errors'), {name: name}, true),
                                errors[name].data,
                                Colors.NETWORK[2].border,
                                Colors.NETWORK[2].bg,
                                'bar',
                                {
                                    type: 'bar',
                                    yAxisID: 'y1',
                                    barThickness: 3
                                }
                            )
                        );
                    }
                });

                return datasets;
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: 'MB',

                    legend: Base.legendOptions({
                        fontSize: 10
                    }),

                    tooltip: {
                        mode: 'index',
                        intersect: false,

                        callbacks: {
                            label: function (ctx) {
                                var value = ctx.parsed.y;

                                if (!Number.isFinite(value)) {
                                    return ctx.dataset.label + ': —';
                                }

                                var unit = ctx.dataset.yAxisID === 'y1'
                                    ? ' ' + gettext('errors')
                                    : ' MB';

                                return ctx.dataset.label + ': ' +
                                    Base.formatNumber(value, 2) + unit;
                            }
                        }
                    },

                    // Both axes are defined BEFORE Chart.js is created.
                    scales: {
                        x: Base.xAxisOptions(),

                        y: Base.yAxisOptions('MB', {
                            position: 'left'
                        }),

                        y1: Base.yAxisOptions('Errors', {
                            position: 'right',
                            drawOnChartArea: false,
                            tickColor: '#f87171'
                        })
                    }
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Multi-disk / multi-key chart
    // ----------------------------------------------------------

    function loadChartMultiKey(
        canvasId,
        metric,
        uuid,
        range,
        unit,
        multiParam,
        options
    ) {
        var extra = {};
        extra[multiParam] = true;

        var url = Base.buildChartUrl(uuid, range, {
            metric: metric,
            extra: extra
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                return buildMultiDatasets(
                    responses[0],
                    Colors.GPU_COLORS
                );
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: unit,

                    legend: Base.legendOptions({
                        fontSize: 10,
                        generateLabels: Base.generateLabels({
                            maxLength: 16
                        })
                    }),

                    tooltip: Base.tooltipMulti(function (value, label) {
                        return label + ': ' +
                            Base.formatNumber(value, 2) + unit;
                    })
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Disk read/write combined chart
    // ----------------------------------------------------------

    function loadChartMultiKeyDual(
        canvasId,
        metricRead,
        metricWrite,
        uuid,
        range,
        unit,
        multiParam,
        colorRead,
        colorWrite,
        options
    ) {
        var extra = {};
        extra[multiParam] = true;

        var urls = [
            Base.buildChartUrl(uuid, range, {
                metric: metricRead,
                extra: extra
            }),

            Base.buildChartUrl(uuid, range, {
                metric: metricWrite,
                extra: extra
            })
        ];

        return loadAndRender(
            canvasId,
            urls,

            function (responses) {
                var readData = responses[0];
                var writeData = responses[1];

                var datasets = [];

                readData.datasets.forEach(function (dataset) {
                    datasets.push(
                        Base.lineDataset(
                            interpolate(gettext('%(name)s Read'), {name: dataset.label}, true),
                            dataset.data,
                            colorRead,
                            colorRead,
                            'line',
                            {
                                borderDash: [4, 2]
                            }
                        )
                    );
                });

                writeData.datasets.forEach(function (dataset) {
                    datasets.push(
                        Base.lineDataset(
                            interpolate(gettext('%(name)s Write'), {name: dataset.label}, true),
                            dataset.data,
                            colorWrite,
                            colorWrite,
                            'line'
                        )
                    );
                });

                return datasets;
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: unit,

                    legend: Base.legendOptions({
                        fontSize: 10
                    }),

                    tooltip: Base.tooltipMulti(function (value, label) {
                        return label + ': ' +
                            Base.formatNumber(value, 2) + unit;
                    })
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Multi-GPU chart
    // ----------------------------------------------------------

    function loadChartMultiGpu(
        canvasId,
        metric,
        uuid,
        range,
        unit,
        options
    ) {
        var url = Base.buildChartUrl(uuid, range, {
            metric: metric,
            extra: {
                multi_gpu: true
            }
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                return buildMultiDatasets(
                    responses[0],
                    Colors.GPU_COLORS
                );
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: unit,

                    legend: Base.legendOptions({
                        fontSize: 10,

                        generateLabels: Base.generateLabels({
                            uuidTruncLength: 12
                        })
                    }),

                    tooltip: {
                        mode: 'index',
                        intersect: false,

                        callbacks: {
                            title: function (items) {
                                return items.length
                                    ? items[0].label
                                    : '';
                            },

                            label: function (ctx) {
                                var value = ctx.parsed.y;

                                return ctx.dataset.label + ': ' +
                                    (
                                        Number.isFinite(value)
                                            ? Base.formatNumber(value, 2) + unit
                                            : '—'
                                    );
                            }
                        }
                    }
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Multi-core CPU chart
    // ----------------------------------------------------------

    function loadChartMultiCore(
        canvasId,
        metric,
        uuid,
        range,
        unit,
        options
    ) {
        var url = Base.buildChartUrl(uuid, range, {
            metric: metric
        });

        return loadAndRender(
            canvasId,
            [url],

            function (responses) {
                return buildMultiDatasets(
                    responses[0],
                    Colors.GPU_COLORS
                );
            },

            {
                signal: options && options.signal,
                isCurrent: options && options.isCurrent,
                type: 'line',

                chartOptions: {
                    unit: unit,

                    legend: Base.legendOptions({
                        fontSize: 10
                    }),

                    tooltip: Base.tooltipMulti(function (value, label) {
                        return label + ': ' +
                            Base.formatNumber(value, 1) + unit;
                    })
                }
            }
        );
    }

    // ----------------------------------------------------------
    // Public API
    // ----------------------------------------------------------

    window.GRM = window.GRM || {};

    window.GRM.ChartLoaders = {
        fetchChartData: fetchChartData,
        validateChartData: validateChartData,
        metricToLabel: metricToLabel,

        loadChart: loadChart,
        loadChartLoadAvg: loadChartLoadAvg,
        loadChartMemSwap: loadChartMemSwap,

        loadChartNetworkCombined: loadChartNetworkCombined,

        loadChartMultiKey: loadChartMultiKey,
        loadChartMultiKeyDual: loadChartMultiKeyDual,

        loadChartMultiGpu: loadChartMultiGpu,
        loadChartMultiCore: loadChartMultiCore
    };

})();
